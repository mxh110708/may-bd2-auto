using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Dustweave.LastNight.Native;

namespace Dustweave.LastNight;

/// <summary>Bounded, best-effort evidence. Never a prerequisite for reading,
/// searching or saving; successful retries retain the previous failure.</summary>
public sealed class LastNightDiagnostics
{
    readonly string directory, channel, operation;
    readonly string id = Guid.NewGuid().ToString("N");
    readonly DateTimeOffset started = DateTimeOffset.UtcNow;
    string phase = "starting";
    LastNightNativeView? native;
    public LastNightDiagnostics(string root, string account, string server, string operation, bool window = false)
    {
        string key = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(server + "\n" + account))).ToLowerInvariant();
        directory = Path.Combine(root, "tools", "last-night", "diagnostics", key);
        channel = window ? "window" : "session"; this.operation = operation;
        Phase(phase);
    }
    public void Phase(string value) { phase = value; Record("running"); }
    public void Observe(LastNightNativeView value)
    {
        native = value;
        Snapshot("native");
        Record("running");
    }
    public void Complete() => Record("completed");
    public void Failed(Exception error)
    {
        if (error is OperationCanceledException) { Record("cancelled"); return; }
        if (native != null) Snapshot("failed-native");
        Record("failed", error);
    }
    void Record(string status, Exception? error = null)
    {
        // Explicit DTOs only: no session credentials, IPC envelope or account store.
        string? detail = error?.ToString();
        if (detail?.Length > 16384) detail = detail[..16384];
        var record = new { schema = 1, id, operation, phase, status, startedUtc = started, atUtc = DateTimeOffset.UtcNow,
            errorType = error?.GetType().FullName, error = detail,
            native = native == null ? null : new { native.Revision, native.Status, native.Error, native.Detail,
                native.ProcessId, native.ProcessStartTicks, native.SaveInFlight, native.Dispatched,
                modeCharacters = native.ModeJson.Length, inventoryCharacters = native.InventoryJson.Length,
                ruleCharacters = native.RulesGzip.Length, native.ModeKey, native.InventoryKey, native.RulesKey },
            captureId = native == null ? null : id };
        Write("latest", record);
        if (error != null) Write("error", record);
    }
    void Snapshot(string name)
    {
        try
        {
            // The native view contains only planning DTOs, rule tables and display
            // metadata. Keep this exact response so projection faults can be replayed.
            var record = new { schema = 1, id, operation, phase, atUtc = DateTimeOffset.UtcNow, view = native };
            int bytes = JsonSerializer.SerializeToUtf8Bytes(record, DailyJson.Options).Length;
            if (bytes > 24 * 1024 * 1024)
                Write(name, new { schema = 1, id, operation, phase, omitted = "capture-size-limit", bytes });
            else Write(name, record);
        }
        catch (Exception) { /* Optional diagnostics must never fail an operation. */ }
    }
    void Write<T>(string name, T record)
    {
        try { DailyJson.Write(Path.Combine(directory, channel + "-" + name + ".json"), record); }
        catch (Exception) { /* Retain the actual operation outcome if storage is unavailable. */ }
    }
}
