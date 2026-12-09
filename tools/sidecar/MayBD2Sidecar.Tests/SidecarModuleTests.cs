using System.Text.Json;

namespace MayBD2Sidecar.Tests;

public sealed partial class SidecarServerTests
{
    [Fact]
    public async Task ShutdownWarningIdentifiesTheFeatureThatFailedToStop()
    {
        var fishing = new FakeFishing { StopCompletion = Task.FromException(new IOException("连接已断开。")) };
        var events = await RunModulesAsync(new FakeLastNight(), fishing, new FakeTerritory());

        var log = Assert.Single(events, evt => TypeOf(evt) == "log");
        Assert.Equal("fishing", log.GetProperty("feature").GetString());
        Assert.Equal("warn", log.GetProperty("level").GetString());
        Assert.Equal("「自动钓鱼」停止失败。连接已断开。", log.GetProperty("message").GetString());
    }

    [Fact]
    public async Task LastNightSupportsReadOptimizeSaveAndStop()
    {
        var lastnight = new FakeLastNight();
        var events = await RunModulesAsync(lastnight, new FakeFishing(), new FakeTerritory(),
            """{"cmd":"lastnight.get_state","id":"initial"}""",
            """{"cmd":"lastnight.configure","id":"config","settings":{"minutes":9,"threads":3,"intensity":"full","applyMainOptions":true}}""",
            """{"cmd":"lastnight.read","id":"read"}""",
            """{"cmd":"lastnight.optimize","id":"optimize"}""",
            """{"cmd":"lastnight.save","id":"save"}""",
            """{"cmd":"lastnight.stop","id":"stop"}""");

        var ready = events[0];
        Assert.Equal(new[] { "soul", "lastnight", "fishing", "territory", "territorydefense", "practice" },
            ready.GetProperty("features").Deserialize<string[]>());
        Assert.False(ready.GetProperty("lastnight").GetProperty("running").GetBoolean());
        Assert.True(ready.GetProperty("lastnight").GetProperty("status").TryGetProperty("canSave", out _));
        Assert.Equal(5, Reply(events, "initial", "lastnight.state").GetProperty("settings").GetProperty("minutes").GetInt32());
        var configured = Reply(events, "config", "lastnight.state").GetProperty("settings");
        Assert.Equal(9, configured.GetProperty("minutes").GetInt32());
        Assert.Equal(3, configured.GetProperty("threads").GetInt32());
        Assert.Equal("full", configured.GetProperty("intensity").GetString());
        Assert.True(configured.GetProperty("applyMainOptions").GetBoolean());
        foreach (string id in new[] { "read", "optimize", "save", "stop" })
            AssertAck(Reply(events, id, "ack"), id, "lastnight." + id);

        var statuses = Statuses(events, "lastnight");
        Assert.Equal(new[] { "ready", "done", "done", "stopped" },
            statuses.Select(s => s.GetProperty("state").GetString()));
        Assert.True(statuses[0].GetProperty("hasCapture").GetBoolean());
        Assert.Equal(450L, statuses[1].GetProperty("bestDamage").GetInt64());
        Assert.True(statuses[1].GetProperty("canSave").GetBoolean());
        Assert.False(statuses[2].GetProperty("canSave").GetBoolean());
        Assert.Equal(1, lastnight.ShutdownCalls);
    }

    [Fact]
    public async Task FishingStreamsConnectionRunAndStopSnapshots()
    {
        var events = await RunModulesAsync(new FakeLastNight(), new FakeFishing(), new FakeTerritory(),
            """{"cmd":"fishing.get_state","id":"initial"}""",
            """{"cmd":"fishing.configure","id":"config","castGauge":0.5,"autoSell":false}""",
            """{"cmd":"fishing.connect","id":"connect"}""",
            """{"cmd":"fishing.start","id":"start"}""",
            """{"cmd":"fishing.stop","id":"stop"}""");

        Assert.False(events[0].GetProperty("fishing").GetProperty("status").GetProperty("connected").GetBoolean());
        Assert.Equal(1000, Reply(events, "initial", "fishing.state").GetProperty("settings").GetProperty("nextCastMilliseconds").GetInt32());
        var configured = Reply(events, "config", "fishing.state").GetProperty("settings");
        Assert.Equal(.5, configured.GetProperty("castGauge").GetDouble());
        Assert.False(configured.GetProperty("autoSell").GetBoolean());
        foreach (string id in new[] { "connect", "start", "stop" })
            AssertAck(Reply(events, id, "ack"), id, "fishing." + id);

        var statuses = Statuses(events, "fishing");
        Assert.Single(statuses[0].GetProperty("maps").EnumerateArray());
        Assert.True(statuses[0].GetProperty("connected").GetBoolean());
        Assert.True(statuses[1].GetProperty("busy").GetBoolean());
        Assert.Equal(3, statuses[1].GetProperty("catches").GetInt32());
        Assert.False(statuses[2].GetProperty("busy").GetBoolean());
    }

