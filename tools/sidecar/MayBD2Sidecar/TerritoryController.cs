using System.Diagnostics;
using BD2Territory;

namespace MayBD2Sidecar;

public interface ITerritoryController : ISidecarController<TerritorySettingsDto, TerritoryStatusDto>
{
    Task ConnectAsync();
    Task StartAsync();
    void Stop();
}

public sealed record TerritorySettingsDto
{
    public bool Mining { get; init; } = true;
    public bool Logging { get; init; } = true;
    public int MinimumTreeStage { get; init; }
    public bool Farming { get; init; } = true;
    public bool FixedCrop { get; init; }
    public int FixedSeedId { get; init; }
    public int RecipeId { get; init; } = 3;
    public bool Cooking { get; init; }
    public int CookingBatch { get; init; } = 100;
    public bool SellCookingBatches { get; init; } = true;
    public bool SellCookingForPlanting { get; init; } = true;
    public int SellThreshold { get; init; } = 9900;
    public int IntervalMs { get; init; } = 500;
    public long PlantingBudget { get; init; }
    public bool UseVehicle { get; init; } = true;
    public bool DashRecovery { get; init; } = true;

    internal TerritorySettingsDto Normalize() => this with
    {
        MinimumTreeStage = Math.Max(0, MinimumTreeStage),
        FixedSeedId = Math.Max(0, FixedSeedId),
        RecipeId = RecipeId > 0 ? RecipeId : 3,
        CookingBatch = Math.Clamp(CookingBatch, 1, 1000),
        SellThreshold = Math.Clamp(SellThreshold, 100, 9900),
        IntervalMs = Math.Clamp(IntervalMs, 100, 60000),
        PlantingBudget = Math.Clamp(PlantingBudget, 0, 10000000)
    };

    internal static TerritorySettingsDto From(TerritorySettings value) => new()
    {
        Mining = value.Mining,
        Logging = value.Logging,
        MinimumTreeStage = value.MinimumTreeStage,
        Farming = value.Farming,
        FixedCrop = value.FixedCrop,
        FixedSeedId = value.FixedSeedId,
        RecipeId = value.RecipeId,
        Cooking = value.Cooking,
        CookingBatch = value.CookingBatch,
        SellCookingBatches = value.SellCookingBatches,
        SellCookingForPlanting = value.SellCookingForPlanting,
        SellThreshold = value.SellThreshold,
        IntervalMs = value.IntervalMs,
        PlantingBudget = value.PlantingBudget,
        UseVehicle = value.UseVehicle,
        DashRecovery = value.DashRecovery
    };

    internal TerritorySettings ToNative(int cookingSaleBatch) => new()
    {
        Mining = Mining,
        Logging = Logging,
        MinimumTreeStage = MinimumTreeStage,
        Farming = Farming,
        FixedCrop = FixedCrop,
        FixedSeedId = FixedSeedId,
        RecipeId = RecipeId,
        Cooking = Cooking,
        CookingBatch = CookingBatch,
        CookingSaleBatch = cookingSaleBatch,
        SellCookingBatches = SellCookingBatches,
        SellCookingForPlanting = SellCookingForPlanting,
        SellThreshold = SellThreshold,
        IntervalMs = IntervalMs,
        PlantingBudget = PlantingBudget,
        PlantingBudgetDefaultsApplied = true,
        UseVehicle = UseVehicle,
        DashRecovery = DashRecovery
    };
}

public sealed record TerritoryStatusDto
{
    public bool Connected { get; init; }
    public bool Running { get; init; }
    public bool Busy { get; init; }
    public bool Ready { get; init; }
    public string Scene { get; init; } = "";
    public string Reason { get; init; } = "等待连接";
    public string Error { get; init; } = "";
    public string WorkPhase { get; init; } = "";
    public int WorkRemaining { get; init; }
    public string Target { get; init; } = "";
    public int Trees { get; init; }
    public int Ores { get; init; }
    public int Mature { get; init; }
    public int Fields { get; init; }
    public int EmptyFields { get; init; }
    public int MaxTreeStage { get; init; }
    public int GatherReplies { get; init; }
    public int ReceivedItems { get; init; }
    public long Spent { get; init; }
    public int CompletedBatches { get; init; }
    public long SoldItems { get; init; }
    public long SaleCurrency { get; init; }
    public long Cooked { get; init; }
    public int Cookable { get; init; }
    public string FarmState { get; init; } = "";
    public string SalesState { get; init; } = "";
    public string CookingState { get; init; } = "";
    public int ActiveRecipeId { get; init; }
    public int ActiveFixedSeedId { get; init; }
    public ToolOptionDto[] Recipes { get; init; } = [];
    public ToolOptionDto[] Seeds { get; init; } = [];
}

