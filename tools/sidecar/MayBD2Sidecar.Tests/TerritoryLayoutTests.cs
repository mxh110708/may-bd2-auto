using System.Text.Json;
using BD2Territory;

namespace MayBD2Sidecar.Tests;

public sealed partial class SidecarServerTests
{
    private static LayoutWorld LayoutFixture(DateTime now) => new()
    {
        Account = "account", WorldId = 1, ProcessId = 123, MapYaw = 90, CapturedUtcTicks = now.Ticks,
        Chunks = [new() { Id = 1, Terrain = new string('G', 100) }, new() { Id = 2, X = 1, Unlocked = false }],
        Catalog = [new() { Id = 42, Name = "林场", Function = 1, Unlocked = true, TotalOwned = 2,
            RotationKind = LayoutRotationKind.NoRotation, Cells = [new()] }],
        Objects = [new() { ObjectId = 42, ChunkId = 1, X = 3, Y = 4 }],
        Protected = [new() { Key = "1:42:3:4:1", Reason = "protected" }]
    };

    [Fact]
    public void LayoutPresetStateAndFilesRoundTripThroughVendoredCodec()
    {
        using var folder = new TestRoot();
        var now = DateTime.UtcNow;
        var world = LayoutFixture(now);
        var service = new TerritoryLayoutService(new(), () => false, () => world, _ => 1,
            (_, _, _) => throw new InvalidOperationException(), () => now);
        Assert.True(service.State.World.Fresh);
        Assert.Null(service.State.Document);
        Assert.StartsWith("已生成布局", service.GeneratePreset(LayoutClearMode.ClearBlocking));

        var state = service.State;
        Assert.Equal(LayoutClearMode.ClearBlocking, state.ClearMode);
        Assert.Equal(1, state.World.UnlockedChunks);
        Assert.Equal(2, state.World.TotalChunks);
        Assert.Equal(90, state.World.MapYaw);
        Assert.Equal("1:42:3:4:1", Assert.Single(state.World.ProtectedKeys));
        Assert.True(Assert.Single(state.World.Catalog).HasFootprint);
        Assert.Equal("林场", Assert.Single(state.World.Objects).Category);
        var document = Assert.IsType<TerritoryLayoutDocumentDto>(state.Document);
        Assert.Equal(document.ObjectCount, LayoutCodec.DecodeCode(document.ShareCode).Objects.Length);
        Assert.Equal("平原地形", document.WorldName);
        Assert.NotNull(state.Quote);
        Assert.False(state.Quote.Prepared);

        foreach (string extension in new[] { ".dwlayout", ".json" })
        {
            string path = Path.Combine(folder.Path, "layout" + extension);
            Assert.Equal(service.SaveFile(path, false), new FileInfo(path).Length);
            byte[] bytes = File.ReadAllBytes(path);
            Assert.Equal(extension == ".dwlayout", LayoutCodec.IsBinary(bytes));
            Assert.Equal(document.Name, LayoutCodec.DecodeFile(bytes).Name);
            service.LoadFile(path, null);
            Assert.Equal(document.ShareCode, service.ExportCode(false));
        }
        Assert.Equal(world.Objects[0].Key, Assert.Single(LayoutCodec.DecodeCode(service.ExportCode(true)).Objects).Key);
        string large = Path.Combine(folder.Path, "large.json");
        using (var file = File.Create(large))
            file.SetLength(LayoutCodec.MaxJsonBytes + 1);
        Assert.Throws<InvalidDataException>(() => service.LoadFile(large, null));

        world.WorldId = 2;
        Assert.True(service.State.WorldMismatch);
        Assert.Null(service.State.Quote);
        now = now.AddSeconds(10);
        Assert.False(service.State.World.Fresh);
        Assert.Throws<InvalidOperationException>(() => service.GeneratePreset(null));
        Assert.Equal(document.ShareCode, service.ExportCode(false));
    }