    [Fact]
    public async Task TerritoryStreamsConnectionRunAndStopSnapshots()
    {
        var events = await RunModulesAsync(new FakeLastNight(), new FakeFishing(), new FakeTerritory(),
            """{"cmd":"territory.get_state","id":"initial"}""",
            """{"cmd":"territory.configure","id":"config","cooking":true,"plantingBudget":12000}""",
            """{"cmd":"territory.connect","id":"connect"}""",
            """{"cmd":"territory.start","id":"start"}""",
            """{"cmd":"territory.stop","id":"stop"}""");

        Assert.False(events[0].GetProperty("territory").GetProperty("status").GetProperty("ready").GetBoolean());
        Assert.Equal(3, Reply(events, "initial", "territory.state").GetProperty("settings").GetProperty("recipeId").GetInt32());
        var configured = Reply(events, "config", "territory.state").GetProperty("settings");
        Assert.True(configured.GetProperty("cooking").GetBoolean());
        Assert.Equal(12000L, configured.GetProperty("plantingBudget").GetInt64());
        foreach (string id in new[] { "connect", "start", "stop" })
            AssertAck(Reply(events, id, "ack"), id, "territory." + id);

        var statuses = Statuses(events, "territory");
        Assert.True(statuses[0].GetProperty("recipes")[0].GetProperty("unlocked").GetBoolean());
        Assert.True(statuses[1].GetProperty("running").GetBoolean());
        Assert.Equal(4, statuses[1].GetProperty("ores").GetInt32());
        Assert.False(statuses[2].GetProperty("running").GetBoolean());
    }

    [Fact]
    public async Task TerritoryDefenseDispatchesAllCommandsAndStreamsStatus()
    {
        var defense = new FakeTerritoryDefense();
        var events = await RunModulesAsync(new FakeLastNight(), new FakeFishing(), new FakeTerritory(), defense,
            """{"cmd":"territorydefense.get_state","id":"initial"}""",
            """{"cmd":"territorydefense.configure","id":"config","settings":{"mode":"BossRush","maxRounds":4}}""",
            """{"cmd":"territorydefense.connect","id":"connect"}""",
            """{"cmd":"territorydefense.start","id":"start"}""",
            """{"cmd":"territorydefense.stop","id":"stop"}""",
            """{"cmd":"territorydefense.get_state","id":"stopped"}""");

        Assert.False(events[0].GetProperty("territorydefense").GetProperty("running").GetBoolean());
        Assert.Equal("Progression", Reply(events, "initial", "territorydefense.state")
            .GetProperty("settings").GetProperty("mode").GetString());
        var configured = Reply(events, "config", "territorydefense.state").GetProperty("settings");
        Assert.Equal("BossRush", configured.GetProperty("mode").GetString());
        Assert.Equal(4, configured.GetProperty("maxRounds").GetInt32());
        foreach (string id in new[] { "connect", "start", "stop" })
            AssertAck(Reply(events, id, "ack"), id, "territorydefense." + id);

        var statuses = Statuses(events, "territorydefense");
        Assert.Equal(3, statuses.Length);
        Assert.True(statuses[0].GetProperty("connected").GetBoolean());
        Assert.True(statuses[0].GetProperty("canStart").GetBoolean());
        Assert.True(statuses[1].GetProperty("running").GetBoolean());
        Assert.Equal(2, statuses[1].GetProperty("completedRounds").GetInt32());
        Assert.Equal("stopped", statuses[2].GetProperty("reason").GetString());
        Assert.False(statuses[2].GetProperty("connected").GetBoolean());
        Assert.False(Reply(events, "stopped", "territorydefense.state").GetProperty("running").GetBoolean());
        Assert.Equal(1, defense.ShutdownCalls);
    }

