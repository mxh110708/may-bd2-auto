extern alias dailyCore;

using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Nodes;
using Dustweave;
using PipeClient = dailyCore::BD2.LocalIpc.PipeClient;

namespace MayBD2Sidecar;

public interface ITerritoryDefenseController : ISidecarController<TerritoryDefenseSettingsDto, TerritoryDefenseStatusDto>
{
    Task ConnectAsync();
    Task StartAsync();
    void Stop();
}

public sealed record TerritoryDefenseSettingsDto
{
    public string Mode { get; init; } = "Progression";
    public int StageId { get; init; }
    public int CharacterId { get; init; }
    public int MaxRounds { get; init; }
    public int LootingType { get; init; } = -1;
    public bool FieldTreasureHunt { get; init; }
    public int ProgressionFieldClear { get; init; }
    public bool AutoDismantle { get; init; }
    public int ExcessAction { get; init; }
    public bool DismantleGrade1 { get; init; } = true;
    public bool DismantleGrade2 { get; init; }

    internal TerritoryDefenseSettingsDto Normalize() => this with
    {
        Mode = Mode is "Progression" or "BossRush" or "FullClear" or "FieldFarm" or "Boss5Farm" ? Mode : "Progression",
        StageId = Math.Clamp(StageId, 0, 15),
        CharacterId = CharacterId is 101 or 102 ? CharacterId : 0,
        MaxRounds = Math.Clamp(MaxRounds, 0, 1000),
        LootingType = Math.Clamp(LootingType, -1, 2),
        ProgressionFieldClear = Math.Clamp(ProgressionFieldClear, 0, 2),
        ExcessAction = Math.Clamp(ExcessAction, 0, 1)
    };

    internal void ValidateStart()
    {
        if (AutoDismantle && !DismantleGrade1 && !DismantleGrade2)
            throw new InvalidOperationException("启用自动分解时，至少选择一个分解品质。");
    }
}

public sealed record TerritoryDefenseStageDto(int Id, int Mode, int Stage, bool Unlocked, bool Cleared);
public sealed record TerritoryDefenseTreasureDto(string Status, int NextStageId, int CurrentSlotHave,
    int CurrentSlotTotal, int TotalOwnedUnlocked, int TotalExpectedUnlocked, int TotalOwnedAll, int TotalExpectedAll);

public sealed record TerritoryDefenseStatusDto
{
    public bool Connected { get; init; }
    public bool Running { get; init; }
    public bool Busy { get; init; }
    public bool InBattle { get; init; }
    public bool CanStart { get; init; }
    public bool AllStagesCleared { get; init; }
    public bool Finished { get; init; }
    public bool Faulted { get; init; }
    public string Reason { get; init; } = "ready";
    public string EntryState { get; init; } = "";
    public string Detail { get; init; } = "";
    public string Error { get; init; } = "";
    public int CompletedRounds { get; init; }
    public int DismantleCount { get; init; }
    public long SessionCrystals { get; init; }
    public int ArtifactCount { get; init; }
    public int SlotCap { get; init; } = 500;
    public int HighestUnlockedStage { get; init; } = 1;
    public int Hp { get; init; }
    public int MaxHp { get; init; }
    public int BossHp { get; init; }
    public int BossMaxHp { get; init; }
    public TerritoryDefenseStageDto[] Stages { get; init; } = [];
    public TerritoryDefenseTreasureDto? TreasureProgress { get; init; }
}

public sealed class TerritoryDefenseController : ITerritoryDefenseController
{
    private const string ToolId = "territory-defense";
    private static readonly object EnvironmentLock = new();
    private static readonly string[] HostedVariables =
    [
        "BD2_DAILY_HOSTED_TOOL", "BD2_DAILY_GAME_PID", "BD2_DAILY_GAME_START", "BD2_DAILY_TOOL_FINGERPRINT"
    ];
    private static readonly JsonSerializerOptions SettingsReadOptions = new() { PropertyNameCaseInsensitive = true };
    private static readonly TimeSpan ObservationTimeout = TimeSpan.FromSeconds(15);

    private readonly object gate = new();
    private readonly SemaphoreSlim transport = new(1, 1);
    private readonly string root;
    private readonly string settingsPath;
    private volatile TerritoryDefenseSettingsDto settings;
    private volatile TerritoryDefenseStatusDto status = new();
    private CancellationTokenSource? session;
    private Task operation = Task.CompletedTask;
    private Task poller = Task.CompletedTask;
    private Task stopping = Task.CompletedTask;
    private HostedSession? link;

    public TerritoryDefenseController(string ipcRoot, string? settingsRoot = null)
    {
        root = Path.GetFullPath(ipcRoot);
        settingsPath = Path.Combine(Path.GetFullPath(settingsRoot ?? ipcRoot), "tools", "territorydefense", "settings.json");
        settings = LoadSettings(settingsPath);
    }

