using System.Diagnostics;
using System.Text.Json;
using BD2Territory;

namespace MayBD2Sidecar;

public interface ITerritoryLayoutController
{
    TerritoryLayoutStateDto State { get; }
    TerritoryLayoutOperationDto Operation { get; }
    event Action<TerritoryLayoutOperationDto>? Changed;
    string GeneratePreset(int? mode);
    string ImportCode(string code, int? mode);
    string ExportCode(bool fromCurrentWorld);
    string LoadFile(string path, int? mode);
    int SaveFile(string path, bool fromCurrentWorld);
    void SetClearMode(int mode);
    Task PreviewAsync(int? mode);
    Task CraftAsync(int? mode);
    Task ApplyAsync(int? mode);
    Task StopAsync();
}

public sealed record TerritoryLayoutObjectDto(int ObjectId, int ChunkId, int X, int Y, int Rotate,
    string Name, string Category);
public sealed record TerritoryLayoutChunkDto(int Id, int X, int Y, bool Unlocked, string Terrain);
public sealed record TerritoryLayoutItemDto(int Id, string Name, int ObjectType, int Function, int Layer,
    bool Unlocked, long TotalOwned, bool HasFootprint, int RotationKind, LayoutCellOffset[] Cells);
public sealed record TerritoryLayoutWorldDto(bool Fresh, string Account, int WorldId, string WorldName, int MapYaw,
    int UnlockedChunks, int TotalChunks, TerritoryLayoutChunkDto[] Chunks, TerritoryLayoutObjectDto[] Objects,
    TerritoryLayoutItemDto[] Catalog, string[] ProtectedKeys);
public sealed record TerritoryLayoutDocumentDto(string Name, int WorldId, string WorldName, int ObjectCount,
    int ChunkCount, TerritoryLayoutObjectDto[] Objects, string ShareCode);
public sealed record TerritoryLayoutCostDto(int Type, int Id, string Name, long Count, long Owned, long Missing);
public sealed record TerritoryLayoutMaterialDto(string Name, long Count, long Owned, long Missing);
public sealed record TerritoryLayoutIssueDto(string Code, int ChunkId, int X, int Y, string Message);
public sealed record TerritoryLayoutQuoteDto(string Signature, int ClearMode, bool FootprintsComplete, bool Prepared,
    bool StalePreflight, int Existing, int Moved, int Purchased, int TemporaryMoves, int RemovalsCount,
    int BlockedByExisting, int ProtectedExisting, TerritoryLayoutCostDto[] Costs, TerritoryLayoutIssueDto[] Issues,
    int CraftMissingTotal, int CraftableTotal, LayoutCraftItem[] CraftPlan, TerritoryLayoutMaterialDto[] CraftMaterials,
    TerritoryLayoutMaterialDto[] TotalMaterialDemand);
public sealed record TerritoryLayoutOperationDto(string State = "idle", bool Busy = false, int Done = 0,
    int Total = 0, string Message = "", string Token = "");
public sealed record TerritoryLayoutStateDto(TerritoryLayoutWorldDto World, TerritoryLayoutDocumentDto? Document,
    TerritoryLayoutQuoteDto? Quote, TerritoryLayoutOperationDto Operation, int ClearMode, bool WorldMismatch,
    bool AutomationBusy);

public sealed class TerritoryLayoutService : ITerritoryLayoutController
{
    private readonly object gate;
    private readonly Func<bool> automationBusy;
    private readonly Func<LayoutWorld?> readWorld;
    private readonly Func<int, long> validateProcess;
    private readonly Func<LayoutRequest, int, CancellationToken, ILayoutRun> startRun;
    private readonly Func<DateTime> utcNow;
    private LayoutDocument? document;
    private string shareCode = "";
    private (string Signature, int Pid, long StartTicks)? prepared;
    private bool stalePreflight;
    private int clearMode;
    private Task active = Task.CompletedTask;
    private CancellationTokenSource? cancellation;
    private volatile TerritoryLayoutOperationDto operation = new();

