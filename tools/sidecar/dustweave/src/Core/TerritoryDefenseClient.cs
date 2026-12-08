using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using BD2.LocalIpc;

namespace Dustweave;

/// <summary>Hosted transport only: never launches, injects, or reconnects to another game.</summary>
public sealed class TerritoryDefenseClient
{
    readonly Func<string, byte[]?> read;
    readonly Action<string, byte[]> write;
    readonly Func<DateTimeOffset> utcNow = () => DateTimeOffset.UtcNow;
    readonly string diagnostics;
    readonly JsonArray transitions = new();
    string lastDiagnostic = "";
    string runId = Guid.NewGuid().ToString("N");
    DateTimeOffset started;

    public bool Enabled { get; private set; }
    public string Mode { get; set; } = "BossRush";
    public int StageId { get; set; }
    public int CharacterId { get; set; }
    public int MaxRounds { get; set; }
    public int LootingType { get; set; } = -1;
    public bool FieldTreasureHunt { get; set; }
    public int ProgressionFieldClear { get; set; }
    public bool AutoDismantle { get; set; }
    public int ExcessAction { get; set; }
    public bool DismantleGrade1 { get; set; } = true;
    public bool DismantleGrade2 { get; set; }
    public int MaxConsecutiveDefeats { get; set; } = 3;
    [System.ComponentModel.EditorBrowsable(System.ComponentModel.EditorBrowsableState.Never)]
    public int BagThreshold { get; set; }

    public TerritoryDefenseClient(string root, int pid, long start, string fingerprint)
    {
        if (pid <= 0 || start <= 0 || string.IsNullOrWhiteSpace(fingerprint))
            throw new InvalidOperationException("Invalid hosted game identity");
        if (Environment.GetEnvironmentVariable("BD2_DAILY_HOSTED_TOOL") != "territory-defense"
            || Environment.GetEnvironmentVariable("BD2_DAILY_GAME_PID") != pid.ToString()
            || Environment.GetEnvironmentVariable("BD2_DAILY_GAME_START") != start.ToString())
            throw new InvalidOperationException("Changed hosted game identity");
        diagnostics = Path.Combine(root, "tools");
        var pipe = new PipeClient(Path.Combine(root, "territory-defense"), pid, start);
        pipe.Open(fingerprint);
        read = pipe.Read;
        write = (name, bytes) => pipe.Write(name, bytes);
    }

    internal TerritoryDefenseClient(string root, Func<string, byte[]?> read, Action<string, byte[]> write, Func<DateTimeOffset> clock)
    {
        diagnostics = Path.Combine(root, "tools");
        this.read = read;
        this.write = write;
        utcNow = clock;
    }

    public void Start()
    {
        if (Mode is not ("BossRush" or "FullClear" or "FieldFarm" or "Boss5Farm" or "Progression"))
            throw new InvalidOperationException("Choose a valid Territory Defense mode first");
        runId = Guid.NewGuid().ToString("N");
        started = utcNow();
        Enabled = true;
        try
        {
            Write();
        }
        catch
        {
            Enabled = false;
            throw;
        }
    }

    public void Stop()
    {
        Enabled = false;
        Write();
    }

    void Write() => write("control.json", JsonSerializer.SerializeToUtf8Bytes(new
    {
        Enabled,
        RunId = runId,
        Mode,
        StageId,
        CharacterId,
        MaxRounds,
        LootingType,
        FieldTreasureHunt,
        ProgressionFieldClear,
        AutoDismantle,
        ExcessAction,
        DismantleGrade1,
        DismantleGrade2,
        MaxConsecutiveDefeats,
        BagThreshold,
        Expires = utcNow().UtcDateTime.AddSeconds(6).Ticks
    }));

    public JsonObject? Poll()
    {
        byte[]? bytes;
        try { bytes = read("state.json"); }
        catch (Exception e) when (e is IOException or TimeoutException && e is not InvalidDataException && !PipeClient.SessionEnded(e))
        {
            throw new DailyObservationPendingException("territory-defense-read-unavailable", e.Message);
        }
        if (bytes == null) throw new DailyObservationPendingException("territory-defense-snapshot-missing");
        var state = JsonNode.Parse(bytes)?.AsObject() ?? throw new InvalidDataException("Invalid Territory Defense state");
        if (!DateTimeOffset.TryParse(state["At"]?.ToString(), out var at) || at < utcNow().AddSeconds(-6) || at > utcNow().AddSeconds(2))
            throw new DailyObservationPendingException("territory-defense-snapshot-stale");
        bool acknowledged = state["RunId"]?.ToString() == runId;
        if (Enabled && !acknowledged)
        {
            if (utcNow() - started > TimeSpan.FromSeconds(5))
                throw new IOException("领地保卫战未在规定时间内确认启动指令。");
            Write();
            throw new DailyObservationPendingException("territory-defense-start-pending");
        }
        Record(state);
        if (acknowledged && (state["Finished"]?.GetValue<bool>() == true || state["Faulted"]?.GetValue<bool>() == true))
            Enabled = false;
        Write();
        return state;
    }

    internal static JsonObject DiagnosticState(JsonObject state)
    {
        var result = new JsonObject();
        foreach (var key in new[]
        {
            "At", "Pid", "RunId", "Running", "Finished", "Faulted", "Reason", "Detail",
            "Mode", "Ui", "EntryState", "CanStart", "InBattle", "ActiveStageId", "HighestUnlockedStage",
            "SelectedCharacterId", "CompletedRounds", "ConsecutiveDefeats", "DismantleCount",
            "SessionCrystals", "SessionArtifacts", "SessionSkillUpgrades", "SessionEquipChanges", "SessionArtifactUpgrades",
            "ArtifactCount", "SlotCap", "LootingType", "CombatAction"
        })
            result[key] = state[key]?.DeepClone();
        return result;
    }

    internal static void AppendTransition(JsonArray history, JsonObject record)
    {
        history.Add(record.DeepClone());
        while (history.Count > 64) history.RemoveAt(0);
    }

    void Record(JsonObject state)
    {
        var record = DiagnosticState(state);
        var key = record.DeepClone().AsObject();
        key.Remove("At");
        key.Remove("CombatAction");
        string signature = key.ToJsonString();
        if (signature == lastDiagnostic) return;
        try
        {
            AppendTransition(transitions, record);
            DailyJson.Write(Path.Combine(diagnostics, "territory-defense-transitions.json"), transitions);
            DailyJson.Write(Path.Combine(diagnostics, "territory-defense-state.json"), record);
            if (state["Faulted"]?.GetValue<bool>() == true)
                DailyJson.Write(Path.Combine(diagnostics, "territory-defense-runtime-error.json"), record);
            lastDiagnostic = signature;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            // Logging errors must never interrupt an active run.
        }
    }
}