    public TerritoryDefenseSettingsDto Settings => settings;
    public TerritoryDefenseStatusDto Status => status;
    public bool Running => Status.Busy;
    public event Action<TerritoryDefenseStatusDto>? Changed;

    public void Configure(TerritoryDefenseSettingsDto value)
    {
        var normalized = value.Normalize();
        lock (gate)
        {
            SaveSettings(settingsPath, normalized);
            settings = normalized;
        }
    }

    public Task ConnectAsync() => Begin(start: false);
    public Task StartAsync() => Begin(start: true);
    public void Stop() => _ = StopAsync();

    public Task StopAsync()
    {
        lock (gate)
            return StopSession("stopped", "");
    }

    private Task Begin(bool start)
    {
        lock (gate)
        {
            if (!operation.IsCompleted || !stopping.IsCompleted || Running)
                throw new InvalidOperationException("操作正在进行，请先停止当前功能。");
            if (!start && Status.Connected)
                return Task.CompletedTask;
            if (start)
                Settings.ValidateStart();

            session ??= new();
            var token = session.Token;
            operation = Task.Run(() => ConnectOrStartAsync(start, token));
            Publish(Status with { Busy = true, Reason = start ? "starting" : "connecting", Detail = "", Error = "" });
            return operation;
        }
    }

    private async Task ConnectOrStartAsync(bool start, CancellationToken token)
    {
        try
        {
            await transport.WaitAsync(token);
            try
            {
                link ??= await OpenAsync(token);
                token.ThrowIfCancellationRequested();
                if (start)
                {
                    if (!link.Host.IsRunning(link.Game))
                        throw new DailyGameExitedException();
                    var latest = Settings;
                    latest.ValidateStart();
                    SyncSettings(link.Client, latest);
                    link.Client.Start();
                }

                lock (gate)
                {
                    if (token.IsCancellationRequested)
                        return;
                    if (poller.IsCompleted)
                        poller = PollAsync(token);
                    var next = Status with
                    {
                        Connected = true, Running = start, Busy = start, Reason = start ? "starting" : "connected",
                        Detail = "", Error = ""
                    };
                    if (start)
                        next = next with
                        {
                            Finished = false, Faulted = false, CompletedRounds = 0, DismantleCount = 0, SessionCrystals = 0
                        };
                    Publish(next);
                }
            }
            finally
            {
                transport.Release();
            }
        }
        catch (Exception error)
        {
            lock (gate)
            {
                if (!token.IsCancellationRequested)
                    StopSession("error", error.Message);
            }
        }
    }

    private async Task<HostedSession> OpenAsync(CancellationToken token)
    {
        var lease = DailyToolControl.Acquire(root);
        try
        {
            var host = new DailyGameHost(root);
            void Report(string detail)
            {
                lock (gate)
                {
                    if (!token.IsCancellationRequested)
                        Publish(Status with { Detail = detail });
                }
            }

            await host.PrepareAccessAsync(Report, token);
            token.ThrowIfCancellationRequested();
            var game = host.Find() ?? throw new InvalidOperationException("请先启动 BrownDust II，再连接领地保卫战。");
            await host.ConnectAsync(game, Report, token);
            await DailySuite.ActivateAsync(host, root, ToolId, Report, token);
            token.ThrowIfCancellationRequested();
            var suiteState = DailySuite.Read(root, game) ?? throw new IOException("无法读取统一会话状态。");
            var client = OpenClient(root, game, suiteState);
            SyncSettings(client, Settings);
            return new(host, game, client, lease);
        }
        catch
        {
            lease.Dispose();
            throw;
        }
    }

    private static TerritoryDefenseClient OpenClient(string root, GameInstance game, BD2Daily.SuiteStatus suiteState)
    {
        lock (EnvironmentLock)
        {
            var psi = new ProcessStartInfo();
            DailySuite.SetToolEnvironment(psi, suiteState, game, ToolId);
            string fingerprint = psi.Environment["BD2_DAILY_TOOL_FINGERPRINT"]!;
            var previous = HostedVariables.Select(Environment.GetEnvironmentVariable).ToArray();
            try
            {
                foreach (string variable in HostedVariables)
                    Environment.SetEnvironmentVariable(variable, psi.Environment[variable]);
                return new TerritoryDefenseClient(root, game.ProcessId, game.StartTicks, fingerprint);
            }
            finally
            {
                for (int i = 0; i < HostedVariables.Length; i++)
                    Environment.SetEnvironmentVariable(HostedVariables[i], previous[i]);
            }
        }
    }

