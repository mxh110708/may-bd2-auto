using System.Buffers;
using System.Collections.Concurrent;
using System.IO.Compression;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
namespace Dustweave;

public sealed record DailyDiagnosticExportResult(string Path, int Files, int Skipped, long Bytes);
public sealed record DailyDiagnosticExportProgress(string Phase, int Processed, int Total);
public sealed record DailyDiagnosticSourceIssue(string Source, string Error);
public sealed record DailyDiagnosticSources(IReadOnlyDictionary<string,string> Roots, DailyDiagnosticSourceIssue[] Issues);
public sealed record DailyLocalizationDiagnostics(string Language, string[] Problems)
{
    public const int Limit = 128, MaxDetailLength = 512;
}
public static partial class DailyDiagnosticExport
{
    public const string WeChat = "SuJakads0133", QQ = "1104563414";
    // Budget applies to redacted log contents before ZIP compression, not archive size.
    public const long MaxLogBytes = 256L * 1024 * 1024;
    public const int MaxFiles = 2000;
    private static readonly string UserProfilePath = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);
    private static readonly UTF8Encoding Utf8NoBom = new(false);
    private static readonly JsonReaderOptions RedactReaderOptions = new() { MaxDepth = 96, CommentHandling = JsonCommentHandling.Disallow };
    private static readonly JsonWriterOptions CompactWriterOptions = new() { Indented = false, MaxDepth = 96, Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
    private static readonly byte[] RedactedUtf8 = "[redacted]"u8.ToArray();
    private static readonly byte[] IncompleteLineUtf8 = "[incomplete JSON line omitted]"u8.ToArray();

    // Bounded reports only. Never export the full relocation inventory, registry
    // hive, login store or recovery backup just to explain a migration failure.
    static readonly string[] StorageEvidence = ["storage-operation-error.json", "storage-migration-error.json", "storage-migration-last.json", "storage-rebind-last.json", "storage-repair-last.json", "live/diagnostics/storage-migration-check.json"];
    static readonly string[] UpdateAttemptFiles = ["update-result.json", "updater-state.json", "ready.json", "delta-fallback.json", "backup/transaction.json",
        "startup/startup-state.json", "startup/startup-error.json", "startup/launcher-error.txt", "startup/bootstrap-error.txt"];
    static readonly string[] UpdateTop = ["update-result.json", "launcher-error.txt", "bootstrap-error.txt", "startup/launcher-error.txt", "startup/bootstrap-error.txt"];
    static readonly string[] UpdateCacheTop = ["network-check.json", "network.json", "check-error.json", "install-error.json", "repair-error.json", "restart-state.json", "standalone-repair-error.json", "bridge-pending.json"];
    static readonly string[] UpdateVersionFiles = ["download-result.json", "download-choice.json", "delta-fallback.json"];
    static bool UpdateEvidence(string relative)
    {
        if (UpdateTop.Contains(relative, StringComparer.OrdinalIgnoreCase)) return true;
        var parts = relative.Split('/');
        return relative == "update-error.json"
            || parts.Length == 2 && parts[0] == "updates" && UpdateCacheTop.Contains(parts[1], StringComparer.OrdinalIgnoreCase)
            || parts.Length == 3 && parts[0] == "updates" && UpdateVersionFiles.Contains(parts[2], StringComparer.OrdinalIgnoreCase)
            || parts.Length >= 5 && parts[0] == "updates" && parts[2] == "attempts"
            && Guid.TryParseExact(parts[3], "N", out _) && UpdateAttemptFiles.Contains(string.Join('/', parts.Skip(4)), StringComparer.OrdinalIgnoreCase);
    }
    static readonly HashSet<string> Top = new(StringComparer.OrdinalIgnoreCase) { "ui-operation-error.json", "software-settings-error.json", "schedule-error.json", "startup-state.json", "startup-error.json", "queue-worker.log", "queue-ui.json", "connection-watchdog.json", "connection-access.json", "connection.json", "compatibility.json", "guild-compatibility.json", "startup-compatibility.json", "run.json", "run-error.json", "sandbox-error.json", "sandbox-preferences-error.json", "sandbox-runtime-recovery.json", "parallel-worker-error.json", "plugin-error.json", "runtime.log", "connection.log", "connection-cleanup.log" };
    static readonly string[] Trees = ["suite/diagnostics", "live/diagnostics", "live/observation-failures", "live/queue-bootstrap", "live/queues", "queue-history", "parallel-progress", "tools", "parallel-workers", "live/steps", "live/business", "live/managed-business", "live/step-recovery",
        "live/trade-boxes", "live/trade-quote-reads", "live/trade-closes", "trade/diagnostics", "trade/data-preflights", "trade/capture", "trade/executions", "trade/plans",
        "live/travel-diagnostics", "live/route-atlas", "live/pots-checkpoints", "live/server-collection", "live/weekly-npc-recovery", "live/weekly-npc-queries", "live/absorption-history"];
    static readonly string[] Singles = ["process-observation.json", "schedule-path-repair.json", "resource-optimization-last.json", "launch-mode.json", "sandbox-processes.json", "game-program-recovery/last-sync.json", "game-table-recovery/last-sync.json", "progress-sync-error.json", "registration-mismatch.json", "registration-recovery.json", "saffron-latest.json", "suite/last-transition.json", "updates/check-error.json", "updates/install-error.json", "updates/restart-state.json", "login-identity-error.json",
        "live/diagnostics/login-current.json", "live/diagnostics/login-request.json", "live/diagnostics/login-verified.json", "live/diagnostics/login-failed.json", "live/diagnostics/login-preparation-failed.json", "live/diagnostics/preparation-latest.json", "live/trade-failure.json", "live/trade-navigation-cleanup.json",
        "live/diagnostics/login-waiting-agreement.json", "live/diagnostics/login-waiting-credentials.json", "live/diagnostics/login-waiting-start.json",
        "live/pass-claims-latest.json", "live/mission-inspection-latest.json", "live/event-preview-recovery.json", "live/pots-progress.json",
        "live/minigame-connect.json", "live/minigame-connect-sichuan.json", "live/minigame-connect-territory.json"];
    static readonly string[] Rotations = [".1", ".2", ".3", ".previous"];
    static readonly HashSet<string> PrivateNames = new(StringComparer.OrdinalIgnoreCase) { "accounts.json", "preferences.json", "settings.json", "endpoint.json", "session.json", "sessions.json", "command.json" };
    static string Unrotate(string name) => Rotations.FirstOrDefault(s => name.EndsWith(s,StringComparison.OrdinalIgnoreCase)) is { } suffix ? name[..^suffix.Length] : name;
    static bool LogName(string name) => Unrotate(name).EndsWith(".log",StringComparison.OrdinalIgnoreCase) || Unrotate(name).EndsWith(".jsonl",StringComparison.OrdinalIgnoreCase);
    static bool SoulControlEvidence(string relative) => relative.StartsWith("tools/soul/runs/",StringComparison.OrdinalIgnoreCase)
        // Status alone cannot reproduce a slow decision. Preserve the current
        // solver input and native snapshot before historical daily transactions.
        && new[]{"error.txt","restore-error.txt","status.json","campaign.json","timeline.jsonl","live-state-latest.json","soul-latest.json"}.Contains(Path.GetFileName(relative),StringComparer.OrdinalIgnoreCase);
    static bool ToolControlEvidence(string relative) => relative.StartsWith("tools/",StringComparison.OrdinalIgnoreCase)
        && (SoulControlEvidence(relative)||relative.EndsWith("-activity-error.json",StringComparison.OrdinalIgnoreCase)
            // This directory contains small exception records, not successful
            // practice transactions. Keep earlier connection failures as well.
            || relative.StartsWith("tools/bargain-training/logs/",StringComparison.OrdinalIgnoreCase)&&relative.EndsWith(".json",StringComparison.OrdinalIgnoreCase)
            || relative.StartsWith("tools/golden-presets/logs/",StringComparison.OrdinalIgnoreCase)&&relative.EndsWith(".json",StringComparison.OrdinalIgnoreCase)
            || relative.StartsWith("tools/last-night/diagnostics/",StringComparison.OrdinalIgnoreCase)&&relative.EndsWith(".json",StringComparison.OrdinalIgnoreCase)
            || relative.StartsWith("tools/mirror-scheduler/runs/",StringComparison.OrdinalIgnoreCase)&&relative.EndsWith(".json",StringComparison.OrdinalIgnoreCase)
            || relative.EndsWith("-identity-error.json",StringComparison.OrdinalIgnoreCase)
            || new[]{"connection.log","connection-cleanup.log","last-interruption.json"}.Contains(Unrotate(Path.GetFileName(relative)),StringComparer.OrdinalIgnoreCase));
    static string? EvidenceFamily(string relative)
    {
        if(Unrotate(relative).Equals("live/diagnostics/timeline.jsonl",StringComparison.OrdinalIgnoreCase))return relative;
        if(relative.StartsWith("live/diagnostics/failures/",StringComparison.OrdinalIgnoreCase))return "live/diagnostics/failures";
        if(relative.StartsWith("live/diagnostics/equipment/",StringComparison.OrdinalIgnoreCase))return "live/diagnostics/equipment";
        if (UpdateEvidence(relative)) return "updates/" + Path.GetFileName(relative);
        if(relative.StartsWith("tools/",StringComparison.OrdinalIgnoreCase)) {
            var parts=relative.Split('/');
            // Preserve each tool independently, including its current and previous runtime log.
            if(parts.Length>=3)return "tools/"+parts[1]+(Unrotate(parts[^1]).Equals("runtime.log",StringComparison.OrdinalIgnoreCase)?"/"+parts[^1]:"");
        }
        return Trees.FirstOrDefault(t=>relative.StartsWith(t+"/",StringComparison.OrdinalIgnoreCase));
    }
    static int Priority(string relative) => StorageEvidence.Contains(relative,StringComparer.OrdinalIgnoreCase) || UpdateEvidence(relative) || PluginCheckEvidence(relative) || ToolPluginEvidence(relative) || ToolControlEvidence(relative) || Top.Contains(Unrotate(relative)) || Singles.Contains(relative,StringComparer.OrdinalIgnoreCase) || relative.StartsWith("suite/diagnostics/",StringComparison.OrdinalIgnoreCase)
        || Unrotate(relative).Equals("live/diagnostics/timeline.jsonl",StringComparison.OrdinalIgnoreCase)
        || relative.StartsWith("live/pots-checkpoints/",StringComparison.OrdinalIgnoreCase)
        || relative.StartsWith("live/diagnostics/equipment/",StringComparison.OrdinalIgnoreCase)&&(Path.GetFileName(relative)=="last-error.json"||LogName(relative)) ? 0
        : relative.StartsWith("live/steps/",StringComparison.OrdinalIgnoreCase) ? 4
        : relative.StartsWith("live/diagnostics/performance.jsonl",StringComparison.OrdinalIgnoreCase) || new[]{"live/diagnostics/equipment/","live/queues/","live/queue-bootstrap/","live/server-collection/","live/weekly-npc-queries/","live/travel-diagnostics/","live/diagnostics/failures/","live/weekly-npc-recovery/","live/observation-failures/","live/step-recovery/","trade/executions/"}.Any(p=>relative.StartsWith(p,StringComparison.OrdinalIgnoreCase)) ? 1
        : new[]{"live/business/","live/managed-business/","live/trade-quote-reads/","live/trade-closes/","trade/diagnostics/"}.Any(p=>relative.StartsWith(p,StringComparison.OrdinalIgnoreCase)) ? 2 : 3;

    [GeneratedRegex("password|passwd|credential|authorization|cookie|refresh.?token|access.?token|id.?token|session.?token|auth.?token|private.?key|api.?key|secret|dpapi|modulepayload|sessionblob|^token$|^auth$", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)]
    private static partial Regex SecretKeyRegex();
    [GeneratedRegex("(\\b(?:password|passwd|authorization|cookie|token|credential|api[_-]?key|access[_-]?token|refresh[_-]?token|id[_-]?token|session[_-]?token|auth[_-]?token|secret|private[_-]?key)[\"']?\\s*[=:]\\s*)(?:Bearer\\s+)?(?:\"[^\"]*\"|'[^']*'|[^\\s,;]+)", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)]
    private static partial Regex SecretTextRegex();
    [GeneratedRegex(@"\bBearer\s+[A-Za-z0-9_.+/=-]+|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant)]
    private static partial Regex BearerRegex();
    [GeneratedRegex(@"^[a-zA-Z0-9-]{1,64}$", RegexOptions.CultureInvariant)]
    private static partial Regex SourceLabelRegex();

    public static bool Allowed(string relative)
    {
        var p = relative.Replace('\\','/');
        if (p.Split('/').Any(x => x is ".." or "." || x != "secret-vision" && SecretKeyRegex().IsMatch(x) || x.Equals("plugins",StringComparison.OrdinalIgnoreCase) || x.Equals("accounts",StringComparison.OrdinalIgnoreCase))) return false;
        if (PrivateNames.Contains(Unrotate(Path.GetFileName(p)))) return false;
        if (StorageEvidence.Contains(p,StringComparer.OrdinalIgnoreCase)) return true;
        if (PluginCheckEvidence(p)) return true;
        if (ToolPluginEvidence(p)) return true;
        if(SoulControlEvidence(p))return true;
        if (Top.Contains(p) || LogName(p) && Top.Contains(Unrotate(p)) || Singles.Contains(p, StringComparer.OrdinalIgnoreCase) || UpdateEvidence(p)) return true;
        if (!Trees.Any(t => p.StartsWith(t + "/", StringComparison.OrdinalIgnoreCase))) return false;
        var name = Path.GetFileName(p);
        if(p.StartsWith("live/queue-bootstrap/",StringComparison.OrdinalIgnoreCase))return name.Equals("result.json",StringComparison.OrdinalIgnoreCase);
        if(p.StartsWith("trade/executions/",StringComparison.OrdinalIgnoreCase)||p.StartsWith("trade/plans/",StringComparison.OrdinalIgnoreCase))
            return new[]{"execution.json","latest.json","snapshot.json","planning-state.json","planning-state.evidence.json","planning-state.proof.json","planning-state.identity.json"}.Contains(name,StringComparer.OrdinalIgnoreCase);
        // Runtime payloads, endpoint credentials, preference/account vaults and binaries are never exported.
        return name.EndsWith(".json",StringComparison.OrdinalIgnoreCase) || LogName(name);
    }
    static readonly string[] ToolPluginFiles = ["tool-error.json", "tool-input.json", "tool-failed-input.json", "tool-result.json", "adaptation-result.json"];
    static bool ToolPluginEvidence(string relative)
    {
        var parts=relative.Split('/');
        return parts.Length==4&&parts[0]=="tool-plugins"&&parts[1]=="sessions"&&Guid.TryParseExact(parts[2],"N",out _)
            &&ToolPluginFiles.Contains(parts[3],StringComparer.OrdinalIgnoreCase);
    }
    static bool PluginCheckEvidence(string relative)
    {
        if (new[] { "extensions/last-error.json", "extensions/market-error.json", "extensions/market-state.json" }.Contains(relative, StringComparer.OrdinalIgnoreCase)) return true;
        var parts = relative.Split('/');
        return parts.Length >= 4 && parts[0] == "extensions" && parts[1] == "checks" && Guid.TryParseExact(parts[2], "N", out _)
            && (new[] { "result.json", "tool-hooks.json", "timeout.json", "process.json", "client.json", "connection/bindings.json", "connection/plugin-bindings.json" }.Contains(string.Join('/', parts.Skip(3)), StringComparer.OrdinalIgnoreCase)
                || parts.Length==5&&parts[3]=="connection"&&parts[4].StartsWith("plugin-bindings-",StringComparison.Ordinal)&&parts[4].EndsWith(".json",StringComparison.Ordinal)&&DailyPlugin.ValidId(parts[4][16..^5]));
    }

    private static string CleanText(string s)
    {
        if (s.Length == 0) return s;
        if (s.AsSpan().IndexOfAny('=', ':') >= 0)
            s = SecretTextRegex().Replace(s, "$1[redacted]");
        if (s.Contains("bearer", StringComparison.OrdinalIgnoreCase) || s.Contains("eyj", StringComparison.OrdinalIgnoreCase))
            s = BearerRegex().Replace(s, "[redacted]");
        if (!string.IsNullOrEmpty(UserProfilePath) && s.Contains(UserProfilePath, StringComparison.OrdinalIgnoreCase))
            s = s.Replace(UserProfilePath, "%USERPROFILE%", StringComparison.OrdinalIgnoreCase);
        return s;
    }

    private static ReadOnlySpan<byte> TrimUtf8Bom(ReadOnlySpan<byte> utf8)
        => utf8.Length >= 3 && utf8[0] == 0xEF && utf8[1] == 0xBB && utf8[2] == 0xBF ? utf8[3..] : utf8;

    private static void RedactJsonUtf8(ReadOnlySpan<byte> utf8, IBufferWriter<byte> output)
    {
        utf8 = TrimUtf8Bom(utf8);
        if (utf8.IsEmpty) throw new JsonException("Empty JSON");
        var reader = new Utf8JsonReader(utf8, RedactReaderOptions);
        using var writer = new Utf8JsonWriter(output, CompactWriterOptions);
        int rootValues = 0;
        while (reader.Read())
        {
            switch (reader.TokenType)
            {
                case JsonTokenType.StartObject:
                    writer.WriteStartObject();
                    break;
                case JsonTokenType.EndObject:
                    writer.WriteEndObject();
                    if (reader.CurrentDepth == 0 && ++rootValues > 1) throw new JsonException("Trailing JSON content");
                    break;
                case JsonTokenType.StartArray:
                    writer.WriteStartArray();
                    break;
                case JsonTokenType.EndArray:
                    writer.WriteEndArray();
                    if (reader.CurrentDepth == 0 && ++rootValues > 1) throw new JsonException("Trailing JSON content");
                    break;
                case JsonTokenType.PropertyName:
                    string name = reader.GetString()!;
                    writer.WritePropertyName(name);
                    if (SecretKeyRegex().IsMatch(name))
                    {
                        if (!reader.Read()) throw new JsonException("Unexpected end after redacted property");
                        if (reader.TokenType is JsonTokenType.StartObject or JsonTokenType.StartArray)
                            reader.Skip();
                        writer.WriteStringValue(RedactedUtf8);
                    }
                    break;
                case JsonTokenType.String:
                    writer.WriteStringValue(CleanText(reader.GetString()!));
                    if (reader.CurrentDepth == 0 && ++rootValues > 1) throw new JsonException("Trailing JSON content");
                    break;
                case JsonTokenType.Number:
                    writer.WriteRawValue(reader.ValueSpan, skipInputValidation: true);
                    if (reader.CurrentDepth == 0 && ++rootValues > 1) throw new JsonException("Trailing JSON content");
                    break;
                case JsonTokenType.True:
                    writer.WriteBooleanValue(true);
                    if (reader.CurrentDepth == 0 && ++rootValues > 1) throw new JsonException("Trailing JSON content");
                    break;
                case JsonTokenType.False:
                    writer.WriteBooleanValue(false);
                    if (reader.CurrentDepth == 0 && ++rootValues > 1) throw new JsonException("Trailing JSON content");
                    break;
                case JsonTokenType.Null:
                    writer.WriteNullValue();
                    if (reader.CurrentDepth == 0 && ++rootValues > 1) throw new JsonException("Trailing JSON content");
                    break;
                default:
                    throw new JsonException("Unsupported JSON token");
            }
        }
        if (rootValues == 0) throw new JsonException("Incomplete JSON");
        writer.Flush();
    }

    private static void RedactLinesUtf8(ReadOnlySpan<byte> utf8, ArrayBufferWriter<byte> output, CancellationToken token)
    {
        utf8 = TrimUtf8Bom(utf8);
        var lineBuffer = new ArrayBufferWriter<byte>(1024);
        int lineIndex = 0;
        while (true)
        {
            if ((lineIndex++ & 63) == 0) token.ThrowIfCancellationRequested();
            int nl = utf8.IndexOf((byte)'\n');
            var line = nl >= 0 ? utf8[..nl] : utf8;
            var trimmed = line;
            while (!trimmed.IsEmpty && trimmed[0] is (byte)' ' or (byte)'\t' or (byte)'\r')
                trimmed = trimmed[1..];
            if (!trimmed.IsEmpty && trimmed[0] == (byte)'{')
            {
                lineBuffer.Clear();
                try
                {
                    RedactJsonUtf8(line, lineBuffer);
                    var written = lineBuffer.WrittenSpan;
                    written.CopyTo(output.GetSpan(written.Length));
                    output.Advance(written.Length);
                }
                catch (JsonException)
                {
                    IncompleteLineUtf8.CopyTo(output.GetSpan(IncompleteLineUtf8.Length));
                    output.Advance(IncompleteLineUtf8.Length);
                }
            }
            else if (!line.IsEmpty)
            {
                string decoded = StrictUtf8.GetString(line);
                string cleaned = CleanText(decoded);
                if (ReferenceEquals(cleaned, decoded))
                {
                    line.CopyTo(output.GetSpan(line.Length));
                    output.Advance(line.Length);
                }
                else
                {
                    int maxBytes = Utf8NoBom.GetMaxByteCount(cleaned.Length);
                    var dest = output.GetSpan(maxBytes);
                    int written = Utf8NoBom.GetBytes(cleaned, dest);
                    output.Advance(written);
                }
            }
            if (nl < 0) break;
            output.GetSpan(1)[0] = (byte)'\n';
            output.Advance(1);
            utf8 = utf8[(nl + 1)..];
        }
    }

    public static string Redact(string text, bool json)
    {
        if (json)
        {
            int maxBytes = Utf8NoBom.GetMaxByteCount(text.Length);
            byte[] rented = ArrayPool<byte>.Shared.Rent(maxBytes);
            try
            {
                int byteCount = Utf8NoBom.GetBytes(text, rented);
                var output = new ArrayBufferWriter<byte>(Math.Min(byteCount + 64, 64 * 1024));
                RedactJsonUtf8(rented.AsSpan(0, byteCount), output);
                return Utf8NoBom.GetString(output.WrittenSpan);
            }
            finally { ArrayPool<byte>.Shared.Return(rented); }
        }
        int textMaxBytes = Utf8NoBom.GetMaxByteCount(text.Length);
        byte[] textRented = ArrayPool<byte>.Shared.Rent(textMaxBytes);
        try
        {
            int byteCount = Utf8NoBom.GetBytes(text, textRented);
            var output = new ArrayBufferWriter<byte>(Math.Min(byteCount + 64, 64 * 1024));
            RedactLinesUtf8(textRented.AsSpan(0, byteCount), output, CancellationToken.None);
            return Utf8NoBom.GetString(output.WrittenSpan);
        }
        finally { ArrayPool<byte>.Shared.Return(textRented); }
    }

    private static bool HasNonUtf8Bom(ReadOnlySpan<byte> bytes)
        => bytes.Length >= 2 && (bytes[0] == 0xFF && bytes[1] == 0xFE || bytes[0] == 0xFE && bytes[1] == 0xFF);

    private static byte[] ReadAndRedactUtf8(FileStream stream, bool json, bool log, bool controlLog, int limit, CancellationToken token, out bool truncated)
    {
        truncated = stream.Length > (controlLog ? 256 * 1024 : limit);
        if (truncated)
        {
            if (!log) throw new IOException("single-file-limit");
            stream.Seek(-(controlLog ? 256 * 1024 : 2 * 1024 * 1024), SeekOrigin.End);
            // Discard the partial first line before redaction.
            int next; do { next = stream.ReadByte(); } while (next != -1 && next != '\n');
        }
        long remainingLong = stream.Length - stream.Position;
        if (remainingLong > limit) throw new IOException("single-file-limit");
        int expected = (int)Math.Max(0, remainingLong);
        byte[] raw = ArrayPool<byte>.Shared.Rent(Math.Max(1, expected + 1));
        try
        {
            int length = 0;
            while (true)
            {
                token.ThrowIfCancellationRequested();
                if (length >= raw.Length)
                {
                    if (length >= limit) throw new IOException("single-file-limit");
                    int nextSize = Math.Min(limit + 1, raw.Length * 2);
                    byte[] grown = ArrayPool<byte>.Shared.Rent(nextSize);
                    Buffer.BlockCopy(raw, 0, grown, 0, length);
                    ArrayPool<byte>.Shared.Return(raw);
                    raw = grown;
                }
                int read = stream.Read(raw, length, raw.Length - length);
                if (read == 0) break;
                length += read;
                if (length > limit) throw new IOException("single-file-limit");
            }
            var rawSpan = raw.AsSpan(0, length);
            if (HasNonUtf8Bom(rawSpan))
            {
                // Preserve UTF-16 WER / crash logs identically to StreamReader BOM detection.
                using var ms = new MemoryStream(raw, 0, length, writable: false);
                using var reader = new StreamReader(ms, StrictUtf8, detectEncodingFromByteOrderMarks: true);
                string decoded = reader.ReadToEnd();
                if (decoded.Length > limit) throw new IOException("single-file-limit");
                return Utf8NoBom.GetBytes(Redact(decoded, json));
            }
            // Validate UTF-8 strictly before redacting (matches StreamReader's strict UTF-8 decoder).
            int chars = StrictUtf8.GetCharCount(rawSpan);
            if (chars > limit) throw new IOException("single-file-limit");
            var output = new ArrayBufferWriter<byte>(Math.Min(length + 64, 256 * 1024));
            if (json)
                RedactJsonUtf8(rawSpan, output);
            else
                RedactLinesUtf8(rawSpan, output, token);
            return output.WrittenSpan.ToArray();
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(raw);
        }
    }

    public static DailyDiagnosticSources DiscoverSources(string localData,Func<string> sandboxStore)
    {
        var issues=new List<DailyDiagnosticSourceIssue>();
        void Failed(Exception error)=>issues.Add(new("sandbox-store",error.GetType().Name+": "+error.Message));
        string store="";
        // Resolution can throw before enumeration begins. Diagnostics must remain
        // usable precisely when relocation/ownership checks reject normal startup.
        // Do not fall back to a different account store or create replacement data.
        try { store=sandboxStore(); }
        catch(Exception error) when(error is IOException or UnauthorizedAccessException or ArgumentException or System.Security.SecurityException){Failed(error);}
        return new(RelatedSources(localData,store,Failed),issues.ToArray());
    }
    public static IReadOnlyDictionary<string,string> RelatedSources(string localData,string sandboxStore,Action<Exception>? onError=null)
    {
        var sources=new Dictionary<string,string>();
        DailyGameDiagnostics.AddSources(sources,localData,"main");
        if(Path.GetFullPath(localData).Equals(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),StringComparison.OrdinalIgnoreCase))
            DailyGameDiagnostics.AddMachineSources(sources);
        foreach(var name in DailyToolDiagnostics.LegacyNames)
            if(Directory.Exists(Path.Combine(localData,name)))sources["tool-"+name]=Path.Combine(localData,name);
        string? equipmentRoot=Environment.GetEnvironmentVariable("BD2_EQUIPMENT_DATA_ROOT");
        if(Path.GetFullPath(localData).Equals(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),StringComparison.OrdinalIgnoreCase)&&
           !string.IsNullOrEmpty(equipmentRoot)&&Directory.Exists(equipmentRoot)&&!sources.Values.Contains(Path.GetFullPath(equipmentRoot),StringComparer.OrdinalIgnoreCase))
            sources["tool-BD2EquipmentAssistant-configured"]=Path.GetFullPath(equipmentRoot);
        try { if(Directory.Exists(sandboxStore)&&(File.GetAttributes(sandboxStore)&FileAttributes.ReparsePoint)==0) {
            int index=0;
            foreach(var box in Directory.EnumerateDirectories(sandboxStore,"Dustweave_*").Take(32)) {
                if((File.GetAttributes(box)&FileAttributes.ReparsePoint)!=0)continue;
                // Only the explicit diagnostic allowlist is exported from this
                // root; instance.json and the encrypted account vault stay out.
                sources["sandbox-host-"+(++index).ToString("D2")]=box;
                string data=Path.Combine(box,"root","user","current","AppData","Local","BD2DailyAssistant");
                bool linked=false;for(string? p=data;p!=null&&p.Length>=box.Length;p=Path.GetDirectoryName(p))if(Directory.Exists(p)&&(File.GetAttributes(p)&FileAttributes.ReparsePoint)!=0){linked=true;break;}
                if(linked)continue;
                // Read only this product's binding, never the isolated account vault.
                var binding=DailyJson.TryRead<DailySandboxBinding>(Path.Combine(data,"sandbox-binding.json"));
                if(binding!=null&&DailyProfiles.ValidKey(binding.Account)&&DailySandbox.CanonicalBoxName(binding.Account)==Path.GetFileName(box)){
                    string suffix=(++index).ToString("D2");sources["isolated-"+suffix]=data;
                    DailyGameDiagnostics.AddSources(sources,Path.GetDirectoryName(data)!,"isolated-"+suffix);
                    foreach(string name in DailyToolDiagnostics.LegacyNames){
                        string tool=Path.Combine(Path.GetDirectoryName(data)!,name);
                        if(Directory.Exists(tool)&&(File.GetAttributes(tool)&FileAttributes.ReparsePoint)==0)sources["tool-"+name+"-isolated-"+suffix]=tool;
                    }
                }
            }
        }} catch(Exception e) when(e is IOException or UnauthorizedAccessException) { onError?.Invoke(e); }
        return sources;
    }
    static object StorageRouting(string root)
    {
        // Small, read-only, allowlisted metadata. Never include the full migration
        // journal, previous-store inventories, registry hives or login credentials.
        DailyStorageLocation? ReadRecord(string path)
        {
            using var stream=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete);
            if(stream.Length>64*1024)throw new InvalidDataException("Storage routing record exceeds diagnostic limit.");
            return JsonSerializer.Deserialize<DailyStorageLocation>(stream,DailyJson.Options);
        }
        string path=DailyStorageLocations.FileName(root);
        var report=new JsonObject{["status"]="not_configured",["configuration"]=path};
        try
        {
            if(!File.Exists(path))return report;
            var value=ReadRecord(path);
            bool valid=value!=null&&Guid.TryParseExact(value.Id,"N",out _)&&Path.IsPathFullyQualified(value.Cache)
                &&Accounts.SandboxConfiguration.SameRoot(value.Sandboxes,Path.Combine(value.Cache,"instances"));
            report["status"]=valid?"checking":"invalid_configuration";
            if(!valid)return report;
            report["cache"]=value!.Cache;report["sandboxes"]=value.Sandboxes;
            report["cacheDirectoryExists"]=Directory.Exists(value.Cache);
            report["sandboxDirectoryExists"]=Directory.Exists(value.Sandboxes);
            string owner=Path.Combine(value.Cache,"storage-owner.json");
            report["ownerRecordExists"]=File.Exists(owner);
            if(!File.Exists(owner)){report["status"]="owner_unavailable";return report;}
            report["status"]=DailyStorageLocations.Matches(ReadRecord(owner),value)?"verified":"owner_mismatch";
        }
        catch(Exception error) when(error is IOException or UnauthorizedAccessException or ArgumentException or JsonException or System.Security.SecurityException)
        {report["status"]="unreadable";report["error"]=error.GetType().Name+": "+error.Message;}
        return report;
    }

    private sealed record Candidate(
        string FullPath,
        string DirectoryName,
        string FileName,
        string Extension,
        string Root,
        string Prefix,
        string Relative,
        long Length,
        DateTime LastWriteTimeUtc,
        int Priority,
        string? Family,
        string? Tool,
        string? ToolFamily,
        bool Project,
        bool IsLog,
        bool IsGame);

    private sealed record PreparedEntry(
        byte[]? Bytes,
        long OriginalBytes,
        bool Truncated,
        string? SkipReason);

    public static Task<DailyDiagnosticExportResult> CreateAsync(string root, string destination, string summary, string version, CancellationToken token=default,IReadOnlyDictionary<string,string>? additionalSources=null)
        => CreateAsync(root,destination,summary,version,token,additionalSources,null);
    public static Task<DailyDiagnosticExportResult> CreateAsync(string root,string destination,string summary,string version,CancellationToken token,IReadOnlyDictionary<string,string>? additionalSources,DailyLocalizationDiagnostics? localization,IReadOnlyList<DailyDiagnosticSourceIssue>? sourceIssues=null,DailyGameEventEvidence? gameEvents=null)
        => CreateAsync(root,destination,summary,version,token,additionalSources,localization,sourceIssues,gameEvents,progress:null,gameEventsTask:null);
    public static Task<DailyDiagnosticExportResult> CreateAsync(string root,string destination,string summary,string version,CancellationToken token,IReadOnlyDictionary<string,string>? additionalSources,DailyLocalizationDiagnostics? localization,IReadOnlyList<DailyDiagnosticSourceIssue>? sourceIssues,DailyGameEventEvidence? gameEvents,IProgress<DailyDiagnosticExportProgress>? progress,Task<DailyGameEventEvidence>? gameEventsTask=null)
        => Task.Run(()=>Create(root,destination,summary,version,token,additionalSources,localization,sourceIssues,gameEvents,progress,gameEventsTask),token);
    public static DailyDiagnosticExportResult Create(string root,string destination,string summary,string version,CancellationToken token=default,IReadOnlyDictionary<string,string>? additionalSources=null)
        => Create(root,destination,summary,version,token,additionalSources,null);
    public static DailyDiagnosticExportResult Create(string root,string destination,string summary,string version,CancellationToken token,IReadOnlyDictionary<string,string>? additionalSources,DailyLocalizationDiagnostics? localization,IReadOnlyList<DailyDiagnosticSourceIssue>? sourceIssues=null,DailyGameEventEvidence? gameEvents=null,IProgress<DailyDiagnosticExportProgress>? progress=null,Task<DailyGameEventEvidence>? gameEventsTask=null)
    {
        root=Path.GetFullPath(root);destination=Path.GetFullPath(destination);
        if(Path.GetExtension(destination)!=".zip")throw new InvalidDataException("diagnostics.export.extension");
        if(File.Exists(destination))throw new IOException("diagnostics.export.exists");
        progress?.Report(new("scanning", 0, 0));
        // Explicit root only: never traverse account stores, installed plugins or the machine.
        var storageRouting=StorageRouting(root);
        var skipped=new List<object>();
        var candidates=new List<Candidate>();
        var seenPaths=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var oldToolCounts=new Dictionary<(string Prefix,string Tool),int>();
        var recentCutoff = DateTime.UtcNow.AddDays(-7);
        int visited=0;string sourceName="main";
        var updateStorage = new List<object>();
        var safeDirCache = new ConcurrentDictionary<string, bool>(StringComparer.OrdinalIgnoreCase);
        var safeGameDirCache = new ConcurrentDictionary<string, bool>(StringComparer.OrdinalIgnoreCase);

        foreach(var issue in (sourceIssues??[]).Take(32))
            skipped.Add(new{path=issue.Source,reason="source-unavailable",error=Redact(issue.Error[..Math.Min(issue.Error.Length,4096)],false)});

        static bool Link(string p)=>(File.GetAttributes(p)&FileAttributes.ReparsePoint)!=0;
        static string DirKey(string boundary, string dir) => boundary + "\0" + dir;
        bool SafeDir(string dir, string boundary)
        {
            string fullDir = Path.GetFullPath(dir);
            if (safeDirCache.TryGetValue(DirKey(boundary, fullDir), out bool cached)) return cached;
            var current = fullDir;
            var visitedDirs = new List<string>();
            bool result = false;
            while (current.Length >= boundary.Length)
            {
                if (safeDirCache.TryGetValue(DirKey(boundary, current), out bool ancestor)) { result = ancestor; break; }
                if (!current.Equals(boundary, StringComparison.OrdinalIgnoreCase) && !current.StartsWith(boundary + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                { result = false; break; }
                if ((Directory.Exists(current) || File.Exists(current)) && Link(current))
                { result = false; break; }
                visitedDirs.Add(current);
                if (current.Equals(boundary, StringComparison.OrdinalIgnoreCase)) { result = true; break; }
                current = Path.GetDirectoryName(current)!;
            }
            foreach (var d in visitedDirs) safeDirCache[DirKey(boundary, d)] = result;
            return result;
        }
        bool SafePath(string path, string? boundary = null)
        {
            string basis = boundary ?? root;
            string full = Path.GetFullPath(path);
            if (full.Equals(basis, StringComparison.OrdinalIgnoreCase))
                return SafeDir(full, basis);
            string? parent = Path.GetDirectoryName(full);
            if (parent == null || !SafeDir(parent, basis)) return false;
            return !(File.Exists(full) || Directory.Exists(full)) || !Link(full);
        }
        bool SafeGameFile(string fullPath)
        {
            string? parent = Path.GetDirectoryName(fullPath);
            if (parent != null)
            {
                if (!safeGameDirCache.TryGetValue(parent, out bool ok))
                    safeGameDirCache[parent] = ok = DailyGameDiagnostics.SafePath(parent);
                if (!ok) return false;
            }
            return !File.Exists(fullPath) || !Link(fullPath);
        }

        void AddCandidate(FileInfo fi, string basis, string prefix, string? explicitRelative = null)
        {
            if (!seenPaths.Add(fi.FullName)) return;
            string rel = explicitRelative ?? Path.GetRelativePath(basis, fi.FullName).Replace('\\', '/');
            bool isGame = DailyGameDiagnostics.IsSource(prefix);
            string? tool = DailyToolDiagnostics.Tool(prefix, rel);
            if (fi.LastWriteTimeUtc < recentCutoff)
            {
                skipped.Add(new { path = prefix + "/" + rel, reason = "older-than-7-days" });
                if (tool != null)
                    oldToolCounts[(prefix, tool)] = oldToolCounts.GetValueOrDefault((prefix, tool)) + 1;
                return;
            }
            bool isLog = LogName(fi.Name) || isGame && fi.Extension.Equals(".txt", StringComparison.OrdinalIgnoreCase);
            candidates.Add(new Candidate(
                fi.FullName,
                fi.DirectoryName ?? "",
                fi.Name,
                fi.Extension,
                basis,
                prefix,
                rel,
                fi.Length,
                fi.LastWriteTimeUtc,
                Priority(rel),
                EvidenceFamily(rel),
                tool,
                tool != null ? DailyToolDiagnostics.Family(prefix, rel) : null,
                DailyToolDiagnostics.Project(prefix, rel),
                isLog,
                isGame));
        }

        void Walk(DirectoryInfo folder, int depth)
        {
            if (depth > 8) { skipped.Add(new { path = sourceName + "/" + Path.GetRelativePath(root, folder.FullName), reason = "depth-limit" }); return; }
            if (visited >= 6000) return;
            try
            {
                if (!folder.Exists || !SafeDir(folder.FullName, root)) return;
                bool isToolsRoot = depth == 0 && folder.Name.Equals("tools", StringComparison.OrdinalIgnoreCase);
                FileSystemInfo[] entries = folder.EnumerateFileSystemInfos().ToArray();
                if (entries.Length > 1)
                    Array.Sort(entries, static (a, b) => b.LastWriteTimeUtc.CompareTo(a.LastWriteTimeUtc));
                foreach (var entry in entries)
                {
                    token.ThrowIfCancellationRequested();
                    if (++visited > 6000) { skipped.Add(new { path = sourceName + "/" + Path.GetRelativePath(root, folder.FullName), reason = "scan-limit" }); break; }
                    string rel = Path.GetRelativePath(root, entry.FullName).Replace('\\', '/');
                    if ((entry.Attributes & FileAttributes.ReparsePoint) != 0)
                    {
                        skipped.Add(new { path = sourceName + "/" + rel, reason = "link" });
                        continue;
                    }
                    if (entry is DirectoryInfo subDir)
                    {
                        safeDirCache[DirKey(root, subDir.FullName)] = true;
                        // Each hosted tool gets its own scan allowance.
                        if (isToolsRoot) visited = 0;
                        Walk(subDir, depth + 1);
                        if (isToolsRoot) visited = 0;
                    }
                    else if (entry is FileInfo fi && (Allowed(rel) || DailyToolDiagnostics.IsTool(sourceName) && (rel.StartsWith("diagnostics/", StringComparison.OrdinalIgnoreCase) || rel.StartsWith("logs/", StringComparison.OrdinalIgnoreCase)) && Allowed("tools/legacy/" + rel)))
                    {
                        AddCandidate(fi, root, sourceName, rel);
                    }
                }
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            {
                skipped.Add(new { path = sourceName + "/" + Path.GetRelativePath(root, folder.FullName), reason = e.GetType().Name });
            }
        }

        var sources=new Dictionary<string,string>{{"main",root}};
        if(additionalSources!=null)foreach(var item in additionalSources){if(!SourceLabelRegex().IsMatch(item.Key)||item.Key=="main")throw new InvalidDataException("Invalid diagnostic source label");sources.Add(item.Key,Path.GetFullPath(item.Value));}
        foreach(var source in sources){
            token.ThrowIfCancellationRequested();
            root=source.Value;sourceName=source.Key;visited=0;
            if(DailyGameDiagnostics.IsSource(sourceName)){
                foreach(var file in DailyGameDiagnostics.Collect(root,sourceName,token,error=>skipped.Add(new{path=sourceName,reason=error})))
                    AddCandidate(file,root,sourceName);
                continue;
            }
            if(Directory.Exists(root)&&Link(root)){skipped.Add(new{path=sourceName,reason="link"});continue;}
            // Look only at known transaction files. Never walk staging, backups,
            // binaries or downloaded packages to collect a few kilobytes of status.
            void AddEvidence(string relative)
            {
                string path = Path.Combine(root, relative);
                if ((Allowed(relative)||DailyToolDiagnostics.Journal(sourceName,relative)||DailyToolDiagnostics.IsTool(sourceName)&&relative.StartsWith("diagnostics/",StringComparison.OrdinalIgnoreCase)&&Allowed("tools/legacy/"+relative)) && File.Exists(path) && SafePath(path))
                    AddCandidate(new FileInfo(path), root, sourceName, relative);
            }
            try
            {
                foreach (string name in UpdateTop) AddEvidence(name);
                AddEvidence("update-error.json");
                updateStorage.Add(JsonNode.Parse(Redact(JsonSerializer.Serialize(
                    new { source = sourceName, storage = DailyUpdateHost.DescribeUpdates(root) }, DailyJson.Options), true))!);
                string updates = DailyUpdateHost.UpdatesRoot(root);
                // Explicit cache root only. Never enumerate arbitrary files at
                // its destination, and still reject every linked descendant.
                bool UpdateSafe(string path)
                {
                    if (SafePath(path, updates)) return true;
                    skipped.Add(new { path = sourceName + "/updates/" + Path.GetRelativePath(updates,path).Replace('\\','/'), reason = "link" });
                    return false;
                }
                void AddUpdate(string path)
                {
                    if (!File.Exists(path) || !UpdateSafe(path)) return;
                    string relative = "updates/" + Path.GetRelativePath(updates,path).Replace('\\','/');
                    if (!UpdateEvidence(relative) || !Allowed(relative)) return;
                    AddCandidate(new FileInfo(path), updates, sourceName, relative);
                }
                foreach (string name in UpdateCacheTop) AddUpdate(Path.Combine(updates,name));
                if (Directory.Exists(updates))
                    foreach (var versionFolder in new DirectoryInfo(updates).EnumerateDirectories().OrderByDescending(d => d.LastWriteTimeUtc).Take(32))
                    {
                        if (!UpdateSafe(versionFolder.FullName)) continue;
                        foreach (string name in UpdateVersionFiles) AddUpdate(Path.Combine(versionFolder.FullName, name));
                        string attempts = Path.Combine(versionFolder.FullName, "attempts");
                        if (!Directory.Exists(attempts) || !UpdateSafe(attempts)) continue;
                        foreach (var attempt in new DirectoryInfo(attempts).EnumerateDirectories().OrderByDescending(d => d.LastWriteTimeUtc).Take(8))
                            if (UpdateSafe(attempt.FullName)) foreach (string name in UpdateAttemptFiles) AddUpdate(Path.Combine(attempt.FullName, name));
                    }
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException) { skipped.Add(new { path = sourceName + "/updates", reason = "update-source-unavailable", error = Redact(error.Message,false) }); }
            // Trial-load failures live outside the operational log trees. Read only
            // their small reports, never installed packages, hook source or compiled caches.
            try
            {
                foreach (string name in new[] { "last-error.json", "market-error.json", "market-state.json" }) AddEvidence("extensions/" + name);
                string checks = Path.Combine(root, "extensions", "checks");
                if (Directory.Exists(checks) && SafeDir(checks, root))
                    foreach (var check in new DirectoryInfo(checks).EnumerateDirectories().OrderByDescending(d => d.LastWriteTimeUtc).Take(32))
                        if (SafePath(check.FullName))
                        {
                            foreach (string name in new[] { "result.json", "tool-hooks.json", "timeout.json", "process.json", "client.json", "connection/bindings.json", "connection/plugin-bindings.json" })
                                AddEvidence(Path.GetRelativePath(root, Path.Combine(check.FullName, name)).Replace('\\', '/'));
                            string connection=Path.Combine(check.FullName,"connection");
                            if(Directory.Exists(connection)&&SafeDir(connection, root))foreach(var report in Directory.EnumerateFiles(connection,"plugin-bindings-*.json").Take(32))
                                AddEvidence(Path.GetRelativePath(root,report).Replace('\\','/'));
                        }
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException) { skipped.Add(new { path = sourceName + "/extensions/checks", reason = error.GetType().Name }); }
            // Tool workers may compute after their last host request. Export their explicit
            // evidence, not raw IPC requests/responses, installed code or account stores.
            try
            {
                string sessions=Path.Combine(root,"tool-plugins","sessions");
                if(Directory.Exists(sessions)&&SafeDir(sessions, root))
                    foreach(var session in new DirectoryInfo(sessions).EnumerateDirectories().Where(p=>Guid.TryParseExact(p.Name,"N",out _)).OrderByDescending(d=>d.LastWriteTimeUtc).Take(16))
                        if(SafePath(session.FullName))foreach(string name in ToolPluginFiles)
                            AddEvidence(Path.GetRelativePath(root,Path.Combine(session.FullName,name)).Replace('\\','/'));
            }
            catch(Exception error) when(error is IOException or UnauthorizedAccessException){skipped.Add(new{path=sourceName+"/tool-plugins/sessions",reason=error.GetType().Name});}
            foreach(var name in Top.Concat(Singles).Concat(StorageEvidence).Concat(Top.Where(LogName).SelectMany(n=>Rotations.Select(r=>n+r)))) {
                string p=Path.Combine(root,name);
                try{if(File.Exists(p)&&SafePath(p))AddCandidate(new FileInfo(p),root,sourceName,name);}
                catch(Exception e) when(e is IOException or UnauthorizedAccessException){skipped.Add(new{path=sourceName+"/"+name,reason=e.GetType().Name});}
            }
            // A large historical step tree must not consume another category's
            // entire enumeration budget. Export byte/file limits still apply below.
            foreach(var tree in Trees){visited=0;var dir=new DirectoryInfo(Path.Combine(root,tree));if(dir.Exists)Walk(dir,0);}
            if(DailyToolDiagnostics.IsTool(sourceName))
                foreach(string tree in new[]{"diagnostics","logs"}){visited=0;var dir=new DirectoryInfo(Path.Combine(root,tree));if(dir.Exists)Walk(dir,0);}
            try{
                if(DailyToolDiagnostics.IsEquipment(sourceName)&&Directory.Exists(root))
                    foreach(string journal in Directory.EnumerateFiles(root,"*.json"))if(DailyToolDiagnostics.Journal(sourceName,Path.GetFileName(journal)))AddEvidence(Path.GetFileName(journal));
                // A busy equipment folder can exhaust the normal scan before an older unsettled run.
                foreach(string folder in DailyToolDiagnostics.IsEquipment(sourceName)?new[]{"diagnostics","live/diagnostics/equipment"}:new[]{"live/diagnostics/equipment"}){
                    string dir=Path.Combine(root,folder);
                    if(!Directory.Exists(dir)||!SafeDir(dir, root))continue;
                    foreach(string path in Directory.EnumerateFiles(dir,"*pending-*.json"))AddEvidence(Path.GetRelativePath(root,path).Replace('\\','/'));
                    visited=0;var sweeps=new DirectoryInfo(Path.Combine(dir,"sweeps"));if(sweeps.Exists)Walk(sweeps,0);
                }
            }catch(Exception e)when(e is IOException or UnauthorizedAccessException){skipped.Add(new{path=sourceName,reason=e.GetType().Name});}
        }

        // Candidates are already deduplicated by FullPath during collection.
        var unique = candidates.ToArray();
        // At least the newest queue result per source precedes bulky historical
        // failure/business frames; otherwise even priority sorting can starve it.
        var newestQueues = unique.Where(c => c.Relative.StartsWith("live/queues/", StringComparison.OrdinalIgnoreCase) && c.FileName.Equals("result.json", StringComparison.OrdinalIgnoreCase))
            .GroupBy(c => c.Prefix).Select(g => g.OrderByDescending(c => c.LastWriteTimeUtc).First().FullPath).ToHashSet(StringComparer.OrdinalIgnoreCase);
        // Keep one recent record from every evidence family before taking its
        // history. Repeated NPC queries must not evict every consuming journal.
        var familyHeads = unique.Where(c => c.Length <= 8 * 1024 * 1024 && c.Family != null)
            .GroupBy(c => (c.Prefix, c.Family))
            .Select(g => g.OrderByDescending(c => c.LastWriteTimeUtc).First().FullPath).ToHashSet(StringComparer.OrdinalIgnoreCase);
        // Prioritize recent failures and unsettled records over routine completed history
        // so high-volume accounts never starve the exact failure context when exporting.
        var urgentFailures = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
        var failedStepDirs = new ConcurrentDictionary<string, byte>(StringComparer.OrdinalIgnoreCase);
        var bizToPeek = new List<Candidate>();
        var stepsToPeek = new List<Candidate>();
        foreach (var group in unique.Where(c => c.Length <= 8 * 1024 * 1024).GroupBy(c => c.Prefix))
        {
            Dictionary<string, JournalHeader>? diskIndex = null;
            bool indexLoaded = false;
            int bizChecked = 0, stepChecked = 0;
            foreach (var entry in group.OrderByDescending(c => c.LastWriteTimeUtc))
            {
                token.ThrowIfCancellationRequested();
                string rel = entry.Relative;
                if (rel.StartsWith("live/managed-business/", StringComparison.OrdinalIgnoreCase)
                    || rel.StartsWith("live/business/", StringComparison.OrdinalIgnoreCase)
                    || rel.StartsWith("live/trade-closes/", StringComparison.OrdinalIgnoreCase))
                {
                    if (bizChecked >= 3000) continue;
                    bizChecked++;
                    if (!rel.StartsWith("live/trade-closes/", StringComparison.OrdinalIgnoreCase))
                    {
                        if (!indexLoaded)
                        {
                            indexLoaded = true;
                            diskIndex = DailyBusinessHeader.LoadDiskIndex(entry.Root);
                        }
                        if (diskIndex != null && diskIndex.Count > 0)
                        {
                            string key = DailyBusinessHeader.RelativeKey(entry.Root, entry.FullPath);
                            if (diskIndex.TryGetValue(key, out var cached)
                                && cached.Stamp.Length == entry.Length
                                && cached.Stamp.Written == entry.LastWriteTimeUtc.Ticks
                                && !DailyManagedBusiness.Pending(cached.Summary))
                            {
                                string? indexedState = cached.Summary["state"]?.GetValue<string>();
                                if (indexedState is not ("completed" or "cancelled" or "superseded"))
                                    urgentFailures[entry.FullPath] = 1;
                                continue;
                            }
                        }
                    }
                    bizToPeek.Add(entry);
                }
                else if (rel.StartsWith("live/steps/", StringComparison.OrdinalIgnoreCase)
                    && entry.FileName.Equals("result.json", StringComparison.OrdinalIgnoreCase))
                {
                    if (stepChecked >= 2000) continue;
                    stepChecked++;
                    stepsToPeek.Add(entry);
                }
            }
        }
        int parallelism = Math.Clamp(Environment.ProcessorCount, 2, 6);
        var parallelOptions = new ParallelOptions { MaxDegreeOfParallelism = parallelism, CancellationToken = token };
        if (bizToPeek.Count > 0)
        {
            Parallel.ForEach(bizToPeek, parallelOptions, entry =>
            {
                var peek = DailyBusinessHeader.PeekExportState(entry.FullPath);
                if (!peek.Valid || peek.State is not ("completed" or "cancelled" or "superseded"))
                    urgentFailures[entry.FullPath] = 1;
            });
        }
        if (stepsToPeek.Count > 0)
        {
            Parallel.ForEach(stepsToPeek, parallelOptions, entry =>
            {
                var peek = DailyBusinessHeader.PeekExportState(entry.FullPath);
                if (!peek.Valid || peek.State is not ("observed_expected_ui" or "dispatched_only"))
                {
                    urgentFailures[entry.FullPath] = 1;
                    if (entry.DirectoryName.Length > 0) failedStepDirs[entry.DirectoryName] = 1;
                }
            });
        }
        if (!failedStepDirs.IsEmpty)
            foreach (var entry in unique)
                if (entry.DirectoryName.Length > 0 && failedStepDirs.ContainsKey(entry.DirectoryName))
                    urgentFailures[entry.FullPath] = 1;

        var gameHeads = unique.Where(c => c.IsGame).GroupBy(c => c.Prefix)
            .SelectMany(g => g.OrderByDescending(c => c.LastWriteTimeUtc).Take(4)).OrderByDescending(c => c.LastWriteTimeUtc).Take(32)
            .Select(c => c.FullPath).ToHashSet(StringComparer.OrdinalIgnoreCase);
        var toolFiles = unique.Where(c => c.Tool != null).ToArray();
        var reserved = toolFiles.GroupBy(c => (c.Prefix, c.Tool, c.ToolFamily))
            .SelectMany(g => g.OrderByDescending(c => c.LastWriteTimeUtc).Take(4).Select((c, i) => (c.FullPath, Rank: i)))
            .ToDictionary(x => x.FullPath, x => x.Rank, StringComparer.OrdinalIgnoreCase);

        int SortRank(Candidate c) =>
            reserved.TryGetValue(c.FullPath, out var rank) ? -10 + rank
            : gameHeads.Contains(c.FullPath) ? -4
            : newestQueues.Contains(c.FullPath) ? -3
            : c.Priority == 0 ? -2
            : familyHeads.Contains(c.FullPath) || urgentFailures.ContainsKey(c.FullPath) ? -1
            : c.Priority;

        var ordered = unique.Select(c => (Item: c, Rank: SortRank(c))).ToArray();
        Array.Sort(ordered, static (a, b) =>
        {
            int cmp = a.Rank.CompareTo(b.Rank);
            return cmp != 0 ? cmp : b.Item.LastWriteTimeUtc.CompareTo(a.Item.LastWriteTimeUtc);
        });

        int estimatedPackTarget = Math.Min(ordered.Length, MaxFiles + Math.Min(reserved.Count, DailyToolDiagnostics.ExtraFiles));
        progress?.Report(new("packing", 0, estimatedPackTarget));

        string parent=Path.GetDirectoryName(destination)!;Directory.CreateDirectory(parent);
        string temporary=destination+"."+Guid.NewGuid().ToString("N")+".tmp";
        int count=0;long total=0;var inventory=new List<object>();var included=new HashSet<string>(StringComparer.OrdinalIgnoreCase);string lastOperation="";
        int toolCount=0;long toolBytes=0;
        try {
            using(var output=new FileStream(temporary,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
                using(var zip=new ZipArchive(output,ZipArchiveMode.Create,true)) {
                    void AddText(string name,string data) {var entry=zip.CreateEntry(name,CompressionLevel.Fastest);using var writer=new StreamWriter(entry.Open(),Utf8NoBom);writer.Write(data);}
                    void AddBytes(string name,byte[] data) {var entry=zip.CreateEntry(name,CompressionLevel.Fastest);using var stream=entry.Open();stream.Write(data,0,data.Length);}

                    int cursor = 0;
                    while (cursor < ordered.Length)
                    {
                        token.ThrowIfCancellationRequested();
                        bool normalFull = count - toolCount >= MaxFiles;
                        bool toolFull = toolCount >= DailyToolDiagnostics.ExtraFiles;
                        if (normalFull && toolFull)
                        {
                            for (; cursor < ordered.Length; cursor++)
                            {
                                var item = ordered[cursor].Item;
                                skipped.Add(new { path = item.Prefix + "/" + item.Relative, reason = "file-count-limit" });
                            }
                            break;
                        }

                        // Build a memory-bounded batch so parallel workers never spike RAM on huge files.
                        var batch = new List<(Candidate Item, bool InitialExtra, int SingleLimit)>(24);
                        long batchEstimatedBytes = 0;
                        while (cursor < ordered.Length && batch.Count < 24 && (batch.Count == 0 || batchEstimatedBytes < 16L * 1024 * 1024))
                        {
                            var item = ordered[cursor++].Item;
                            bool extra = reserved.ContainsKey(item.FullPath) && toolCount < DailyToolDiagnostics.ExtraFiles;
                            if (!extra && count - toolCount >= MaxFiles)
                            {
                                skipped.Add(new { path = item.Prefix + "/" + item.Relative, reason = "file-count-limit" });
                                continue;
                            }
                            int singleLimit = (item.IsGame ? 2 : extra && !item.IsLog ? 32 : 8) * 1024 * 1024;
                            if (!item.Project && !item.IsLog && item.Length > singleLimit)
                            {
                                skipped.Add(new { path = item.Prefix + "/" + item.Relative, reason = "single-file-limit" });
                                continue;
                            }
                            batch.Add((item, extra, singleLimit));
                            batchEstimatedBytes += Math.Min(item.Length, singleLimit);
                        }
                        if (batch.Count == 0) continue;

                        var prepared = new PreparedEntry[batch.Count];
                        if (batch.Count == 1)
                        {
                            prepared[0] = PrepareCandidate(batch[0].Item, batch[0].SingleLimit, SafePath, SafeGameFile, token);
                        }
                        else
                        {
                            Parallel.For(0, batch.Count, parallelOptions, i =>
                            {
                                prepared[i] = PrepareCandidate(batch[i].Item, batch[i].SingleLimit, SafePath, SafeGameFile, token);
                            });
                        }

                        for (int i = 0; i < batch.Count; i++)
                        {
                            token.ThrowIfCancellationRequested();
                            var item = batch[i].Item;
                            var result = prepared[i];
                            string rel = item.Prefix + "/" + item.Relative;
                            if (result.SkipReason != null || result.Bytes == null)
                            {
                                skipped.Add(new { path = rel, reason = result.SkipReason ?? "IOException" });
                                continue;
                            }
                            int bytes = result.Bytes.Length;
                            bool extra = reserved.ContainsKey(item.FullPath) && toolCount < DailyToolDiagnostics.ExtraFiles && toolBytes + bytes <= DailyToolDiagnostics.ExtraBytes;
                            if (!extra && (count - toolCount >= MaxFiles || total - toolBytes + bytes > MaxLogBytes))
                            {
                                skipped.Add(new { path = rel, reason = count - toolCount >= MaxFiles ? "file-count-limit" : "byte-budget" });
                                continue;
                            }
                            string archived = item.Project ? rel + ".summary.json" : rel;
                            AddBytes("logs/" + archived, result.Bytes);
                            if (extra) { toolCount++; toolBytes += bytes; }
                            total += bytes; count++; included.Add(rel);
                            inventory.Add(new { path = archived, bytes, originalBytes = result.OriginalBytes, truncated = result.Truncated, summary = item.Project, atUtc = item.LastWriteTimeUtc });
                            if (rel.Equals("main/ui-operation-error.json", StringComparison.OrdinalIgnoreCase))
                            {
                                using var record = JsonDocument.Parse(result.Bytes);
                                var operation = record.RootElement;
                                if (operation.ValueKind == JsonValueKind.Object)
                                {
                                    string at = operation.TryGetProperty("atUtc", out var atValue) ? atValue.ToString() : "unknown";
                                    string reason = operation.TryGetProperty("error", out var errorValue) ? errorValue.ToString().Split('\n')[0].Trim() : "unknown";
                                    lastOperation = "\n\nLast recorded operation failure (historical, separate from current connection):\nUTC: " + at + "\n" + reason + "\nSee logs/main/ui-operation-error.json and logs/main/suite/.\n";
                                }
                            }
                        }
                        progress?.Report(new("packing", count, Math.Max(count, estimatedPackTarget)));
                    }

                    progress?.Report(new("finalizing", count, count));
                    if (gameEvents == null && gameEventsTask != null)
                        gameEvents = gameEventsTask.GetAwaiter().GetResult();
                    if (gameEvents != null)
                    {
                        string data = Redact(JsonSerializer.Serialize(gameEvents, DailyJson.Options), true);
                        byte[] eventBytes = Utf8NoBom.GetBytes(data);
                        if (eventBytes.Length <= 2 * 1024 * 1024)
                        {
                            AddBytes("logs/game/application-events.json", eventBytes);
                            total += eventBytes.Length; count++;
                            inventory.Add(new { path = "game/application-events.json", bytes = eventBytes.Length, originalBytes = eventBytes.Length, truncated = false, summary = true, atUtc = DateTime.UtcNow });
                        }
                        else skipped.Add(new { path = "game/application-events.json", reason = "single-file-limit" });
                    }

                    AddText("summary.txt",Redact(summary+lastOperation,false));
                    AddText("storage-routing.json",Redact(JsonSerializer.Serialize(storageRouting,DailyJson.Options),true));
                    // Snapshot only: no file writes on the rendering path, and no
                    // message arguments, account names or raw fallback text are collected.
                    var textProblems=(localization?.Problems ?? []).Take(DailyLocalizationDiagnostics.Limit)
                        .Select(p=>(p ?? "")[..Math.Min(p?.Length ?? 0,DailyLocalizationDiagnostics.MaxDetailLength)])
                        .Distinct(StringComparer.Ordinal).ToArray();
                    AddText("localization.json",Redact(JsonSerializer.Serialize(new{schema=1,scope="exporting_process",language=localization?.Language,
                        status=localization==null?"unavailable":textProblems.Length==0?"no_faults_observed":"faults_recorded",
                        limit=DailyLocalizationDiagnostics.Limit,limitReached=textProblems.Length>=DailyLocalizationDiagnostics.Limit,problems=textProblems},DailyJson.Options),true));
                    AddText("README.txt","Dustweave diagnostics\nWeChat: "+WeChat+"\nQQ: "+QQ+"\nCreated locally. Send privately; may include game character names, task history and paths. Game Player logs, available Unity crash text, matching Windows reports and application events are included when readable. Missing reports do not prove the game did not crash. Login/session stores, plugins, executables, memory dumps and keys are excluded. This is a best-effort snapshot; see manifest.json for omitted files.\n");
                    bool HasTree(string label,string tree)=>included.Any(p=>p.StartsWith(label+"/"+tree+"/",StringComparison.OrdinalIgnoreCase));
                    var coverage=sources.Keys.Select(label=>new{source=label,operationError=included.Contains(label+"/ui-operation-error.json"),startup=included.Contains(label+"/startup-state.json"),updateResult=included.Contains(label+"/update-result.json"),updateAttempts=HasTree(label,"updates"),connection=included.Contains(label+"/connection.json"),connectionPreparation=included.Contains(label+"/live/diagnostics/preparation-latest.json"),loadingPerformance=included.Any(p=>p.StartsWith(label+"/live/diagnostics/performance.jsonl",StringComparison.OrdinalIgnoreCase)),ownerTransition=included.Contains(label+"/suite/last-transition.json"),ownerHistory=HasTree(label,"suite/diagnostics"),queueBootstrap=HasTree(label,"live/queue-bootstrap"),
                        pluginChecks=HasTree(label,"extensions/checks"),pluginError=included.Contains(label+"/extensions/last-error.json"),pluginMarket=included.Contains(label+"/extensions/market-state.json"),pluginMarketError=included.Contains(label+"/extensions/market-error.json"),toolPlugins=HasTree(label,"tool-plugins/sessions"),
                        businessJournal=HasTree(label,"live/business")||HasTree(label,"live/managed-business"),tradeCapture=HasTree(label,"trade/capture"),tradeDiagnostics=HasTree(label,"trade/diagnostics"),tradeExecution=HasTree(label,"trade/executions"),tradeQuote=HasTree(label,"live/trade-quote-reads"),
                        queueResults=included.Any(p=>p.StartsWith(label+"/live/queues/",StringComparison.OrdinalIgnoreCase)&&p.EndsWith("/result.json",StringComparison.OrdinalIgnoreCase)),
                        npcQueries=HasTree(label,"live/weekly-npc-queries"),travelDiagnostics=HasTree(label,"live/travel-diagnostics"),routeAtlas=HasTree(label,"live/route-atlas"),serverCollection=HasTree(label,"live/server-collection")});
                    var toolGroups = toolFiles.GroupBy(f => (f.Prefix, Tool: f.Tool!)).ToDictionary(g => g.Key, g => g.ToArray());
                    var allToolKeys = toolGroups.Keys.Union(oldToolCounts.Keys);
                    var toolCoverage = allToolKeys.Select(key =>
                    {
                        var recentItems = toolGroups.TryGetValue(key, out var list) ? list : [];
                        int oldCount = oldToolCounts.GetValueOrDefault(key);
                        return new
                        {
                            source = key.Prefix,
                            tool = key.Tool,
                            found = recentItems.Length + oldCount,
                            recent = recentItems.Length,
                            included = recentItems.Count(f => included.Contains(f.Prefix + "/" + f.Relative))
                        };
                    });
                    var toolPrefixesWithFiles = allToolKeys.Select(k => k.Prefix).ToHashSet(StringComparer.OrdinalIgnoreCase);
                    var emptyToolSources=sources.Keys.Where(k=>DailyToolDiagnostics.IsTool(k)&&!toolPrefixesWithFiles.Contains(k));
                    var gameCoverage=sources.Where(s=>DailyGameDiagnostics.IsSource(s.Key)).Select(s=>new{source=s.Key,found=unique.Count(f=>f.Prefix==s.Key),included=included.Count(p=>p.StartsWith(s.Key+"/",StringComparison.OrdinalIgnoreCase)),directoryPresent=Directory.Exists(s.Value)});
                    AddText("manifest.json",JsonSerializer.Serialize(new{schema=4,version,atUtc=DateTimeOffset.UtcNow,files=count,bytes=total,days=7,limits=new{uncompressedLogBytes=MaxLogBytes,files=MaxFiles,additionalToolBytes=DailyToolDiagnostics.ExtraBytes,additionalToolFiles=DailyToolDiagnostics.ExtraFiles},sources=sources.Keys,coverage,updateStorage,toolCoverage,emptyToolSources,gameCoverage,gameEventStatus=gameEvents?.Status??"not-requested",inventory,skipped,automaticallyUploaded=false},DailyJson.Options));
                }
                output.Flush(true);
            }
            token.ThrowIfCancellationRequested();File.Move(temporary,destination);return new(destination,count,skipped.Count,total);
        }finally{if(File.Exists(temporary))File.Delete(temporary);}
    }

    private static PreparedEntry PrepareCandidate(Candidate item, int singleLimit, Func<string, string?, bool> safePath, Func<string, bool> safeGameFile, CancellationToken token)
    {
        try
        {
            if (!safePath(item.FullPath, item.Root) || item.IsGame && !safeGameFile(item.FullPath))
                return new(null, item.Length, false, "IOException");
            using var stream = new FileStream(item.FullPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            bool controlLog = item.IsLog && (ToolControlEvidence(item.Relative) || DailyToolDiagnostics.IsTool(item.Prefix) && Unrotate(item.FileName).StartsWith("connection", StringComparison.OrdinalIgnoreCase));
            long originalBytes = stream.Length;
            if (!item.Project && !item.IsLog && originalBytes > singleLimit)
                return new(null, originalBytes, false, "single-file-limit");
            bool truncated = false;
            byte[] bytes;
            if (item.Project)
            {
                string summaryJson = DailyToolDiagnostics.Summary(stream);
                bytes = Utf8NoBom.GetBytes(Redact(summaryJson, true));
            }
            else
            {
                bytes = ReadAndRedactUtf8(stream, item.Extension.Equals(".json", StringComparison.OrdinalIgnoreCase), item.IsLog, controlLog, singleLimit, token, out truncated);
            }
            return new(bytes, originalBytes, truncated, null);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or DecoderFallbackException)
        {
            return new(null, item.Length, false, e.GetType().Name);
        }
    }
}