    internal TerritoryLayoutService(object gate, Func<bool> automationBusy, string liveRoot, TerritoryConnection connection)
        : this(gate, automationBusy, () => TerritoryJson.Read<LayoutWorld>(Path.Combine(liveRoot, "layout-world.json")),
            pid =>
            {
                using var process = TerritoryConnection.FindGame();
                long start = process.StartTime.ToUniversalTime().Ticks;
                connection.ValidateStart(pid, process.Id, start);
                return start;
            }, (request, pid, token) => new LayoutRun(liveRoot, request, pid, token), () => DateTime.UtcNow)
    {
    }

    internal TerritoryLayoutService(object gate, Func<bool> automationBusy, Func<LayoutWorld?> readWorld,
        Func<int, long> validateProcess, Func<LayoutRequest, int, CancellationToken, ILayoutRun> startRun, Func<DateTime> utcNow)
    {
        this.gate = gate;
        this.automationBusy = automationBusy;
        this.readWorld = readWorld;
        this.validateProcess = validateProcess;
        this.startRun = startRun;
        this.utcNow = utcNow;
    }

    public TerritoryLayoutOperationDto Operation => operation;
    public event Action<TerritoryLayoutOperationDto>? Changed;

    public TerritoryLayoutStateDto State
    {
        get
        {
            lock (gate)
            {
                var world = readWorld();
                bool fresh = IsFresh(world);
                world ??= new();
                bool mismatch = document is not null && world.WorldId > 0 && world.WorldId != document.WorldId;
                var catalog = world.Catalog.ToDictionary(item => item.Id);
                var worldDto = new TerritoryLayoutWorldDto(fresh, world.Account, world.WorldId,
                    LayoutWorldTypes.ResolveName(world, world.WorldId), world.MapYaw,
                    world.Chunks.Count(chunk => chunk.Unlocked), world.Chunks.Length,
                    world.Chunks.Select(chunk => new TerritoryLayoutChunkDto(chunk.Id, chunk.X, chunk.Y,
                        chunk.Unlocked, chunk.Terrain)).ToArray(),
                    DescribeObjects(world.Objects, catalog),
                    world.Catalog.Select(item => new TerritoryLayoutItemDto(item.Id, item.Name, item.ObjectType,
                        item.Function, item.Layer, item.Unlocked, item.TotalOwned, item.HasFootprint,
                        item.RotationKind, item.Cells ?? [])).ToArray(),
                    world.Protected.Select(entry => entry.Key).ToArray());
                var documentDto = document is null ? null : new TerritoryLayoutDocumentDto(document.Name,
                    document.WorldId, LayoutWorldTypes.ResolveName(world, document.WorldId), document.Objects.Length,
                    document.Objects.Select(entry => entry.ChunkId).Distinct().Count(),
                    DescribeObjects(document.Objects, catalog), shareCode);

                LayoutQuote? quote = null;
                if (fresh && !mismatch && document is not null)
                {
                    try { quote = LayoutPlanner.Quote(world, document, clearMode); }
                    catch (InvalidOperationException) { } // An imported document may need a different/unlocked world.
                }
                bool ready = MatchesPreflight(world, quote);
                if (fresh && !ready)
                    InvalidatePreflight();
                return new(worldDto, documentDto, quote is null ? null : DescribeQuote(quote, ready),
                    Operation, clearMode, mismatch, automationBusy());
            }
        }
    }

    public string GeneratePreset(int? mode)
    {
        lock (gate)
        {
            EnsureIdle();
            int selectedMode = CheckMode(mode ?? clearMode);
            var preset = LayoutPlanner.MinimalResourcePreset(RequireWorld(), selectedMode);
            SetDocument(preset.Document, selectedMode);
            return $"已生成布局：林场 {preset.LoggingPlaced}/{preset.LoggingTarget}，矿场 {preset.MiningPlaced}/{preset.MiningTarget}，农田 {preset.FarmingPlaced}/{preset.FarmingTarget}。";
        }
    }

    public string ImportCode(string code, int? mode)
    {
        SetDocument(LayoutCodec.DecodeCode(code), mode);
        return "已导入布局分享码。";
    }

