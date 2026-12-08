using System.Diagnostics;
using BD2Fishing;

namespace MayBD2Sidecar;

public interface IFishingController : ISidecarController<FishingSettingsDto, FishingStatusDto>
{
    Task ConnectAsync();
    Task StartAsync();
    void Stop();
}

public sealed record FishingSettingsDto
{
    public int NextCastMilliseconds { get; init; } = 1000;
    public double CastGauge { get; init; } = .9;
    public bool PreferWeak { get; init; } = true;
    public bool AutoApproach { get; init; } = true;
    public bool AutoSell { get; init; } = true;
    public bool KeepLegendary { get; init; } = true;
    public bool KeepLocked { get; init; } = true;
    public bool KeepUnknown { get; init; } = true;
    public bool AutoBait { get; init; } = true;
    public bool AutoMapRenewal { get; init; } = true;
    public int TargetMapGroupId { get; init; }

    internal FishingSettingsDto Normalize() => this with
    {
        NextCastMilliseconds = Math.Clamp(NextCastMilliseconds, 0, 60000),
        CastGauge = double.IsFinite(CastGauge) ? Math.Clamp(CastGauge, .05, .95) : .9,
        TargetMapGroupId = Math.Clamp(TargetMapGroupId, 0, 10000)
    };

    internal static FishingSettingsDto From(FishingSettings value) => new()
    {
        NextCastMilliseconds = value.NextCastMilliseconds,
        CastGauge = value.CastGauge,
        PreferWeak = value.PreferWeak,
        AutoApproach = value.AutoApproach,
        AutoSell = value.AutoSell,
        KeepLegendary = value.Retention.KeepLegendary != false,
        KeepLocked = value.Retention.KeepLocked != false,
        KeepUnknown = value.Retention.KeepUnknown != false,
        AutoBait = value.AutoBait,
        AutoMapRenewal = value.AutoMapRenewal,
        TargetMapGroupId = value.TargetMapGroupId
    };

    internal FishingSettings ToNative(FishingRetentionOptions retention)
    {
        var options = retention.Clone();
        options.KeepLegendary = KeepLegendary;
        options.KeepLocked = KeepLocked;
        options.KeepUnknown = KeepUnknown;
        return new()
        {
            NextCastMilliseconds = NextCastMilliseconds,
            CastGauge = CastGauge,
            PreferWeak = PreferWeak,
            AutoApproach = AutoApproach,
            AutoSell = AutoSell,
            Retention = options,
            AutoBait = AutoBait,
            AutoMapRenewal = AutoMapRenewal,
            TargetMapGroupId = TargetMapGroupId
        };
    }
}

public sealed record FishingStatusDto
{
    public bool Connected { get; init; }
    public bool Running { get; init; }
    public bool Busy { get; init; }
    public string State { get; init; } = "Unavailable";
    public string Scene { get; init; } = "";
    public string Reason { get; init; } = "等待连接";
    public string Error { get; init; } = "";
    public int Catches { get; init; }
    public int BagCount { get; init; }
    public int BagCapacity { get; init; }
    public int SellableCount { get; init; }
    public int SoldCount { get; init; }
    public int BaitCount { get; init; }
    public bool BaitActive { get; init; }
    public string BaitStatus { get; init; } = "";
    public int MapGroupId { get; init; } = -1;
    public string MapRenewalStatus { get; init; } = "";
    public string LastAction { get; init; } = "";
    public string Network { get; init; } = "";
    public ToolOptionDto[] Maps { get; init; } = [];
}

public sealed class FishingController : LiveToolController<FishingStatusDto>, IFishingController
{
    private readonly object settingsLock = new();
    private readonly string liveRoot = FishingIdentity.DataRoot;
    private readonly string settingsPath;
    private readonly FishingConnection connection;
    private FishingSettings nativeSettings;
    private volatile FishingControlLink? link;
    private volatile FishingSettingsDto settings;

    public FishingController(string? settingsRoot = null) : base(new())
    {
        settingsPath = Path.Combine(settingsRoot is null ? FishingStorage.Data :
            Path.Combine(settingsRoot, "tools", "fishing"), "settings.json");
        connection = new(liveRoot);
        var loaded = FishingJson.Read<FishingSettings>(settingsPath) ?? new();
        settings = FishingSettingsDto.From(loaded).Normalize();
        nativeSettings = settings.ToNative(loaded.Retention);
    }

    public FishingSettingsDto Settings => settings;

    public void Configure(FishingSettingsDto value)
    {
        var normalized = value.Normalize();
        lock (settingsLock)
        {
            var next = normalized.ToNative(nativeSettings.Retention);
            if (link is { Enabled: true } current)
                current.Configure(next, settingsPath);
            else
                FishingJson.Write(settingsPath, next);
            nativeSettings = next;
            settings = normalized;
        }
    }

    protected override Process FindGame() => FishingConnection.FindGame();
    protected override string Connect(CancellationToken token) => connection.Connect(cancellationToken: token);
    protected override bool LinkEnabled => link?.Enabled == true;
    protected override string LinkError => link?.Error ?? "";

    protected override void Start(int pid, long startTicks, CancellationToken token)
    {
        lock (settingsLock)
        {
            var current = link ??= new(liveRoot);
            long stopVersion = current.StopVersion;
            token.ThrowIfCancellationRequested();
            current.Configure(nativeSettings, settingsPath);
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

    protected override FishingStatusDto? ReadSnapshot(int pid, bool running)
    {
        var value = FishingJson.Read<FishingSnapshot>(Path.Combine(liveRoot, "latest.json"));
        if (value is null || value.ProcessId != pid || !FishingControlLink.Fresh(value, DateTime.UtcNow))
            return null;

        return new()
        {
            Connected = true,
            Running = running,
            Busy = running,
            State = value.State,
            Scene = value.Scene,
            Reason = value.Reason,
            Error = LinkError.Length == 0 ? value.Error : LinkError,
            Catches = value.Catches,
            BagCount = value.BagCount,
            BagCapacity = value.BagCapacity,
            SellableCount = value.SellableCount,
            SoldCount = value.SoldCount,
            BaitCount = value.BaitCount,
            BaitActive = value.BaitActive,
            BaitStatus = value.BaitStatus,
            MapGroupId = value.MapGroupId,
            MapRenewalStatus = value.MapRenewalStatus,
            LastAction = value.LastAction,
            Network = value.Network,
            Maps = (value.FishingMaps ?? []).Select(map => new ToolOptionDto(map.MapGroupId, map.Name, map.Unlocked)).ToArray()
        };
    }

    protected override FishingStatusDto WithConnection(FishingStatusDto current, bool connected, bool running, bool busy,
        string reason, string error) => current with
    {
        Connected = connected, Running = running, Busy = busy,
        State = connected ? current.State : "Unavailable", Reason = reason, Error = error
    };
}
