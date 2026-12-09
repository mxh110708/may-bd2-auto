using System.Diagnostics;
using System.Text.Json.Serialization;
using Dustweave;
using Dustweave.LastNight;

namespace MayBD2Sidecar;

public interface ILastNightController : ISidecarController<LastNightSettingsDto, LastNightStatusDto>
{
    Task ReadAsync();
    Task OptimizeAsync();
    void Stop();
    Task SaveAsync();
}

public sealed record LastNightSettingsDto(
    [property: JsonPropertyName("minutes")] int Minutes = 5,
    [property: JsonPropertyName("threads")] int Threads = 0,
    [property: JsonPropertyName("intensity")] string Intensity = "balanced",
    [property: JsonPropertyName("applyMainOptions")] bool ApplyMainOptions = false)
{
    internal LastNightSettingsDto Normalize() => this with
    {
        Minutes = Math.Clamp(Minutes, 1, LastNightSearchSettings.MaximumMinutes),
        Threads = Math.Clamp(Threads, 0, 32),
        Intensity = Intensity is "light" or "full" ? Intensity : "balanced"
    };

    internal LastNightExecutionOptions ToExecution() => new(Threads, Intensity switch
    {
        "light" => LastNightComputeIntensity.Light,
        "full" => LastNightComputeIntensity.Full,
        _ => LastNightComputeIntensity.Balanced
    });
}

public sealed record LastNightStatusDto
{
    public string State { get; init; } = "ready";
    public string BusyOp { get; init; } = "";
    public string Message { get; init; } = "请读取当前游戏的末日配装。";
    public string Account { get; init; } = "";
    public string Player { get; init; } = "";
    public long BaselineDamage { get; init; }
    public long BestDamage { get; init; }
    public long SupportBonusHundredths { get; init; }
    public long Evaluations { get; init; }
    public double ElapsedSeconds { get; init; }
    public bool Settling { get; init; }
    public bool HasCapture { get; init; }
    public bool HasResult { get; init; }
    public bool CanSave { get; init; }
    public int FrontlineCount { get; init; }
    public string Error { get; init; } = "";
}

public sealed class LastNightController(string ipcRoot, string? settingsRoot = null) : ILastNightController
{
    private readonly object gate = new();
    private readonly string settingsPath = Path.Combine(settingsRoot ?? ipcRoot, "tools", "lastnight", "settings.json");
    private readonly CancellationTokenSource disposeCts = new();
    private volatile LastNightSettingsDto settings = LoadSettings(settingsRoot ?? ipcRoot);
    private volatile LastNightStatusDto status = new();
    private CancellationTokenSource? operationCts;
    private Task active = Task.CompletedTask;
    private Task? shutdown;
    private LastNightWorkflow? workflow;
    private LastNightGameState? captured;

    public LastNightSettingsDto Settings => settings;
    public LastNightStatusDto Status => status;
    public bool Running => Status.BusyOp.Length != 0;
    public event Action<LastNightStatusDto>? Changed;

    private static LastNightSettingsDto LoadSettings(string root) =>
        (DailyJson.TryRead<LastNightSettingsDto>(Path.Combine(root, "tools", "lastnight", "settings.json")) ?? new()).Normalize();

    public void Configure(LastNightSettingsDto value)
    {
        var normalized = value.Normalize();
        lock (gate)
        {
            DailyJson.Write(settingsPath, normalized);
            settings = normalized;
        }
    }

    public Task ReadAsync() => Begin("read", "reading", "正在读取游戏中的末日配装…", ReadCoreAsync);

    public Task OptimizeAsync() => Begin("optimize", "optimizing", "正在优化末日配装…", OptimizeCoreAsync);

    public Task SaveAsync() => Begin("save", "saving", "正在保存配装到游戏…", SaveCoreAsync);

    public void Stop()
    {
        lock (gate)
            operationCts?.Cancel();
    }

    public Task StopAsync()
    {
        lock (gate)
        {
            if (shutdown is not null)
                return shutdown;
            disposeCts.Cancel();
            var pending = active;
            return shutdown = Task.Run(async () =>
            {
                try { await pending; }
                finally
                {
                    workflow?.Dispose();
                    disposeCts.Dispose();
                }
            });
        }
    }