    public string ExportCode(bool fromCurrentWorld)
    {
        lock (gate)
            return fromCurrentWorld ? LayoutCodec.EncodeCode(ExportDocument(true)) :
                document is not null ? shareCode : throw NoDocument();
    }

    public string LoadFile(string path, int? mode)
    {
        using var stream = File.OpenRead(path);
        if (stream.Length > LayoutCodec.MaxJsonBytes)
            throw new InvalidDataException("布局文件不能超过 2 MB。");
        var bytes = new byte[(int)stream.Length];
        stream.ReadExactly(bytes);
        SetDocument(LayoutCodec.DecodeFile(bytes), mode);
        return "已载入布局文件。";
    }

    public int SaveFile(string path, bool fromCurrentWorld)
    {
        LayoutDocument value;
        lock (gate)
            value = ExportDocument(fromCurrentWorld);
        byte[] bytes = Path.GetExtension(path).ToLowerInvariant() switch
        {
            LayoutCodec.FileExtension => LayoutCodec.EncodeBinary(value),
            ".json" => JsonSerializer.SerializeToUtf8Bytes(value, new JsonSerializerOptions { WriteIndented = true }),
            _ => throw new ArgumentException("布局文件扩展名须为 .dwlayout 或 .json。", nameof(path))
        };
        AtomicSettingsFile.Write(Path.GetFullPath(path), bytes);
        return bytes.Length;
    }

    public void SetClearMode(int mode)
    {
        lock (gate)
        {
            EnsureIdle();
            ChangeMode(CheckMode(mode));
        }
    }

    public Task PreviewAsync(int? mode) => Begin("preview", mode);
    public Task CraftAsync(int? mode) => Begin("craft", mode);
    public Task ApplyAsync(int? mode) => Begin("apply", mode);

    public Task StopAsync()
    {
        lock (gate)
        {
            InvalidatePreflight();
            if (cancellation is { IsCancellationRequested: false } current)
            {
                Publish(Operation with { State = "stopping", Message = "正在停止布局操作…" });
                current.Cancel();
            }
            else if (cancellation is null && Operation.State is not ("idle" or "stopped"))
                Publish(Operation with { State = "stopped", Message = "已停止布局操作。" });
            return active;
        }
    }

    private Task Begin(string action, int? mode)
    {
        lock (gate)
        {
            if (automationBusy())
                throw new InvalidOperationException("请先暂停采集和种植，再使用布局工具。");
            EnsureIdle();
            var world = RequireWorld();
            var value = document ?? throw NoDocument();
            ChangeMode(CheckMode(mode ?? clearMode));
            var quote = LayoutPlanner.Quote(world, value, clearMode);
            bool ready = MatchesPreflight(world, quote);
            if (!ready)
                InvalidatePreflight();
            if (action == "craft" && quote.CraftableTotal <= 0)
                throw new InvalidOperationException("当前没有可自动补齐的库存家具。");
            if (action == "apply")
            {
                if (!ready)
                    throw new InvalidOperationException("布局或费用已变化，请重新预检。");
                if (quote.Costs.Any(cost => cost.Missing > 0))
                    throw new InvalidOperationException("建材或领地币不足，请先补齐。");
            }
            var request = new LayoutRequest
            {
                Account = world.Account, Document = value, ClearMode = clearMode, Operation = action,
                QuoteSignature = quote.Signature, Token = Guid.NewGuid().ToString("N")
            };
            long? preparedStart = prepared?.StartTicks;
            InvalidatePreflight();
            cancellation = new();
            var token = cancellation.Token;
            Publish(new("running", true, Message: "正在提交布局操作…", Token: request.Token));
            active = Task.Run(() => ExecuteAsync(world.ProcessId, request, preparedStart, token));
            return active;
        }
    }