public sealed class TerritoryController : LiveToolController<TerritoryStatusDto>, ITerritoryController
{
    private readonly object settingsLock = new();
    private readonly string liveRoot = TerritoryIdentity.DataRoot;
    private readonly string settingsPath;
    private readonly TerritoryConnection connection;
    private readonly int cookingSaleBatch;
    private volatile TerritoryControlLink? link;
    private volatile TerritorySettingsDto settings;

    public TerritoryController(string? settingsRoot = null) : base(new())
    {
        settingsPath = Path.Combine(settingsRoot is null ? TerritoryStorage.Data :
            Path.Combine(settingsRoot, "tools", "territory"), "settings.json");
        connection = new(liveRoot);
        var loaded = TerritoryPreferences.Load(liveRoot, settingsPath);
        cookingSaleBatch = loaded.CookingSaleBatch;
        settings = TerritorySettingsDto.From(loaded);
        Layout = new TerritoryLayoutService(OperationGate, () => Running, liveRoot, connection);
    }

    public TerritorySettingsDto Settings => settings;
    public ITerritoryLayoutController Layout { get; }

    protected override void CheckAdmission()
    {
        if (Layout.Operation.Busy)
            throw new InvalidOperationException("布局操作正在进行，请先停止布局工具。");
    }

    public void Configure(TerritorySettingsDto value)
    {
        var normalized = value.Normalize();
        lock (settingsLock)
        {
            var next = normalized.ToNative(cookingSaleBatch);
            if (link is { Enabled: true } current)
                current.Configure(next, settingsPath);
            else
                TerritoryJson.Write(settingsPath, next);
            settings = normalized;
        }
    }

    protected override Process FindGame() => TerritoryConnection.FindGame();
    protected override string Connect(CancellationToken token) => connection.Connect(cancellationToken: token);
    protected override bool LinkEnabled => link?.Enabled == true;
    protected override string LinkError => link?.Error ?? "";

    protected override void Start(int pid, long startTicks, CancellationToken token)
    {
        using var process = TerritoryConnection.FindGame();
        long observedStart = process.StartTime.ToUniversalTime().Ticks;
        if (observedStart != startTicks)
            throw new InvalidOperationException("游戏进程已变化，请重新连接。");
        connection.ValidateStart(pid, process.Id, observedStart);

        lock (settingsLock)
        {
            var current = link ??= new(liveRoot);
            long stopVersion = current.StopVersion;
            token.ThrowIfCancellationRequested();
            current.Configure(settings.ToNative(cookingSaleBatch), settingsPath);
            current.Start(pid, expectedStopVersion: stopVersion);
        }
    }

    protected override void RequestStop() => link?.RequestStop();

    protected override void CloseLink()
    {
        lock (settingsLock)
        {
            if (link is not { } current)
                return;
            link = null;
            try { current.Stop(); }
            finally { current.Dispose(); }
        }
    }

    protected override TerritoryStatusDto? ReadSnapshot(int pid, bool running)
    {
        var value = TerritoryJson.Read<TerritorySnapshot>(Path.Combine(liveRoot, "latest.json"));
        if (value is null || value.ProcessId != pid || !TerritoryControlLink.Fresh(value, DateTime.UtcNow))
            return null;

        return new()
        {
            Connected = true,
            Running = running,
            Busy = running,
            Ready = value.Ready,
            Scene = value.Scene,
            Reason = value.Reason,
            Error = LinkError.Length == 0 ? value.Error : LinkError,
            WorkPhase = value.WorkPhase,
            WorkRemaining = value.WorkRemaining,
            Target = value.Target,
            Trees = value.Trees,
            Ores = value.Ores,
            Mature = value.Mature,
            Fields = value.Fields,
            EmptyFields = value.EmptyFields,
            MaxTreeStage = value.MaxTreeStage,
            GatherReplies = value.GatherReplies,
            ReceivedItems = value.ReceivedItems,
            Spent = value.Spent,
            CompletedBatches = value.CompletedBatches,
            SoldItems = value.SoldItems,
            SaleCurrency = value.SaleCurrency,
            Cooked = value.Cooked,
            Cookable = value.Cookable,
            FarmState = value.FarmState,
            SalesState = value.SalesState,
            CookingState = value.CookingState,
            ActiveRecipeId = value.ActiveRecipeId,
            ActiveFixedSeedId = value.ActiveFixedSeedId,
            Recipes = Options(value.Recipes),
            Seeds = Options(value.Seeds)
        };
    }

    private static ToolOptionDto[] Options(RecipeOption[]? values) =>
        (values ?? []).Select(value => new ToolOptionDto(value.Id, value.Name, value.Available)).ToArray();

    protected override TerritoryStatusDto WithConnection(TerritoryStatusDto current, bool connected, bool running, bool busy,
        string reason, string error) => current with
    {
        Connected = connected, Running = running, Busy = busy, Ready = connected && current.Ready,
        Reason = reason, Error = error
    };
}
