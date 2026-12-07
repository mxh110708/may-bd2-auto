using System.Collections.Concurrent;
using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Dustweave;

/// <summary>Append-only daily JSONL shard store for live/event-journal,
/// replacing one-file-per-event fragmentation while reading legacy *.json files.</summary>
internal static class DailyEventJournal
{
    private static readonly ConcurrentDictionary<string, object> Locks = new(StringComparer.OrdinalIgnoreCase);
    private static readonly ConcurrentDictionary<string, HashSet<string>> Recorded = new(StringComparer.OrdinalIgnoreCase);
    private static readonly JsonSerializerOptions Compact = new(DailyJson.Options) { WriteIndented = false };
    private static readonly UTF8Encoding Utf8NoBom = new(false);

    internal static bool TryParseEventName(string name, out string file, out long at)
    {
        file = name.StartsWith("events~", StringComparison.Ordinal) ? name[7..] : name;
        at = 0;
        return file.EndsWith(".json", StringComparison.Ordinal)
            && Path.GetFileName(file) == file
            && long.TryParse(file.Split('-', 2)[0], NumberStyles.None, CultureInfo.InvariantCulture, out at);
    }

    internal static DateTime DayOf(long atTicks) =>
        atTicks >= DateTime.MinValue.Ticks && atTicks <= DateTime.MaxValue.Ticks
            ? new DateTime(atTicks, DateTimeKind.Utc).Date
            : DateTime.UnixEpoch;

    internal static string ShardName(long atTicks) => $"events-{DayOf(atTicks):yyyyMMdd}.jsonl";

    internal static bool TryParseShardDay(string fileName, out DateTime day)
    {
        day = default;
        if (!fileName.StartsWith("events-", StringComparison.OrdinalIgnoreCase)
            || !fileName.EndsWith(".jsonl", StringComparison.OrdinalIgnoreCase)
            || fileName.Length != 21) return false;
        return DateTime.TryParseExact(fileName.AsSpan(7, 8), "yyyyMMdd", CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out day);
    }

    internal static void Append(string archive, string file, long at, JsonObject evt)
    {
        string shardPath = Path.GetFullPath(Path.Combine(archive, ShardName(at)));
        var gate = Locks.GetOrAdd(shardPath, _ => new object());
        lock (gate)
        {
            var seen = Recorded.GetOrAdd(shardPath, LoadSeen);
            if (!seen.Add(file)) return;
            Directory.CreateDirectory(archive);
            var envelope = new JsonObject
            {
                ["file"] = file,
                ["at"] = at,
                ["event"] = evt.DeepClone()
            };
            string line = envelope.ToJsonString(Compact) + "\n";
            using (var stream = new FileStream(shardPath, FileMode.Append, FileAccess.Write, FileShare.Read))
            using (var writer = new StreamWriter(stream, Utf8NoBom))
                writer.Write(line);
            DailyLogEvidence.Written(shardPath);
        }
    }

    internal static void ReadShards(string archive, string role, long since, long? until, Dictionary<string, JsonObject> result)
    {
        if (!Directory.Exists(archive)) return;
        DateTime minDay = DayOf(since);
        DateTime? maxDay = until.HasValue ? DayOf(until.Value) : null;
        foreach (string path in Directory.EnumerateFiles(archive, "events-*.jsonl"))
        {
            string name = Path.GetFileName(path);
            if (!TryParseShardDay(name, out var day)) continue;
            if (day < minDay || maxDay.HasValue && day > maxDay.Value) continue;
            using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            using var reader = new StreamReader(stream, Utf8NoBom);
            while (reader.ReadLine() is { } line)
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                JsonObject? envelope;
                try { envelope = JsonNode.Parse(line) as JsonObject; }
                catch (JsonException) { continue; }
                string? file = envelope?["file"]?.GetValue<string>();
                if (string.IsNullOrEmpty(file) || result.ContainsKey(file)) continue;
                if (!TryParseEventName(file, out _, out long at)) continue;
                if (at < since || until.HasValue && at > until.Value) continue;
                if (envelope!["event"] is not JsonObject evt) continue;
                if (evt["Role"]?.GetValue<string>() == role) result[file] = evt;
            }
        }
    }

    internal static bool CompactShard(string shardPath)
    {
        shardPath = Path.GetFullPath(shardPath);
        var gate = Locks.GetOrAdd(shardPath, _ => new object());
        lock (gate)
        {
            if (!File.Exists(shardPath)) return false;
            var writtenAt = File.GetLastWriteTimeUtc(shardPath);
            var lines = new List<string>();
            bool changed = false;
            using (var stream = new FileStream(shardPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            using (var reader = new StreamReader(stream, Utf8NoBom))
            {
                while (reader.ReadLine() is { } line)
                {
                    if (string.IsNullOrWhiteSpace(line)) continue;
                    JsonObject? envelope = null;
                    try { envelope = JsonNode.Parse(line) as JsonObject; }
                    catch (JsonException) { }
                    if (envelope?["event"] is JsonObject evt
                        && !evt.ContainsKey("diagnostic_storage")
                        && string.IsNullOrEmpty(DailyLogEvidence.Text(evt["Error"]))
                        && DailyLogEvidence.Text(evt["Kind"]) is "request" or "response")
                    {
                        DailyLogEvidence.RemoveUiTrees(evt);
                        evt["diagnostic_storage"] = "recovery-facts-v1";
                        lines.Add(envelope.ToJsonString(Compact));
                        changed = true;
                    }
                    else
                    {
                        lines.Add(line);
                    }
                }
            }
            if (!changed) return false;
            string tmp = shardPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                using (var output = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                using (var writer = new StreamWriter(output, Utf8NoBom))
                    foreach (string entry in lines) writer.WriteLine(entry);
                File.Move(tmp, shardPath, true);
                File.SetLastWriteTimeUtc(shardPath, writtenAt);
            }
            finally { if (File.Exists(tmp)) try { File.Delete(tmp); } catch { } }
            return true;
        }
    }

    private static HashSet<string> LoadSeen(string shardPath)
    {
        var seen = new HashSet<string>(StringComparer.Ordinal);
        if (!File.Exists(shardPath)) return seen;
        try
        {
            using var stream = new FileStream(shardPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            using var reader = new StreamReader(stream, Utf8NoBom);
            while (reader.ReadLine() is { } line)
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                try
                {
                    if (JsonNode.Parse(line) is JsonObject obj && obj["file"]?.GetValue<string>() is { Length: > 0 } file)
                        seen.Add(file);
                }
                catch (JsonException) { }
            }
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        return seen;
    }
}