    private async Task ExecuteAsync(int pid, LayoutRequest request, long? preparedStart, CancellationToken token)
    {
        LayoutStatus? terminal = null;
        string? failure = null;
        long start = 0;
        try
        {
            token.ThrowIfCancellationRequested();
            start = validateProcess(pid);
            if (request.Operation == "apply" && preparedStart != start)
                throw new InvalidOperationException("游戏进程已变化，请重新预检。");
            token.ThrowIfCancellationRequested();
            using var run = startRun(request, pid, token);
            using var timer = new PeriodicTimer(TimeSpan.FromMilliseconds(250));
            long lastUpdate = Stopwatch.GetTimestamp(), lastCapture = 0;
            while (await timer.WaitForNextTickAsync(token))
            {
                if (run.ReadStatus() is { } status && status.Token == request.Token &&
                    status.CapturedUtcTicks > lastCapture)
                {
                    lastCapture = status.CapturedUtcTicks;
                    lastUpdate = Stopwatch.GetTimestamp();
                    if (status.State is "ready" or "complete" or "error" or "paused")
                    {
                        terminal = status;
                        break;
                    }
                    lock (gate)
                        if (!token.IsCancellationRequested)
                            Publish(new(status.State, true, status.Done, status.Total, status.Message, request.Token));
                }
                if (!run.Enabled || Stopwatch.GetElapsedTime(lastUpdate) > TimeSpan.FromSeconds(60))
                    throw new IOException("等待领地布局状态超时或游戏连接已断开。");
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
        catch (Exception error)
        {
            failure = error.GetBaseException().Message;
        }
        finally
        {
            lock (gate)
            {
                if (!token.IsCancellationRequested && failure is null && terminal is
                    { State: "ready", Quote: { FootprintsComplete: true, Issues.Length: 0 } quote })
                {
                    prepared = (quote.Signature, pid, start);
                    stalePreflight = false;
                }
                cancellation!.Dispose();
                cancellation = null;
                string state = failure is not null ? "error" : token.IsCancellationRequested ? "stopped" : terminal?.State ?? "error";
                string message = failure ?? (state == "stopped" ? "已停止布局操作。" : terminal?.Message ?? "无法读取布局状态。");
                Publish(new(state, false, terminal?.Done ?? Operation.Done, terminal?.Total ?? Operation.Total,
                    message, request.Token));
            }
        }
    }

    private void SetDocument(LayoutDocument value, int? mode)
    {
        lock (gate)
        {
            EnsureIdle();
            int selectedMode = CheckMode(mode ?? clearMode);
            string code = LayoutCodec.EncodeCode(value);
            document = value;
            shareCode = code;
            clearMode = selectedMode;
            prepared = null;
            stalePreflight = false;
        }
    }

    private LayoutDocument ExportDocument(bool fromCurrentWorld)
    {
        if (!fromCurrentWorld)
            return document ?? throw NoDocument();
        var world = RequireWorld();
        var catalog = world.Catalog.Select(item => item.Id).ToHashSet();
        var current = new LayoutDocument
        {
            Name = "当前领地布局", WorldId = world.WorldId,
            Objects = world.Objects.Where(entry => catalog.Contains(entry.ObjectId)).ToArray()
        };
        LayoutPlanner.Validate(current);
        return current;
    }

    private LayoutWorld RequireWorld() => readWorld() is { } world && IsFresh(world) ? world :
        throw new InvalidOperationException("请先连接游戏并进入自己的领地，等待实时区域信息。");

    private bool IsFresh(LayoutWorld? world)
    {
        var now = utcNow();
        return world is { Runtime: TerritoryIdentity.RuntimeName, ProcessId: > 0, WorldId: > 0 } &&
            !string.IsNullOrEmpty(world.Account) && world.CapturedUtcTicks >= now.AddSeconds(-6).Ticks &&
            world.CapturedUtcTicks <= now.AddSeconds(2).Ticks;
    }

    private static InvalidOperationException NoDocument() => new("请先生成或导入布局。");

    private void EnsureIdle()
    {
        if (Operation.Busy)
            throw new InvalidOperationException("布局操作正在进行，请先等待完成或停止。");
    }

    private static int CheckMode(int mode) => mode is >= LayoutClearMode.KeepOthers and <= LayoutClearMode.ClearAllExtra
        ? mode : throw new ArgumentOutOfRangeException(nameof(mode), "clearMode 必须为 0、1 或 2。");

    private void ChangeMode(int mode)
    {
        if (mode != clearMode)
            InvalidatePreflight();
        clearMode = mode;
    }

    private bool MatchesPreflight(LayoutWorld world, LayoutQuote? quote) =>
        quote is { FootprintsComplete: true, Issues.Length: 0 } &&
        prepared is { } ready && ready.Pid == world.ProcessId && ready.Signature == quote.Signature;

    private void InvalidatePreflight()
    {
        stalePreflight |= prepared.HasValue;
        prepared = null;
    }

    private void Publish(TerritoryLayoutOperationDto status)
    {
        if (operation == status)
            return;
        operation = status;
        Changed?.Invoke(status);
    }

    private static TerritoryLayoutObjectDto[] DescribeObjects(IEnumerable<LayoutEntry> entries,
        Dictionary<int, LayoutItem> catalog) =>
        entries.Select(entry =>
        {
            catalog.TryGetValue(entry.ObjectId, out var item);
            string category = item?.Function switch
            {
                1 => "林场", 2 => "矿场", 3 => "农田",
                _ => item?.ObjectType == 1 ? "家具" : "设施"
            };
            return new TerritoryLayoutObjectDto(entry.ObjectId, entry.ChunkId, entry.X, entry.Y, entry.Rotate,
                item?.Name ?? $"#{entry.ObjectId}", category);
        }).ToArray();

    private TerritoryLayoutQuoteDto DescribeQuote(LayoutQuote quote, bool ready) => new(quote.Signature,
        quote.ClearMode, quote.FootprintsComplete, ready, stalePreflight, quote.Existing, quote.Moved, quote.Purchased,
        quote.TemporaryMoves, quote.Removals.Length, quote.BlockedByExisting, quote.ProtectedExisting,
        quote.Costs.Select(cost => new TerritoryLayoutCostDto(cost.Type, cost.Id, cost.Name, cost.Count, cost.Owned,
            cost.Missing)).ToArray(),
        quote.Issues.Select(issue => new TerritoryLayoutIssueDto(issue.Code, issue.ChunkId, issue.X, issue.Y,
            issue.Message)).ToArray(),
        quote.CraftMissingTotal, quote.CraftableTotal, quote.CraftPlan, Materials(quote.CraftMaterials),
        Materials(quote.TotalMaterialDemand));

    private static TerritoryLayoutMaterialDto[] Materials(IEnumerable<LayoutCost> costs) =>
        costs.Select(cost => new TerritoryLayoutMaterialDto(cost.Name, cost.Count, cost.Owned, cost.Missing)).ToArray();

    internal interface ILayoutRun : IDisposable
    {
        bool Enabled { get; }
        LayoutStatus? ReadStatus();
    }

    private sealed class LayoutRun : ILayoutRun
    {
        private readonly string root;
        private readonly TerritoryControlLink link;
        private readonly CancellationTokenRegistration stopRegistration;

        public LayoutRun(string root, LayoutRequest request, int pid, CancellationToken token)
        {
            this.root = root;
            link = new(root);
            long stopVersion = link.StopVersion;
            stopRegistration = token.Register(link.RequestStop);
            try
            {
                token.ThrowIfCancellationRequested();
                TerritoryJson.Write(Path.Combine(root, "layout-request.json"), request);
                link.Start(pid, request.Token, expectedStopVersion: stopVersion);
            }
            catch
            {
                stopRegistration.Dispose();
                link.Dispose();
                throw;
            }
        }

        public bool Enabled => link.Enabled;
        public LayoutStatus? ReadStatus() => TerritoryJson.Read<LayoutStatus>(Path.Combine(root, "layout-status.json"));

        public void Dispose()
        {
            stopRegistration.Dispose();
            link.RequestStop();
            try { link.Flush(); }
            finally { link.Dispose(); }
        }
    }
}