    [Theory]
    [InlineData("soul", "fishing.start", "魂之盘")]
    [InlineData("lastnight", "territory.connect", "末日配装")]
    [InlineData("fishing", "lastnight.read", "自动钓鱼")]
    [InlineData("territory", "lastnight.save", "领地助手")]
    [InlineData("territory", "soul.start", "领地助手")]
    [InlineData("soul", "lastnight.optimize", "魂之盘")]
    [InlineData("soul", "territorydefense.start", "魂之盘")]
    [InlineData("fishing", "territorydefense.connect", "自动钓鱼")]
    [InlineData("territorydefense", "territory.start", "领地保卫战")]
    [InlineData("territorydefense-running", "soul.start", "领地保卫战")]
    public async Task CrossModuleExclusionIncludesConnectingAndSaving(string active, string command, string label)
    {
        var soul = new FakeSoulController();
        var lastnight = new FakeLastNight();
        var fishing = new FakeFishing();
        var territory = new FakeTerritory();
        var defense = new FakeTerritoryDefense();
        switch (active)
        {
            case "soul": _ = soul.StartAsync(false); break;
            case "lastnight": lastnight.SetSaving(); break;
            case "fishing": fishing.SetConnecting(); break;
            case "territory": territory.SetConnecting(); break;
            case "territorydefense": defense.SetConnecting(); break;
            case "territorydefense-running": await defense.StartAsync(); break;
        }

        using var input = new StringReader(JsonSerializer.Serialize(new { cmd = command, id = "blocked" }));
        using var output = new StringWriter();
        await new SidecarServer(input, output, soul, lastnight, fishing, territory, defense).RunAsync();

        var events = ReadEvents(output);
        var error = Reply(events, "blocked", "error");
        Assert.Equal("another_feature_running", error.GetProperty("code").GetString());
        Assert.Contains(label, error.GetProperty("message").GetString());
        Assert.DoesNotContain(events, e => TypeOf(e) == "ack");
    }