    private Task Begin(string operation, string state, string message, Func<CancellationToken, Task<LastNightStatusDto>> run)
    {
        lock (gate)
        {
            if (shutdown is not null || !active.IsCompleted)
                throw new InvalidOperationException("末日配装正在处理，请等待当前操作结束。");
            if (operation == "optimize" && !Status.HasCapture)
                throw new InvalidOperationException("请先读取当前游戏的末日配装。");
            if (operation == "save" && (!Status.HasResult || !Status.CanSave))
                throw new InvalidOperationException("请先完成配装优化。");

            var stop = CancellationTokenSource.CreateLinkedTokenSource(disposeCts.Token);
            operationCts = stop;
            var previous = operation == "read" ? new LastNightStatusDto() : Status;
            Publish(previous with
            {
                State = state, BusyOp = operation, Message = message, Error = "",
                CanSave = false, ElapsedSeconds = operation == "optimize" ? 0 : previous.ElapsedSeconds
            });
            active = Task.Run(async () =>
            {
                LastNightStatusDto final;
                try
                {
                    final = await run(stop.Token);
                }
                catch (Exception) when (stop.IsCancellationRequested)
                {
                    final = Status with { State = "stopped", Message = "已停止。", CanSave = previous.CanSave };
                }
                catch (Exception error)
                {
                    final = Status with
                    {
                        State = "error", Message = "末日配装操作失败。",
                        Error = DisplayError(error.Message), CanSave = previous.CanSave
                    };
                }

                lock (gate)
                {
                    operationCts = null;
                    stop.Dispose();
                    Publish(final with { BusyOp = "", Settling = false });
                }
            });
            return active;
        }
    }

    private async Task<LastNightStatusDto> ReadCoreAsync(CancellationToken token)
    {
        workflow?.Dispose();
        workflow = null;
        captured = null;
        LastNightCapturedAccount capture;
        string account;
        using (var session = await SidecarLastNightSession.OpenAsync(ipcRoot, Report, token))
        {
            account = session.Account;
            capture = await session.ReadCaptureAsync(token);
        }

        var preset = Settings.ToExecution();
        LastNightSettlementEvaluator? evaluator = null;
        var run = new LastNightWorkflow(Path.Combine(ipcRoot, "tools", "lastnight", "runs", account),
            value => evaluator = new LastNightSettlementEvaluator(value, LastNightNativeLibrary.Ensure(ipcRoot))
            {
                Execution = preset
            })
        {
            Execution = preset
        };
        try
        {
            var view = await run.BeginAsync(capture, token);
            long baseline = Damage(view.Result?.Baseline?.MeanDamage ?? 0);
            if (view.Result is null && capture.State.Plan.Fighters.Length > 0)
            {
                var state = capture.State;
                var support = LastNightSupportScoring.Evaluate(state.Inputs, state.Plan);
                var score = evaluator!.Settle(state.Inputs, state.Plan, (double)(support.BonusHundredths / 10000m), token);
                baseline = Damage(score.MeanDamage);
            }

            token.ThrowIfCancellationRequested();
            var final = WithView(Status with
            {
                State = "ready", Message = "已读取末日配装。", HasCapture = true, BaselineDamage = baseline
            }, view);
            workflow = run;
            captured = capture.State;
            return final;
        }
        catch
        {
            run.Dispose();
            throw;
        }
    }

