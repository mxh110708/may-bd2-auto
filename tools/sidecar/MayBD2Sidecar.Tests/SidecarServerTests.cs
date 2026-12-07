using System.Text;
using System.Text.Json;
using System.Threading.Channels;
using Dustweave.Soul;

namespace MayBD2Sidecar.Tests;

public sealed class SidecarServerTests
{
    [Fact]
    public async Task PingRepliesAndEofStopsController()
    {
        var controller = new FakeSoulController();
        var events = await RunAsync(controller, """{"cmd":"ping","id":"ping-1"}""");

        Assert.Equal(2, events.Length);
        Assert.Equal("ready", TypeOf(events[0]));
        Assert.False(events[0].GetProperty("running").GetBoolean());
        Assert.Equal("soul", events[0].GetProperty("features")[0].GetString());
        Assert.Equal("pong", TypeOf(events[1]));
        Assert.Equal("ping-1", events[1].GetProperty("id").GetString());
        Assert.Equal(1, controller.StopCalls);
    }

    [Fact]
    public async Task GetStateReturnsNormalizedSettingsAndInitialStatus()
    {
        using var root = new TestRoot();
        string path = Path.Combine(root.Path, "tools", "soul", "settings.json");
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, """{"WorkerLimit":0,"ChapterCandidates":[-1,1000]}""");

        var events = await RunAsync(new SoulSessionController(root.Path),
            """{"cmd":"soul.get_state","id":"initial"}""");
        var state = events[1];

