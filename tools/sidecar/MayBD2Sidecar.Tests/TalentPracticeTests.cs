using Dustweave;

namespace MayBD2Sidecar.Tests;

public sealed partial class SidecarServerTests
{
    [Fact]
    public async Task PracticePersistsQueueAndProjectsBudgetFromLatestSnapshot()
    {
        using var root = new TestRoot();
        var session = new FakePracticeSession { Snapshot = PracticeFixture(potions: 3) };
        var practice = new TalentPracticeController(root.Path, (_, _, _) =>
            Task.FromResult<TalentPracticeController.IPracticeSession>(session));
        Assert.Empty(practice.Status.Queue);
        practice.SetQueue([new("xp", 2, 101, false, false), new("achievement", 2, 0, true, false)]);
        Assert.Equal(2, practice.Status.Budget.UnknownItems);
        Assert.True(File.Exists(Path.Combine(root.Path, "tools", "practice", "queue.json")));

        await practice.RefreshAsync();
        var status = practice.Status;
        Assert.True(status.Connected);
        Assert.Equal("ready", status.State);
        Assert.Equal("account", status.Account);
        Assert.Equal("player", status.Player);
        Assert.Equal(3, status.Potions);
        Assert.Equal("冲刺", Assert.Single(status.Talents).Name);
        var character = Assert.Single(status.Characters);
        Assert.Equal("旅人", character.Name);
        Assert.Equal((0L, 10L, 25L, 10L, 25L, 0L, 10L), (character.Previous, character.Target,
            character.MaximumExperience, character.RemainingToTarget, character.RemainingToCap, character.BarValue, character.BarMax));
        Assert.Equal(2, Assert.Single(status.Achievements).Remaining);
        // Both XP uses also advance the achievement, so only two uses are needed.
        Assert.Equal(new TalentPracticeBudgetDto(4, 2, 0, 1), status.Budget);
        Assert.Equal(1, status.Queue[0].Level);

        Assert.Throws<ArgumentException>(() =>
            practice.SetQueue([new("repeat", 2, 101, false, false), new("repeat", 16, 2, false, false)]));
        Assert.Throws<ArgumentException>(() => practice.SetQueue([new(null, 99, 1, false, false)]));
        Assert.Equal(status.Queue, practice.Status.Queue);
        var reloaded = new TalentPracticeController(root.Path, (_, _, _) => throw new InvalidOperationException());
        Assert.Equal(new[] { "xp", "achievement" }, reloaded.Status.Queue.Select(job => job.Id));
        Assert.Equal(1, reloaded.Status.Queue[0].Level);
        Assert.False(reloaded.Status.Connected);

        session.Snapshot = session.Snapshot with
        {
            Characters = [session.Snapshot.Characters[0] with { Level = 2 }]
        };
        await practice.RefreshAsync();
        Assert.Equal("achievement", Assert.Single(practice.Status.Queue).Id);
    }

    [Fact]
    public async Task PracticeLocalizesReportsQueueMessagesAndFaultsWithLegacyExperienceData()
    {
        using var root = new TestRoot();
        var snapshot = PracticeFixture(potions: 20);
        var legacy = snapshot.Characters[0] with { Experience = 8, Previous = 5, MaximumExperience = null };
        var session = new FakePracticeSession { Snapshot = snapshot with { Characters = [legacy] } };
        session.Field = (_, _) => throw new DailyBargainFault("bargain.shortage", 20, 12, 8);
        var practice = new TalentPracticeController(root.Path, (_, report, _) =>
        {
            report("practice.travel");
            return Task.FromResult<TalentPracticeController.IPracticeSession>(session);
        });
        var messages = new List<string>();
        practice.Changed += status => messages.Add(status.Message);
        practice.SetQueue([new("field", 2, 101, false, false)]);
        await practice.StartAsync();

        Assert.Contains("正在前往安全区…", messages);
        Assert.Equal("error", practice.Status.State);
        Assert.Equal("天赋特效药不足。需要 20 个，现有 12 个，还差 8 个。", practice.Status.Error);
        Assert.Equal("此项目尚未完成，可重新运行练习队列。", Assert.Single(practice.Status.Queue).Message);
        var character = Assert.Single(practice.Status.Characters);
        Assert.Equal((5L, 10L, 10L, 2L, 2L, 3L, 5L), (character.Previous, character.Target,
            character.MaximumExperience, character.RemainingToTarget, character.RemainingToCap, character.BarValue, character.BarMax));
    }