    private async Task<LastNightStatusDto> OptimizeCoreAsync(CancellationToken stopSearch)
    {
        var current = Settings;
        var run = workflow!;
        run.Execution = current.ToExecution();
        var elapsed = Stopwatch.StartNew();
        long lastUpdate = Stopwatch.GetTimestamp();
        var progress = new OptimizationProgress(update =>
        {
            lock (gate)
            {
                if (Stopwatch.GetElapsedTime(lastUpdate) < TimeSpan.FromMilliseconds(300))
                    return;
                lastUpdate = Stopwatch.GetTimestamp();
                Publish(WithView(Status with
                {
                    Message = update.Settling ? "正在结算支援分配…" : "正在搜索前排配装…",
                    ElapsedSeconds = update.FrontlineElapsed.TotalSeconds,
                    Settling = update.Settling
                }, update.View) with { CanSave = false });
            }
        });

        var view = await run.OptimizeAsync(captured!, TimeSpan.FromMinutes(current.Minutes), progress,
            stopSearch, disposeCts.Token);
        bool stopped = stopSearch.IsCancellationRequested;
        return WithView(Status with
        {
            State = stopped ? "stopped" : "done",
            Message = stopped ? "已停止搜索，当前最优配装已保留。" : "配装优化完成。",
            ElapsedSeconds = elapsed.Elapsed.TotalSeconds
        }, view);
    }

    private async Task<LastNightStatusDto> SaveCoreAsync(CancellationToken token)
    {
        bool applyMainOptions = Settings.ApplyMainOptions;
        using var session = await SidecarLastNightSession.OpenAsync(ipcRoot, Report, token, captured!.Inputs);
        var saved = await workflow!.SaveAsync(session, applyMainOptions, token);
        return saved.Status switch
        {
            LastNightSaveStatus.Saved => Status with { State = "done", Message = "已保存配装到游戏。" },
            LastNightSaveStatus.Waiting => Status with
            {
                State = "error", Message = "尚未确认保存结果，可再次保存以核对游戏状态。",
                Error = DisplayError(saved.Detail), CanSave = true
            },
            _ => Status with { State = "error", Message = "游戏配装或可用资源已变化，请重新读取。", Error = DisplayError(saved.Detail) }
        };
    }

    private static string DisplayError(string code) => code switch
    {
        "lastnight.network_busy" => "游戏网络繁忙，请稍后重试。",
        "lastnight.main_option_invalid" => "目标专武词条已失效，请重新读取并寻优。",
        "lastnight.main_option_unavailable" => "游戏未提供零成本切换入口，无法应用专武词条。",
        "lastnight.readback_changed" => "回读结果与目标配装不一致，请核对游戏中的配装。",
        "lastnight.partially_applied" => "游戏已应用部分配装，再次保存时会核对剩余变更。",
        "lastnight.save_input_invalid" => "配装数据已变化，请重新读取后再保存。",
        "lastnight.save_in_progress" => "游戏仍在保存配装，请稍后重试。",
        "lastnight.account_changed" => "游戏账号或角色已切换，请重新读取数据。",
        "lastnight.deck_changed" or "lastnight.recalculate" => "游戏配装或装备已变化，请重新读取并寻优。",
        "lastnight.read_again" => "暂时无法确认游戏数据，请重新读取。",
        _ when code.StartsWith("lastnight.", StringComparison.Ordinal) => $"末日配装无法继续（{code}）。",
        _ => code
    };

    private void Report(string message)
    {
        lock (gate)
            Publish(Status with { Message = message });
    }

    private void Publish(LastNightStatusDto value)
    {
        status = value;
        Changed?.Invoke(value);
    }

    private static long Damage(decimal value) => decimal.ToInt64(decimal.Round(value));

    private static LastNightStatusDto WithView(LastNightStatusDto status, LastNightWorkflowView view)
    {
        var result = view.Result;
        var plan = result?.Plan ?? view.Search.Best.Plan;
        return status with
        {
            Account = view.Run.Header.Account,
            Player = view.Run.Header.Player,
            BaselineDamage = result?.Baseline is { } baseline ? Damage(baseline.MeanDamage) : status.BaselineDamage,
            BestDamage = Damage(result?.Final.MeanDamage ?? view.Search.Best.Damage),
            SupportBonusHundredths = result?.SupportAfter.BonusHundredths ?? 0,
            Evaluations = view.Search.Evaluations,
            FrontlineCount = plan.Fighters.Length,
            HasResult = result is not null,
            CanSave = result is not null
        };
    }

    private sealed class OptimizationProgress(Action<LastNightOptimizationProgress> report)
        : IProgress<LastNightOptimizationProgress>
    {
        public void Report(LastNightOptimizationProgress value) => report(value);
    }
}
