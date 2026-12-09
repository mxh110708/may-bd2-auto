using Dustweave;

namespace MayBD2Sidecar;

public interface ITalentPracticeController
{
    TalentPracticeStatusDto Status { get; }
    event Action<TalentPracticeStatusDto>? Changed;
    void SetQueue(IReadOnlyList<TalentPracticeJobInput> jobs);
    Task RefreshAsync();
    Task StartAsync();
    Task StopAsync();
}

public sealed record TalentPracticeJobInput(string? Id, int Kind, long Character, bool Achievement, bool ContinuePastCap);
public sealed record TalentPracticeTalentDto(int Kind, string Name);
public sealed record TalentPracticeCharacterDto(long Character, string Name, int Kind, string SkillName, int Level,
    int MaxLevel, long Experience, long ExperienceCap, long Remaining, int PerUse, int Cost, bool Full, bool TrainingDataReady,
    long Previous, long Target, long MaximumExperience, long RemainingToTarget, long RemainingToCap, long BarValue, long BarMax);
public sealed record TalentPracticeAchievementDto(int Kind, long Target, long Current, long Remaining, bool Known);
public sealed record TalentPracticeJobDto(string Id, int Kind, long Character, string CharacterName, string SkillName,
    bool Achievement, bool ContinuePastCap, string State, string Message, int? Level);
public sealed record TalentPracticeBudgetDto(long Potions = 0, long Uses = 0, int UnknownItems = 0, long Shortage = 0);

public sealed record TalentPracticeStatusDto
{
    public bool Connected { get; init; }
    public bool Running { get; init; }
    public bool Busy { get; init; }
    public string State { get; init; } = "ready";
    public string Message { get; init; } = "等待连接";
    public string Error { get; init; } = "";
    public string Account { get; init; } = "";
    public string Player { get; init; } = "";
    public long Potions { get; init; }
    public TalentPracticeTalentDto[] Talents { get; init; } = [];
    public TalentPracticeCharacterDto[] Characters { get; init; } = [];
    public TalentPracticeAchievementDto[] Achievements { get; init; } = [];
    public TalentPracticeJobDto[] Queue { get; init; } = [];
    public TalentPracticeBudgetDto Budget { get; init; } = new();
    public int CompletedUses { get; init; }
    public long SpentPotions { get; init; }
}

public sealed class TalentPracticeController : ITalentPracticeController
{
    private readonly object gate = new();
    private readonly string queuePath;
    private readonly Func<Func<bool>, Action<string>, CancellationToken, Task<IPracticeSession>> connect;
    private DailyPracticeJob[] jobs;
    private DailyPracticeSnapshot? snapshot;
    private volatile TalentPracticeStatusDto status = new();
    private CancellationTokenSource? cancellation;
    private Task active = Task.CompletedTask;

    public TalentPracticeController(string ipcRoot, string? settingsRoot = null)
        : this(settingsRoot ?? ipcRoot, (stopped, report, token) =>
            SidecarPracticeSession.OpenAsync(ipcRoot, stopped, report, token))
    {
    }

    internal TalentPracticeController(string settingsRoot,
        Func<Func<bool>, Action<string>, CancellationToken, Task<IPracticeSession>> connect)
    {
        this.connect = connect;
        queuePath = Path.Combine(settingsRoot, "tools", "practice", "queue.json");
        var saved = DailyJson.TryRead<DailyPracticeJob[]>(queuePath) ?? [];
        jobs = saved.Where(job => job is not null && !string.IsNullOrWhiteSpace(job.Id) &&
                ValidJob(job.Kind, job.Character, job.Achievement))
            .DistinctBy(job => job.Id)
            .Select(job => job.State == "running" ? job with { State = "pending", Message = "" } : job)
            .ToArray();
        status = WithData(status);
    }

    public TalentPracticeStatusDto Status => status;
    public event Action<TalentPracticeStatusDto>? Changed;