    [Fact]
    public async Task PreviewAcceptsOnlyMatchingStatusAndClearModeInvalidatesPreparedLayout()
    {
        var now = DateTime.UtcNow;
        var world = LayoutFixture(now);
        using var ready = new SemaphoreSlim(0);
        var run = new FakeLayoutRun();
        LayoutRequest? request = null;
        bool automation = false;
        var service = new TerritoryLayoutService(new(), () => automation, () => world, _ => 1,
            (value, pid, _) =>
            {
                Assert.Equal(world.ProcessId, pid);
                request = value;
                ready.Release();
                return run;
            }, () => now);
        service.ImportCode(WorldShareCode(world), 0);
        await Assert.ThrowsAsync<InvalidOperationException>(() => service.ApplyAsync(null));
        await Assert.ThrowsAsync<InvalidOperationException>(() => service.CraftAsync(null));
        automation = true;
        Assert.Equal("请先暂停采集和种植，再使用布局工具。",
            (await Assert.ThrowsAsync<InvalidOperationException>(() => service.PreviewAsync(null))).Message);
        automation = false;

        var preview = service.PreviewAsync(null);
        Assert.True(await ready.WaitAsync(TimeSpan.FromSeconds(5)));
        Assert.Equal("preview", request!.Operation);
        Assert.True(service.Operation.Busy);
        Assert.Throws<InvalidOperationException>(() => service.SetClearMode(1));
        var quote = LayoutPlanner.Quote(world, request.Document, request.ClearMode);
        var oldStatus = new LayoutStatus { Token = "old", State = "ready", Quote = quote, CapturedUtcTicks = now.Ticks };
        var observed = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        run.OnRead = value =>
        {
            if (value == oldStatus)
                observed.TrySetResult();
        };
        run.Status = oldStatus;
        await observed.Task.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.False(preview.IsCompleted);
        run.Status = new() { Token = request.Token, State = "ready", Quote = quote, CapturedUtcTicks = now.Ticks };
        await preview.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.True(run.Stopped);
        Assert.True(service.State.Quote!.Prepared);
        service.SetClearMode(0);
        Assert.True(service.State.Quote!.Prepared);
        service.SetClearMode(1);
        Assert.False(service.State.Quote!.Prepared);
        Assert.True(service.State.Quote!.StalePreflight);
        await Assert.ThrowsAsync<InvalidOperationException>(() => service.ApplyAsync(null));
        Assert.Throws<ArgumentOutOfRangeException>(() => service.SetClearMode(3));
    }

    [Fact]
    public async Task CraftRefreshesPreflightAndApplyConsumesItAfterCostsAreCovered()
    {
        var now = DateTime.UtcNow;
        var world = LayoutFixture(now);
        world.Objects = [];
        world.Protected = [];
        var item = Assert.Single(world.Catalog);
        item.ObjectType = 1;
        item.TotalOwned = 0;
        var cost = new LayoutCost { Type = 65, Id = item.Id, Name = item.Name, Count = 1 };
        item.Costs = [cost];
        item.CraftCosts = [new() { Type = 64, Id = 12, Name = "木材", Count = 2, Owned = 2 }];
        var document = new LayoutDocument { WorldId = world.WorldId, Objects = [new() { ObjectId = item.Id, ChunkId = 1 }] };
        var requests = new List<LayoutRequest>();
        var service = new TerritoryLayoutService(new(), () => false, () => world, _ => 1,
            (request, _, _) =>
            {
                requests.Add(request);
                if (request.Operation == "craft")
                    cost.Owned = item.TotalOwned = 1;
                return new FakeLayoutRun
                {
                    Status = new LayoutStatus
                    {
                        Token = request.Token, State = request.Operation == "apply" ? "complete" : "ready",
                        CapturedUtcTicks = now.Ticks, Quote = LayoutPlanner.Quote(world, request.Document, request.ClearMode)
                    }
                };
            }, () => now);
        service.ImportCode(LayoutCodec.EncodeCode(document), null);
        await service.PreviewAsync(null);
        var before = service.State.Quote!;
        Assert.True(before.Prepared);
        Assert.Equal(1, before.CraftableTotal);
        Assert.Equal(1, Assert.Single(before.Costs).Missing);
        Assert.Equal("木材", Assert.Single(before.CraftMaterials).Name);
        await Assert.ThrowsAsync<InvalidOperationException>(() => service.ApplyAsync(null));

        await service.CraftAsync(null);
        var after = service.State.Quote!;
        Assert.True(after.Prepared);
        Assert.NotEqual(before.Signature, after.Signature);
        Assert.Equal(0, Assert.Single(after.Costs).Missing);
        await service.ApplyAsync(null);
        Assert.Equal("complete", service.State.Operation.State);
        Assert.False(service.State.Quote!.Prepared);
        Assert.Equal(new[] { "preview", "craft", "apply" }, requests.Select(request => request.Operation));
        Assert.Equal(before.Signature, requests[1].QuoteSignature);
        Assert.Equal(after.Signature, requests[2].QuoteSignature);
    }