    [Fact]
    public async Task ConnectPushesAsyncStatusAndKeepsJsonlResponsive()
    {
        var connected = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var input = new CommandReader();
        using var output = new EventWriter();
        var fishing = new FakeFishing { ConnectCompletion = connected.Task };
        var server = new SidecarServer(input, output, new FakeSoulController(), new FakeLastNight(),
            fishing, new FakeTerritory(), new FakeTerritoryDefense()).RunAsync();
        try
        {
            await output.ReadAsync("ready");
            input.Add("""{"cmd":"fishing.connect","id":"connect"}""");
            var busy = await output.ReadAsync("fishing.status");
            Assert.True(busy.GetProperty("status").GetProperty("busy").GetBoolean());
            AssertAck(await output.ReadAsync("ack"), "connect", "fishing.connect");

            input.Add("""{"cmd":"ping","id":"ping"}""");
            Assert.Equal("ping", (await output.ReadAsync("pong")).GetProperty("id").GetString());
            input.Add("""{"cmd":"territory.start","id":"blocked"}""");
            Assert.Equal("another_feature_running", (await output.ReadAsync("error")).GetProperty("code").GetString());

            connected.SetResult();
            var complete = (await output.ReadAsync("fishing.status")).GetProperty("status");
            Assert.True(complete.GetProperty("connected").GetBoolean());
            Assert.False(complete.GetProperty("busy").GetBoolean());
            input.Add("""{"cmd":"territory.connect","id":"allowed"}""");
            await output.ReadAsync("territory.status");
            AssertAck(await output.ReadAsync("ack"), "allowed", "territory.connect");
        }
        finally
        {
            connected.TrySetResult();
            input.Complete();
            await server.WaitAsync(TimeSpan.FromSeconds(12));
        }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task EofAndShutdownAwaitEveryController(bool explicitShutdown)
    {
        var completion = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var soul = new FakeSoulController();
        var lastnight = new FakeLastNight();
        var fishing = new FakeFishing();
        var territory = new FakeTerritory();
        var defense = new FakeTerritoryDefense { StopCompletion = completion.Task };
        _ = soul.StartAsync(false);
        lastnight.SetSaving();
        _ = fishing.StartAsync();
        _ = territory.StartAsync();
        await defense.StartAsync();

        using var input = new StringReader(explicitShutdown ? """{"cmd":"shutdown","id":"exit"}""" : "");
        using var output = new StringWriter();
        var server = new SidecarServer(input, output, soul, lastnight, fishing, territory, defense).RunAsync();
        try
        {
            await Task.WhenAll(lastnight.ShutdownStarted.Task, fishing.ShutdownStarted.Task,
                territory.ShutdownStarted.Task, defense.ShutdownStarted.Task).WaitAsync(TimeSpan.FromSeconds(5));
            Assert.False(server.IsCompleted);
        }
        finally
        {
            completion.TrySetResult();
            await server.WaitAsync(TimeSpan.FromSeconds(12));
        }

        Assert.Equal(1, soul.StopCalls);
        Assert.Equal(1, lastnight.ShutdownCalls);
        Assert.Equal(1, fishing.ShutdownCalls);
        Assert.Equal(1, territory.ShutdownCalls);
        Assert.Equal(1, defense.ShutdownCalls);
        Assert.False(soul.Running);
        Assert.False(lastnight.Running || fishing.Running || territory.Running || defense.Running);
        var events = ReadEvents(output);
        if (explicitShutdown)
            AssertAck(events[^1], "exit", "shutdown");
        else
            Assert.DoesNotContain(events, e => TypeOf(e) == "ack");
    }

    [Fact]
    public async Task BadModuleSettingsDoNotInterruptServing()
    {
        var events = await RunModulesAsync(new FakeLastNight(), new FakeFishing(), new FakeTerritory(),
            """{"cmd":"lastnight.configure","id":"wrong-type","threads":"auto"}""",
            """{"cmd":"fishing.configure","id":"not-an-object","settings":null}""",
            """{"cmd":"territory.get_state","id":"state"}""");

        foreach (string id in new[] { "wrong-type", "not-an-object" })
            Assert.Equal("invalid_command", Reply(events, id, "error").GetProperty("code").GetString());
        Assert.Equal("territory.state", TypeOf(Reply(events, "state", "territory.state")));
    }

    [Fact]
    public async Task ModulePreferencesRoundTripUnderTheSidecarRoot()
    {
        using var root = new TestRoot();
        const string rootKey = "BD2.LocalIpc.SuiteDataRoot.v1";
        var previous = AppDomain.CurrentDomain.GetData(rootKey);
        AppDomain.CurrentDomain.SetData(rootKey, root.Path);
        try
        {
            var lastnight = new LastNightController(root.Path);
            var fishing = new FishingController();
            var territory = new TerritoryController();
            lastnight.Configure(new(1441, -2, "unexpected"));
            fishing.Configure(new() { CastGauge = 1, NextCastMilliseconds = -20, KeepLegendary = false });
            territory.Configure(new() { CookingBatch = 0, IntervalMs = 200, PlantingBudget = 1400 });

            var reloadedLastNight = new LastNightController(root.Path);
            Assert.Equal(new LastNightSettingsDto(1440, 0, "balanced"), reloadedLastNight.Settings);
            Assert.Equal(new FishingSettingsDto
            {
                CastGauge = .95, NextCastMilliseconds = 0, KeepLegendary = false
            }, new FishingController().Settings);
            Assert.Equal(new TerritorySettingsDto
            {
                CookingBatch = 1, IntervalMs = 200, PlantingBudget = 1400
            }, new TerritoryController().Settings);
            foreach (string tool in new[] { "lastnight", "fishing", "territory" })
                Assert.True(File.Exists(Path.Combine(root.Path, "tools", tool, "settings.json")));
            await Task.WhenAll(lastnight.StopAsync(), reloadedLastNight.StopAsync(), fishing.StopAsync(), territory.StopAsync());
        }
        finally
        {
            AppDomain.CurrentDomain.SetData(rootKey, previous);
        }
    }

    private static SidecarServer CreateServer(TextReader input, TextWriter output, ISoulController soul,
        TimeSpan? shutdownTimeout = null) =>
        new(input, output, soul, new FakeLastNight(), new FakeFishing(), new FakeTerritory(),
            new FakeTerritoryDefense(), shutdownTimeout);

    private static Task<JsonElement[]> RunModulesAsync(ILastNightController lastnight, IFishingController fishing,
        ITerritoryController territory, params string[] commands) =>
        RunModulesAsync(lastnight, fishing, territory, new FakeTerritoryDefense(), commands);

    private static async Task<JsonElement[]> RunModulesAsync(ILastNightController lastnight, IFishingController fishing,
        ITerritoryController territory, ITerritoryDefenseController defense, params string[] commands)
    {
        using var input = new StringReader(string.Join('\n', commands));
        using var output = new StringWriter();
        await new SidecarServer(input, output, new FakeSoulController(), lastnight, fishing, territory, defense).RunAsync();
        return ReadEvents(output);
    }

    private static JsonElement Reply(JsonElement[] events, string id, string type) =>
        Assert.Single(events, e => TypeOf(e) == type && e.TryGetProperty("id", out var value) && value.GetString() == id);

    private static JsonElement[] Statuses(JsonElement[] events, string feature) =>
        events.Where(e => TypeOf(e) == feature + ".status").Select(e => e.GetProperty("status")).ToArray();

    private abstract class FakeModule<TSettings, TStatus>(TSettings settings, TStatus status)
        : ISidecarController<TSettings, TStatus>
    {
        public TSettings Settings { get; private set; } = settings;
        public TStatus Status { get; protected set; } = status;
        public bool Running { get; protected set; }
        public int ShutdownCalls { get; private set; }
        public TaskCompletionSource ShutdownStarted { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public Task StopCompletion { get; init; } = Task.CompletedTask;
        public event Action<TStatus>? Changed;

        public void Configure(TSettings value) => Settings = value;

        public Task StopAsync()
        {
            ShutdownCalls++;
            Running = false;
            ShutdownStarted.TrySetResult();
            return StopCompletion;
        }

        protected Task Report(TStatus value)
        {
            Status = value;
            Changed?.Invoke(value);
            return Task.CompletedTask;
        }
    }

    private sealed class FakeLastNight() : FakeModule<LastNightSettingsDto, LastNightStatusDto>(new(), new()), ILastNightController
    {
        public void SetSaving() => Status = Status with { BusyOp = "save", State = "saving" };
        public Task ReadAsync() => Report(Status with { State = "ready", HasCapture = true, BaselineDamage = 200 });
        public Task OptimizeAsync() => Report(Status with { State = "done", BestDamage = 450, HasResult = true, CanSave = true });
        public Task SaveAsync() => Report(Status with { State = "done", CanSave = false });
        public void Stop() => _ = Report(Status with { State = "stopped" });
    }

    private sealed class FakeFishing() : FakeModule<FishingSettingsDto, FishingStatusDto>(new(), new()), IFishingController
    {
        public Task? ConnectCompletion { get; init; }
        public void SetConnecting() => Status = Status with { Busy = true };

        public async Task ConnectAsync()
        {
            if (ConnectCompletion is not null)
            {
                await Report(Status with { Busy = true });
                await ConnectCompletion;
            }
            await Report(Status with { Connected = true, Busy = false, Maps = [new(1, "烟波湖", true)] });
        }

        public Task StartAsync()
        {
            Running = true;
            return Report(Status with { Connected = true, Running = true, Busy = true, Catches = 3 });
        }

        public void Stop()
        {
            Running = false;
            _ = Report(Status with { Connected = false, Running = false, Busy = false });
        }
    }

    private sealed class FakeTerritory() : FakeModule<TerritorySettingsDto, TerritoryStatusDto>(new(), new()), ITerritoryController
    {
        public void SetConnecting() => Status = Status with { Busy = true };

        public Task ConnectAsync() =>
            Report(Status with { Connected = true, Ready = true, Recipes = [new(3, "配方", true)] });

        public Task StartAsync()
        {
            Running = true;
            return Report(Status with { Connected = true, Running = true, Busy = true, Ores = 4 });
        }

        public void Stop()
        {
            Running = false;
            _ = Report(Status with { Connected = false, Running = false, Busy = false });
        }
    }

    private sealed class FakeTerritoryDefense()
        : FakeModule<TerritoryDefenseSettingsDto, TerritoryDefenseStatusDto>(new(), new()), ITerritoryDefenseController
    {
        public void SetConnecting() => Status = Status with { Busy = true };

        public Task ConnectAsync() => Report(Status with { Connected = true, CanStart = true });

        public Task StartAsync()
        {
            Running = true;
            return Report(Status with { Connected = true, Running = true, Busy = true, CompletedRounds = 2 });
        }

        public void Stop()
        {
            Running = false;
            _ = Report(Status with { Connected = false, Running = false, Busy = false, CanStart = false, Reason = "stopped" });
        }
    }
}