    [Fact]
    public async Task PracticeRunsFieldAndMerchantQueueAndWaitsForSettlementOnStop()
    {
        using var root = new TestRoot();
        var fixture = PracticeFixture(potions: 10);
        var character = fixture.Characters[0];
        var merchant = character with { Kind = 16, Character = 102, Name = "商人" };
        var session = new FakePracticeSession { Snapshot = fixture with { Characters = [character, merchant] } };
        var practice = new TalentPracticeController(root.Path, (_, _, _) =>
            Task.FromResult<TalentPracticeController.IPracticeSession>(session));
        var inMerchant = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var settled = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        session.Field = (trained, progress) =>
        {
            progress(new(trained with { Experience = 10 }, 6, 2, 4));
            return Task.FromResult("bargain.upgrade");
        };
        session.Merchant = async (trained, progress) =>
        {
            inMerchant.SetResult();
            await settled.Task;
            progress(new(trained with { Experience = 5 }, 4, 1, 2));
            return "bargain.stopped";
        };
        practice.SetQueue([new("field", 2, 101, false, false), new("merchant", 16, 102, false, false)]);

        var run = practice.StartAsync();
        try
        {
            await inMerchant.Task.WaitAsync(TimeSpan.FromSeconds(5));
            Assert.Equal("completed", practice.Status.Queue[0].State);
            Assert.Equal("running", practice.Status.Queue[1].State);
            var stop = practice.StopAsync();
            Assert.Equal("stopping", practice.Status.State);
            Assert.False(stop.IsCompleted);
            Assert.False(session.Disposed);
            settled.SetResult();
            await stop.WaitAsync(TimeSpan.FromSeconds(5));
            Assert.True(session.Disposed);
            Assert.Equal("stopped", practice.Status.State);
            Assert.False(practice.Status.Connected);
            Assert.False(practice.Status.Busy);
            Assert.Equal("pending", practice.Status.Queue[1].State);
            Assert.Equal(3, practice.Status.CompletedUses);
            Assert.Equal(6, practice.Status.SpentPotions);
        }
        finally
        {
            settled.TrySetResult();
            await run.WaitAsync(TimeSpan.FromSeconds(5));
        }
    }

    [Fact]
    public async Task ServerRoutesPracticeCommandsWithReadyAndStatusEvents()
    {
        var practice = new FakePracticeController();
        using var input = new StringReader(string.Join('\n',
            """{"cmd":"practice.state","id":"initial"}""",
            """{"cmd":"practice.queue.set","id":"set","jobs":[{"kind":2,"character":101,"achievement":false,"continuePastCap":true}]}""",
            """{"cmd":"practice.refresh","id":"refresh"}""",
            """{"cmd":"practice.start","id":"start"}""",
            """{"cmd":"soul.start","id":"blocked"}""",
            """{"cmd":"practice.stop","id":"stop"}""",
            """{"cmd":"practice.state","id":"stopped"}"""));
        using var output = new StringWriter();
        await new SidecarServer(input, output, new FakeSoulController(), new FakeLastNight(),
            new FakeFishing(), new FakeTerritory(), new FakeTerritoryDefense(), practice: practice).RunAsync();

        var events = ReadEvents(output);
        Assert.False(events[0].GetProperty("practice").GetProperty("running").GetBoolean());
        Assert.Empty(Reply(events, "initial", "practice.state").GetProperty("status").GetProperty("queue").EnumerateArray());
        var item = Assert.Single(Reply(events, "set", "practice.state").GetProperty("status").GetProperty("queue").EnumerateArray());
        Assert.Equal(2, item.GetProperty("kind").GetInt32());
        Assert.True(item.GetProperty("continuePastCap").GetBoolean());
        foreach (string id in new[] { "refresh", "start", "stop" })
            AssertAck(Reply(events, id, "ack"), id, $"practice.{id}");
        Assert.Equal("another_feature_running", Reply(events, "blocked", "error").GetProperty("code").GetString());
        Assert.Equal("stopped", Reply(events, "stopped", "practice.state").GetProperty("status").GetProperty("state").GetString());
        Assert.Contains(Statuses(events, "practice"), item => item.GetProperty("running").GetBoolean());
    }

    private static DailyPracticeSnapshot PracticeFixture(long potions) => new(
        [new DailyBargainCharacter(101, 5, "旅人", 1, 3, 201, 12, 0, 0, 10, 5, 2) { Kind = 2, MaximumExperience = 25 }],
        potions, [new(2, 1, 2, 5, 3, true)])
    {
        Talents = [new(2, new("冲刺", "", ""))]
    };

    private sealed class FakePracticeSession : TalentPracticeController.IPracticeSession
    {
        public required DailyPracticeSnapshot Snapshot { get; set; }
        public Func<DailyBargainCharacter, Action<DailyBargainProgress>, Task<string>>? Merchant { get; set; }
        public Func<DailyBargainCharacter, Action<DailyBargainProgress>, Task<string>>? Field { get; set; }
        public bool Disposed { get; private set; }
        public string Account => "account";
        public string Player => "player";
        public Task<DailyPracticeSnapshot> ReadAsync() => Task.FromResult(Snapshot);
        public Task<string> RunMerchantAsync(DailyBargainCharacter character, DailyPracticeAchievement? goal,
            Action<DailyBargainProgress> progress) => Merchant!(character, progress);
        public Task<string> RunFieldAsync(DailyBargainCharacter character, DailyPracticeAchievement? goal, bool reset,
            Action<DailyBargainProgress> progress) => Field!(character, progress);
        public void Dispose() => Disposed = true;
    }

    private sealed class FakePracticeController : ITalentPracticeController
    {
        public TalentPracticeStatusDto Status { get; private set; } = new();
        public event Action<TalentPracticeStatusDto>? Changed;

        public void SetQueue(IReadOnlyList<TalentPracticeJobInput> jobs) => Publish(Status with
        {
            Queue = jobs.Select(job => new TalentPracticeJobDto(job.Id ?? "generated", job.Kind, job.Character,
                "", "", job.Achievement, job.ContinuePastCap, "pending", "", null)).ToArray()
        });

        public Task RefreshAsync() => Publish(Status with { Connected = true, Potions = 5 });
        public Task StartAsync() => Publish(Status with { Running = true, Busy = true, State = "running" });
        public Task StopAsync() => Publish(Status with { Running = false, Busy = false, Connected = false, State = "stopped" });

        private Task Publish(TalentPracticeStatusDto status)
        {
            Status = status;
            Changed?.Invoke(status);
            return Task.CompletedTask;
        }
    }
}