    [Fact]
    public async Task ServerRoutesLayoutCommandsAndExcludesTerritoryAutomation()
    {
        using var folder = new TestRoot();
        var now = DateTime.UtcNow;
        var world = LayoutFixture(now);
        var run = new FakeLayoutRun();
        var layout = new TerritoryLayoutService(new(), () => false, () => world, _ => 1, (_, _, _) => run, () => now);
        var file = Path.Combine(folder.Path, "layout.dwlayout");
        using var input = new StringReader(string.Join('\n',
            """{"cmd":"territory.layout.generate_preset","id":"preset","clearMode":1}""",
            """{"cmd":"territory.layout.state","id":"state"}""",
            """{"cmd":"territory.layout.export_code","id":"export","fromCurrentWorld":true}""",
            JsonSerializer.Serialize(new { cmd = "territory.layout.import_code", id = "import", code = WorldShareCode(world) }),
            JsonSerializer.Serialize(new { cmd = "territory.layout.save_file", id = "save", path = file }),
            JsonSerializer.Serialize(new { cmd = "territory.layout.load_file", id = "load", path = file }),
            """{"cmd":"territory.layout.set_clear_mode","id":"mode","clearMode":2}""",
            """{"cmd":"territory.layout.craft","id":"craft"}""",
            """{"cmd":"territory.layout.apply","id":"apply"}""",
            """{"cmd":"territory.layout.preview","id":"preview"}""",
            """{"cmd":"territory.start","id":"blocked"}""",
            """{"cmd":"territory.layout.stop","id":"stop"}""",
            """{"cmd":"territory.start","id":"start"}""",
            """{"cmd":"territory.layout.preview","id":"busy"}"""));
        using var output = new StringWriter();
        await new SidecarServer(input, output, new FakeSoulController(), new FakeLastNight(),
            new FakeFishing(), new FakeTerritory(), new FakeTerritoryDefense(), layout: layout).RunAsync();

        var events = ReadEvents(output);
        Assert.Equal("ready", Reply(events, "preset", "territory.layout.generate_preset").GetProperty("state").GetString());
        var state = Reply(events, "state", "territory.layout.state");
        Assert.True(state.GetProperty("world").GetProperty("fresh").GetBoolean());
        Assert.Equal(1, state.GetProperty("clearMode").GetInt32());
        Assert.False(state.GetProperty("quote").GetProperty("prepared").GetBoolean());
        string export = Reply(events, "export", "territory.layout.export_code").GetProperty("code").GetString()!;
        var exported = LayoutCodec.DecodeCode(export);
        Assert.Equal("当前领地布局", exported.Name);
        Assert.Equal(world.Objects[0].Key, Assert.Single(exported.Objects).Key);
        Assert.Equal(new FileInfo(file).Length, Reply(events, "save", "territory.layout.save_file").GetProperty("bytes").GetInt64());
        foreach (string command in new[] { "import", "load", "mode" })
        {
            string action = command switch { "import" => "import_code", "load" => "load_file", _ => "set_clear_mode" };
            Assert.Equal("ready", Reply(events, command, $"territory.layout.{action}").GetProperty("state").GetString());
        }
        Assert.Equal("command_failed", Reply(events, "craft", "error").GetProperty("code").GetString());
        Assert.Equal("command_failed", Reply(events, "apply", "error").GetProperty("code").GetString());
        AssertAck(Reply(events, "preview", "ack"), "preview", "territory.layout.preview");
        Assert.Equal("another_feature_running", Reply(events, "blocked", "error").GetProperty("code").GetString());
        Assert.Equal("stopped", Reply(events, "stop", "territory.layout.stop").GetProperty("state").GetString());
        AssertAck(Reply(events, "start", "ack"), "start", "territory.start");
        Assert.Equal("请先暂停采集和种植，再使用布局工具。", Reply(events, "busy", "error").GetProperty("message").GetString());
        Assert.Contains(events, value => TypeOf(value) == "territory.layout.status");
    }

    private static string WorldShareCode(LayoutWorld world) =>
        LayoutCodec.EncodeCode(new() { WorldId = world.WorldId, Objects = world.Objects });

    private sealed class FakeLayoutRun : TerritoryLayoutService.ILayoutRun
    {
        public volatile LayoutStatus? Status;
        public Action<LayoutStatus?>? OnRead { get; set; }
        public bool Stopped { get; private set; }
        public bool Enabled => !Stopped;
        public LayoutStatus? ReadStatus()
        {
            var value = Status;
            OnRead?.Invoke(value);
            return value;
        }
        public void Dispose() => Stopped = true;
    }
}