    public void SetQueue(IReadOnlyList<TalentPracticeJobInput> values)
    {
        lock (gate)
        {
            if (Status.Busy)
                throw new InvalidOperationException("请先等待当前天赋技能练习操作结束。");
            var current = jobs.ToDictionary(job => job.Id);
            var ids = new HashSet<string>(StringComparer.Ordinal);
            var next = new List<DailyPracticeJob>(values.Count);
            foreach (var value in values)
            {
                if (value is null || !ValidJob(value.Kind, value.Character, value.Achievement))
                    throw new ArgumentException("练习队列含无效的天赋种类或角色。");
                var job = DailyPracticeJob.Create(value.Kind, value.Character, value.Achievement,
                    continuePastCap: value.ContinuePastCap);
                if (value.Id is not null)
                    job = job with { Id = value.Id };
                if (string.IsNullOrWhiteSpace(job.Id) || !ids.Add(job.Id))
                    throw new ArgumentException("练习队列编号必须非空且唯一。");
                if (current.TryGetValue(job.Id, out var previous) && previous.Kind == job.Kind &&
                    previous.Character == job.Character && previous.Achievement == job.Achievement)
                {
                    job = previous.ContinuePastCap == job.ContinuePastCap ? previous : job with { Level = previous.Level };
                }
                next.Add(job);
            }
            if (snapshot is not null)
                DailyPracticeQueue.RefreshLevels(next, snapshot.Characters);
            SaveQueue(next);
            Publish(WithData(Status));
        }
    }

    public Task RefreshAsync() => Begin(runQueue: false);
    public Task StartAsync() => Begin(runQueue: true);

    public Task StopAsync()
    {
        lock (gate)
        {
            if (cancellation is { IsCancellationRequested: false } current)
            {
                Publish(Status with { State = "stopping", Message = "正在停止，等待已提交的操作结算…" });
                current.Cancel();
            }
            else if (cancellation is null && Status.Connected)
                Publish(Status with { State = "stopped", Connected = false, Message = "已停止天赋技能练习。" });
            return active;
        }
    }

    private Task Begin(bool runQueue)
    {
        lock (gate)
        {
            if (Status.Busy)
                throw new InvalidOperationException("天赋技能练习正在处理，请等待当前操作结束。");
            if (runQueue && !jobs.Any(job => job.State != "completed"))
                throw new InvalidOperationException("请先添加待练习的项目。");

            cancellation = new();
            var token = cancellation.Token;
            var pending = jobs.ToList();
            Publish(Status with
            {
                Connected = false, Running = false, Busy = true, State = "connecting",
                Message = "正在连接游戏…", Error = "",
                CompletedUses = runQueue ? 0 : Status.CompletedUses,
                SpentPotions = runQueue ? 0 : Status.SpentPotions
            });
            active = Task.Run(() => ExecuteAsync(runQueue, pending, token));
            return active;
        }
    }

    private async Task ExecuteAsync(bool runQueue, List<DailyPracticeJob> pending, CancellationToken token)
    {
        string state = runQueue ? "completed" : "ready";
        string message = runQueue ? "练习队列已处理。" : "已读取天赋技能练习数据。";
        string error = "";
        int lastRounds = 0;
        long lastSpent = 0;
        bool Stopped() => token.IsCancellationRequested;
        try
        {
            using var session = await connect(Stopped, Report, token);
            var initial = await session.ReadAsync();
            token.ThrowIfCancellationRequested();
            lock (gate)
            {
                DailyPracticeQueue.RefreshLevels(pending, initial.Characters);
                SaveQueue(pending);
                snapshot = initial;
                if (!Stopped())
                    Publish(WithData(Status with
                    {
                        Account = session.Account, Player = session.Player, Connected = true, Running = runQueue,
                        State = runQueue ? "running" : "connecting", Message = runQueue ? "正在执行练习队列…" : message
                    }));
            }
            if (runQueue)
            {
                async Task<DailyPracticeSnapshot> Read()
                {
                    var value = await session.ReadAsync();
                    lock (gate)
                    {
                        snapshot = value;
                        Publish(WithData(Status));
                    }
                    return value;
                }

                Task<string> Merchant(DailyBargainCharacter character, DailyPracticeAchievement? goal)
                {
                    lastRounds = 0;
                    lastSpent = 0;
                    return session.RunMerchantAsync(character, goal, Progress);
                }

                Task<string> Field(DailyBargainCharacter character, DailyPracticeAchievement? goal, bool reset)
                {
                    lastRounds = 0;
                    lastSpent = 0;
                    return session.RunFieldAsync(character, goal, reset, Progress);
                }

                void ChangedQueue()
                {
                    lock (gate)
                    {
                        SaveQueue(pending);
                        Publish(WithData(Status));
                    }
                }

                await DailyPracticeQueue.RunByMap(pending, Read, Merchant, Field, Stopped, ChangedQueue);
                if (!Stopped())
                {
                    // The queue may stamp levels without invoking its change callback.
                    ChangedQueue();
                    if (pending.Any(job => job.State != "completed"))
                        message = "练习已结束，队列仍有未完成项目。";
                }
            }
        }
        catch (OperationCanceledException) when (Stopped()) { }
        catch (StageHostException failure) when (Stopped() && failure.Kind == "stopped") { }
        catch (Exception failure)
        {
            var cause = failure.GetBaseException();
            error = cause is DailyBargainFault fault ? Localize(fault.Code, fault.Values) : Localize(cause.Message);
        }
        finally
        {
            lock (gate)
            {
                if (error.Length > 0)
                    (state, message) = ("error", "天赋技能练习操作失败。");
                else if (Stopped())
                    (state, message) = ("stopped", "已停止天赋技能练习。");
                cancellation!.Dispose();
                cancellation = null;
                Publish(WithData(Status with
                {
                    Connected = Status.Connected && (state is "ready" or "completed"), Busy = false, Running = false,
                    State = state, Message = message, Error = error
                }));
            }
        }

        void Progress(DailyBargainProgress progress)
        {
            lock (gate)
            {
                var current = snapshot!;
                snapshot = current with
                {
                    Potions = progress.Potions,
                    Characters = current.Characters.Select(character => character.Character == progress.Character.Character &&
                        character.Kind == progress.Character.Kind ? progress.Character.ForTraining(false) : character).ToArray(),
                    Achievements = progress.Achievements ?? current.Achievements
                };
                Publish(WithData(Status with
                {
                    CompletedUses = checked(Status.CompletedUses + progress.Rounds - lastRounds),
                    SpentPotions = checked(Status.SpentPotions + progress.Spent - lastSpent)
                }));
                lastRounds = progress.Rounds;
                lastSpent = progress.Spent;
            }
        }
    }