        Assert.Equal("soul.state", TypeOf(state));
        Assert.Equal("initial", state.GetProperty("id").GetString());
        Assert.False(state.GetProperty("running").GetBoolean());
        Assert.Equal("ready", state.GetProperty("status").GetProperty("state").GetString());
        Assert.Equal("", state.GetProperty("status").GetProperty("message").GetString());
        AssertSettings(state.GetProperty("settings"), 3, [3000, 1000, 3000, 10000, 3000]);
    }

    [Fact]
    public async Task ConfigureNormalizesAndPersistsSettings()
    {
        using var root = new TestRoot();
        int[] expected = [1000, 3000, 30000, 10000, 10000];
        var events = await RunAsync(new SoulSessionController(root.Path),
            """{"cmd":"soul.configure","id":"configure","workerLimit":9,"chapterCandidates":[1000,0,30000,42,10000]}""");

        Assert.Equal("soul.state", TypeOf(events[1]));
        Assert.Equal("configure", events[1].GetProperty("id").GetString());
        AssertSettings(events[1].GetProperty("settings"), 3, expected);
        Assert.True(File.Exists(Path.Combine(root.Path, "tools", "soul", "settings.json")));
        var reloaded = new SoulSessionController(root.Path).Settings;
        Assert.Equal(3, reloaded.WorkerLimit);
        Assert.Equal(expected, reloaded.ChapterCandidates);
    }

    [Fact]
    public async Task RunningSoulStreamsChangesRejectsDuplicateStartAndReportsFault()
    {
        var controller = new FakeSoulController();
        var input = new CommandReader();
        var output = new EventWriter();
        Task server = new SidecarServer(input, output, controller).RunAsync();
        try
        {
            await output.ReadAsync("ready");
            input.Add("""{"cmd":"soul.start","id":"start","resume":true}""");
            AssertAck(await output.ReadAsync("ack"), "start", "soul.start");
            Assert.True(controller.Resume);

            controller.Report("connecting", "Connecting to game");
            var status = await output.ReadAsync("soul.status");
            Assert.True(status.GetProperty("running").GetBoolean());
            Assert.Equal("connecting", status.GetProperty("status").GetProperty("state").GetString());
            Assert.Equal("Connecting to game", (await output.ReadAsync("log")).GetProperty("message").GetString());
            controller.Report("connecting", "Connecting to game");
            await output.ReadAsync("soul.status");

            input.Add("""{"cmd":"soul.start","id":"duplicate","resume":false}""");
            var duplicate = await output.ReadAsync("error");
            Assert.Equal("duplicate", duplicate.GetProperty("id").GetString());
            Assert.Equal("already_running", duplicate.GetProperty("code").GetString());
            Assert.Equal("魂之盘已在运行中", duplicate.GetProperty("message").GetString());
            Assert.True(controller.Resume);

            input.Add("""{"cmd":"soul.pause","id":"pause"}""");
            Assert.Equal("pausing", (await output.ReadAsync("soul.status")).GetProperty("status").GetProperty("state").GetString());
            await output.ReadAsync("log");
            AssertAck(await output.ReadAsync("ack"), "pause", "soul.pause");
            Assert.Equal(1, controller.PauseCalls);

            controller.FailRun("Test run failed");
            var fault = await output.ReadAsync("error");
            Assert.Equal("soul_run_failed", fault.GetProperty("code").GetString());
            Assert.Equal("Test run failed", fault.GetProperty("message").GetString());
            Assert.Equal("error", (await output.ReadAsync("log")).GetProperty("level").GetString());
            Assert.False((await output.ReadAsync("soul.status")).GetProperty("running").GetBoolean());

            input.Add("""{"cmd":"ping","id":"after-fault"}""");
            Assert.Equal("after-fault", (await output.ReadAsync("pong")).GetProperty("id").GetString());
            input.Add("""{"cmd":"shutdown","id":"exit"}""");
            AssertAck(await output.ReadAsync("ack"), "exit", "shutdown");
        }
        finally
        {
            input.Complete();
            await server.WaitAsync(TimeSpan.FromSeconds(12));
        }
        Assert.Equal(1, controller.StopCalls);
    }

    [Fact]
    public async Task InvalidCommandsDoNotInterruptServing()
    {
        var events = await RunAsync(new FakeSoulController(),
            "{bad json",
            "[]",
            """{"cmd":"unknown","id":"unknown"}""",
            """{"cmd":false,"id":"bad-cmd"}""",
            """{"cmd":"soul.configure","id":"bad-settings","workerLimit":3,"chapterCandidates":["invalid"]}""",
            """{"cmd":"soul.start","id":"bad-resume","resume":null}""",
            """{"cmd":"ping","id":"last"}""");

        Assert.All(events[1..^1], error =>
        {
            Assert.Equal("error", TypeOf(error));
            Assert.Equal("invalid_command", error.GetProperty("code").GetString());
        });
        Assert.Equal(JsonValueKind.Null, events[1].GetProperty("id").ValueKind);
        Assert.Equal("unknown", events[3].GetProperty("id").GetString());
        Assert.Equal("bad-cmd", events[4].GetProperty("id").GetString());
        Assert.Equal("bad-settings", events[5].GetProperty("id").GetString());
        Assert.Equal("bad-resume", events[6].GetProperty("id").GetString());
        Assert.Equal("pong", TypeOf(events[^1]));
        Assert.Equal("last", events[^1].GetProperty("id").GetString());
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task StopTimeoutBoundsEofAndShutdown(bool explicitShutdown)
    {
        var stop = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var controller = new FakeSoulController { StopCompletion = stop.Task };
        using var input = new StringReader(explicitShutdown ? """{"cmd":"shutdown","id":"exit"}""" : "");
        using var output = new StringWriter();
        try
        {
            var server = new SidecarServer(input, output, controller, TimeSpan.FromMilliseconds(100));
            await server.RunAsync().WaitAsync(TimeSpan.FromSeconds(5));
            var events = ReadEvents(output);

            Assert.Equal("log", TypeOf(events[1]));
            Assert.Equal("warn", events[1].GetProperty("level").GetString());
            if (explicitShutdown)
                AssertAck(events[2], "exit", "shutdown");
            Assert.Equal(explicitShutdown ? 3 : 2, events.Length);
        }
        finally
        {
            stop.SetResult();
        }
    }

    private static async Task<JsonElement[]> RunAsync(ISoulController controller, params string[] commands)
    {
        using var input = new StringReader(string.Join('\n', commands));
        using var output = new StringWriter();
        await new SidecarServer(input, output, controller).RunAsync().WaitAsync(TimeSpan.FromSeconds(12));
        return ReadEvents(output);
    }

    private static JsonElement[] ReadEvents(StringWriter output) =>
        output.ToString().Split('\n', StringSplitOptions.RemoveEmptyEntries).Select(Parse).ToArray();

    private static JsonElement Parse(string json)
    {
        using var document = JsonDocument.Parse(json);
        return document.RootElement.Clone();
    }

    private static string? TypeOf(JsonElement evt) => evt.GetProperty("type").GetString();

    private static void AssertSettings(JsonElement settings, int workerLimit, int[] chapterCandidates)
    {
        Assert.Equal(workerLimit, settings.GetProperty("workerLimit").GetInt32());
        Assert.Equal(chapterCandidates, settings.GetProperty("chapterCandidates").Deserialize<int[]>());
    }

    private static void AssertAck(JsonElement evt, string id, string cmd)
    {
        Assert.Equal("ack", TypeOf(evt));
        Assert.Equal(id, evt.GetProperty("id").GetString());
        Assert.Equal(cmd, evt.GetProperty("cmd").GetString());
        Assert.True(evt.GetProperty("ok").GetBoolean());
    }

    private sealed class TestRoot : IDisposable
    {
        public string Path { get; } = Directory.CreateDirectory(
            System.IO.Path.Combine(AppContext.BaseDirectory, $"test-root-{Guid.NewGuid():N}")).FullName;

        public void Dispose()
        {
            Directory.Delete(Path, recursive: true);
        }
    }

    private sealed class CommandReader : TextReader
    {
        private readonly Channel<string> lines = Channel.CreateUnbounded<string>();

        public void Add(string line) => Assert.True(lines.Writer.TryWrite(line));
        public void Complete() => lines.Writer.Complete();

        public override async Task<string?> ReadLineAsync()
        {
            if (await lines.Reader.WaitToReadAsync() && lines.Reader.TryRead(out string? line))
                return line;
            return null;
        }
    }

    private sealed class EventWriter : TextWriter
    {
        private readonly Channel<JsonElement> events = Channel.CreateUnbounded<JsonElement>();
        private string? pending;
        public override Encoding Encoding => Encoding.UTF8;

        public override void WriteLine(string? value)
        {
            Assert.Null(pending);
            pending = value;
        }

        public override void Flush()
        {
            Assert.NotNull(pending);
            var evt = Parse(pending!);
            pending = null;
            Assert.True(events.Writer.TryWrite(evt));
        }

        public async Task<JsonElement> ReadAsync(string type)
        {
            var evt = await events.Reader.ReadAsync().AsTask().WaitAsync(TimeSpan.FromSeconds(5));
            Assert.Equal(type, TypeOf(evt));
            return evt;
        }
    }

    private sealed class FakeSoulController : ISoulController
    {
        private TaskCompletionSource? run;
        public SoulSolverSettings Settings { get; private set; } = new();
        public SoulStatus Status { get; private set; } = new("ready", "", "", 0, 0, 0, 0, 0, 0, 0, 0, 0, "");
        public bool Running => run is { Task.IsCompleted: false };
        public bool Resume { get; private set; }
        public int PauseCalls { get; private set; }
        public int StopCalls { get; private set; }
        public Task? StopCompletion { get; init; }
        public event Action<SoulStatus>? Changed;

        public void Configure(SoulSolverSettings settings) => Settings = settings;

        public Task StartAsync(bool resume)
        {
            Resume = resume;
            run = new(TaskCreationOptions.RunContinuationsAsynchronously);
            return run.Task;
        }

        public void Pause()
        {
            PauseCalls++;
            Report("pausing", "");
        }

        public Task StopAsync()
        {
            StopCalls++;
            run?.TrySetResult();
            return StopCompletion ?? run?.Task ?? Task.CompletedTask;
        }

        public void FailRun(string message) => run!.SetException(new InvalidOperationException(message));

        public void Report(string state, string message)
        {
            Status = Status with { State = state, Message = message };
            Changed?.Invoke(Status);
        }
    }
}