    private async Task PollAsync(CancellationToken token)
    {
        long? pendingSince = null;
        using var timer = new PeriodicTimer(TimeSpan.FromMilliseconds(500));
        try
        {
            while (await timer.WaitForNextTickAsync(token))
            {
                await transport.WaitAsync(token);
                try
                {
                    var current = link!;
                    if (!current.Host.IsRunning(current.Game))
                        throw new DailyGameExitedException();

                    TerritoryDefenseStatusDto snapshot;
                    try
                    {
                        var state = current.Client.Poll()
                            ?? throw new DailyObservationPendingException("territory-defense-snapshot-missing");
                        pendingSince = null;
                        snapshot = ParseSnapshot(state);
                        // Until the new run is acknowledged, the mailbox can still contain the previous final frame.
                        if (current.Client.Enabled && (snapshot.Finished || snapshot.Faulted))
                            continue;
                        snapshot = snapshot with { Busy = current.Client.Enabled || snapshot.Busy };
                    }
                    catch (DailyObservationPendingException pending) when (!PipeClient.SessionEnded(pending))
                    {
                        if (!current.Host.IsRunning(current.Game))
                            throw new DailyGameExitedException();
                        pendingSince ??= Stopwatch.GetTimestamp();
                        if (Stopwatch.GetElapsedTime(pendingSince.Value) > ObservationTimeout)
                            throw new TimeoutException(pending.Message, pending);
                        snapshot = Status with
                        {
                            CanStart = false, Reason = "observation-wait",
                            Detail = pending.Detail.Length == 0 ? pending.Reason : pending.Detail
                        };
                    }

                    lock (gate)
                    {
                        if (!token.IsCancellationRequested && operation.IsCompleted)
                            Publish(snapshot);
                    }
                }
                finally
                {
                    transport.Release();
                }
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
        catch (Exception error)
        {
            lock (gate)
            {
                if (!token.IsCancellationRequested)
                    StopSession("disconnected", error.Message);
            }
        }
    }

    // Wait for both tasks before touching the client or releasing its lease.
    private Task StopSession(string reason, string error)
    {
        if (session is not { } current || !stopping.IsCompleted)
            return stopping;

        current.Cancel();
        status = Status with { Busy = true, CanStart = false };
        var pending = Task.WhenAll(operation, poller);
        stopping = Task.Run(async () =>
        {
            try
            {
                await pending;
            }
            finally
            {
                try
                {
                    CloseLink();
                }
                catch (Exception closeError)
                {
                    if (error.Length == 0)
                        error = closeError.Message;
                }
                finally
                {
                    lock (gate)
                    {
                        current.Dispose();
                        session = null;
                        Publish(Status with
                        {
                            Connected = false, Running = false, Busy = false, InBattle = false, CanStart = false,
                            Reason = reason, Detail = "", Error = error
                        });
                    }
                }
            }
        });
        return stopping;
    }

    private void CloseLink()
    {
        if (link is not { } current)
            return;
        link = null;
        try { current.Client.Stop(); }
        catch (Exception error) when (PipeClient.SessionEnded(error)) { }
        finally { current.Lease.Dispose(); }
    }

    internal static TerritoryDefenseStatusDto ParseSnapshot(JsonObject state)
    {
        var snapshot = state.Deserialize<TerritoryDefenseStatusDto>()!;
        return snapshot with
        {
            Connected = true,
            Busy = snapshot.Running && !snapshot.Finished && !snapshot.Faulted,
            Error = snapshot.Faulted && string.IsNullOrEmpty(snapshot.Error) ? snapshot.Detail : snapshot.Error
        };
    }

    private static void SyncSettings(TerritoryDefenseClient client, TerritoryDefenseSettingsDto value)
    {
        client.Mode = value.Mode;
        client.StageId = value.StageId;
        client.CharacterId = value.CharacterId;
        client.MaxRounds = value.MaxRounds;
        client.LootingType = value.LootingType;
        client.FieldTreasureHunt = value.FieldTreasureHunt;
        client.ProgressionFieldClear = value.ProgressionFieldClear;
        client.AutoDismantle = value.AutoDismantle;
        client.ExcessAction = value.ExcessAction;
        client.DismantleGrade1 = value.DismantleGrade1;
        client.DismantleGrade2 = value.DismantleGrade2;
    }

    private static TerritoryDefenseSettingsDto LoadSettings(string path)
    {
        try
        {
            using var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            return (JsonSerializer.Deserialize<TerritoryDefenseSettingsDto>(file, SettingsReadOptions) ?? new()).Normalize();
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            return new();
        }
    }

    private static void SaveSettings(string path, TerritoryDefenseSettingsDto value)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        string pending = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (var file = new FileStream(pending, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                JsonSerializer.Serialize(file, value, DailyJson.Options);
                file.Flush(flushToDisk: true);
            }
            File.Move(pending, path, overwrite: true);
        }
        finally
        {
            File.Delete(pending);
        }
    }

    private void Publish(TerritoryDefenseStatusDto snapshot)
    {
        status = snapshot;
        Changed?.Invoke(snapshot);
    }

    private sealed record HostedSession(DailyGameHost Host, GameInstance Game, TerritoryDefenseClient Client, IDisposable Lease);
}