    private TalentPracticeStatusDto WithData(TalentPracticeStatusDto current)
    {
        const string language = "zh-CN";
        var talents = (snapshot?.Talents ?? []).ToDictionary(talent => talent.Kind, talent => talent.Names.In(language));
        string SkillName(int kind) => talents.GetValueOrDefault(kind) is { Length: > 0 } value ? value : $"#{kind}";
        var characters = (snapshot?.Characters ?? []).Select(character =>
        {
            long remainingToTarget = character.ForTraining(false).Remaining;
            var extended = character.ForTraining(true);
            return new TalentPracticeCharacterDto(character.Character, character.NameIn(language), character.Kind,
                SkillName(character.Kind), character.Level, character.MaxLevel, character.Experience,
                character.ExperienceCap, character.Remaining, character.PerUse, character.Cost, character.Full,
                character.TrainingDataReady, character.Previous, character.Target, character.MaximumExperience ?? character.Target,
                remainingToTarget, extended.TrainingDataReady ? extended.Remaining : remainingToTarget,
                character.BarValue, character.BarMax);
        }).ToArray();
        var budget = snapshot is null ? new TalentPracticeBudgetDto(UnknownItems: jobs.Count(job => job.State != "completed")) :
            DescribeBudget(jobs, snapshot);
        return current with
        {
            Potions = snapshot?.Potions ?? 0,
            Talents = talents.Select(talent => new TalentPracticeTalentDto(talent.Key, SkillName(talent.Key))).ToArray(),
            Characters = characters,
            Achievements = (snapshot?.Achievements ?? []).Select(goal => new TalentPracticeAchievementDto(
                goal.Kind, goal.Target, goal.Current, goal.Remaining, goal.Known)).ToArray(),
            Queue = jobs.Select(job => new TalentPracticeJobDto(job.Id, job.Kind, job.Character,
                snapshot is null ? "" : job.Select(snapshot.Characters)?.NameIn(language) ?? "", SkillName(job.Kind),
                job.Achievement, job.ContinuePastCap, job.State, Localize(job.Message), job.Level)).ToArray(),
            Budget = budget
        };
    }

    private static TalentPracticeBudgetDto DescribeBudget(DailyPracticeJob[] jobs, DailyPracticeSnapshot snapshot)
    {
        var budget = DailyPracticeQueue.Estimate(jobs, snapshot);
        return new(budget.Potions, budget.Uses, budget.UnknownItems, budget.Shortage(snapshot.Potions));
    }

    private static bool ValidJob(int kind, long character, bool achievement) =>
        (kind == 16 || DailyTalentPracticeProof.FieldKind(kind)) && (achievement || character > 0);

    private void SaveQueue(IEnumerable<DailyPracticeJob> values)
    {
        var next = values.ToArray();
        if (jobs.SequenceEqual(next) && File.Exists(queuePath))
            return;
        DailyJson.Write(queuePath, next);
        jobs = next;
    }

    private void Report(string message)
    {
        lock (gate)
            if (Status.State != "stopping")
                Publish(Status with { Message = Localize(message) });
    }

    internal static string Localize(string code, params object[] values) => code switch
    {
        "practice.travel" => "正在前往安全区…",
        "practice.casting" => "正在施放天赋技能…",
        "practice.recovering" => "正在核对上一次施放的结果…",
        "practice.restarting" => "正在重连游戏并恢复练习…",
        "practice.restart_resumed" => "已重新连接游戏，继续练习。",
        "practice.restart_failed" => "重连失败，请重新读取天赋技能练习数据。",
        "practice.achievement_complete" => "已达成练习成就目标。",
        "practice.achievement_missing" => "找不到对应的练习成就。",
        "practice.achievement_stalled" => "练习成就进度未增加。",
        "practice.achievement_unknown" => "暂时无法读取练习成就进度。",
        "practice.cast_failed" => "天赋技能施放失败。",
        "practice.effect_not_reset" => "切换地图后，天赋技能效果仍未重置。",
        "practice.map_reset_required" => "需要切换地图以重置天赋技能。",
        "practice.packs_required" => "请先解锁第 1 章和第 2 章卡带。",
        "practice.pending" => "上一次施放的结果尚未确认，请稍后重新读取。",
        "practice.queue_insufficient" => "天赋特效药不足，无法完成此练习项目。",
        "practice.queue_retry" => "此项目尚未完成，可重新运行练习队列。",
        "practice.reserve_full" => "天赋经验已达到储存上限。",
        "practice.retry_exhausted" => "重试后仍无法确认技能生效，已停止练习。",
        "practice.safe_area_unavailable" => "找不到可用于练习的安全区。",
        "practice.skill_changed" => "角色的天赋技能已变化，请重新读取。",
        "practice.test_complete" => "本次练习已完成。",
        "practice.travel_timeout" => "前往安全区超时。",
        "bargain.travel" => "正在前往商人处…",
        "bargain.training" => "正在练习砍价…",
        "bargain.account_changed" => "游戏账号已变化，请重新连接。",
        "bargain.budget_reached" => "已用完本次练习的天赋特效药预算。",
        "bargain.character_unavailable" => "当前角色无法使用此天赋技能。",
        "bargain.close_changed" => "离开商店后，角色经验或背包资源与预期不符。",
        "bargain.cost_changed" => "天赋特效药消耗已变化，请重新读取。",
        "bargain.data_incomplete" => "天赋练习数据不完整，请重新读取。",
        "bargain.existing_discount" => "商店已有折扣，请先退出当前折扣再练习砍价。",
        "bargain.exit_unconfirmed" => "无法确认已退出商店折扣。",
        "bargain.experience_changed" => "角色天赋经验已变化，请重新读取。",
        "bargain.gold_changed" => "金币数量与预期不符，已停止砍价。",
        "bargain.maximum" => "天赋已达到最高等级。",
        "bargain.merchant_changed" => "当前商人已变化，已停止砍价。",
        "bargain.no_growth" => "当前练习无法增加天赋经验。",
        "bargain.potions_changed" => "天赋特效药数量已变化，请重新读取。",
        "bargain.preview_changed" => "练习条件已变化，请重新读取后再试。",
        "bargain.response_changed" => "游戏返回的砍价结果与预期不符。",
        "bargain.result_missing" => "未收到游戏的砍价结果。",
        "bargain.shop_result_changed" => "商店显示的砍价结果已变化。",
        "bargain.shortage" when values is [var needed, var available, var shortage] =>
            $"天赋特效药不足。需要 {needed} 个，现有 {available} 个，还差 {shortage} 个。",
        "bargain.shortage" => "天赋特效药不足。",
        "bargain.stopped" => "已停止练习。",
        "bargain.surface_timeout" => "等待天赋技能或商店界面超时。",
        "bargain.upgrade" => "本级天赋经验已满，可以升星。",
        _ => code
    };

    private void Publish(TalentPracticeStatusDto value)
    {
        status = value;
        Changed?.Invoke(value);
    }

    internal interface IPracticeSession : IDisposable
    {
        string Account { get; }
        string Player { get; }
        Task<DailyPracticeSnapshot> ReadAsync();
        Task<string> RunMerchantAsync(DailyBargainCharacter character, DailyPracticeAchievement? goal,
            Action<DailyBargainProgress> progress);
        Task<string> RunFieldAsync(DailyBargainCharacter character, DailyPracticeAchievement? goal, bool reset,
            Action<DailyBargainProgress> progress);
    }
}
