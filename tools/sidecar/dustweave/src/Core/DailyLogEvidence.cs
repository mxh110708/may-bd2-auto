using System.Collections.Concurrent;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
namespace Dustweave;

// The workflow, not a successful button dispatch, decides when diagnostic frames
// can be discarded. Files remain crash-safe while a stage is running.
public sealed class DailyLogEvidence : IDisposable
{
    static readonly AsyncLocal<DailyLogEvidence?> Current = new();
    readonly DailyLogEvidence? parent;
    readonly string root;
    readonly ConcurrentDictionary<string, long> written = new(StringComparer.OrdinalIgnoreCase);
    long sequence;
    bool complete, disposed;
    public DailyLogEvidence(string root)
    {
        this.root = Path.GetFullPath(root);
        parent = Current.Value;
        Current.Value = this;
    }
    public void Complete() => complete = true;
    // Standalone training holds the automation lease across many rounds, so an
    // idle sweep may be hours away. Finish only this round's durable write set.
    internal void FinishTrainingRound()
    {
        Complete();
        Close(compactNow: true);
    }
    internal static void Written(string path)
    {
        var scope = Current.Value;
        if (scope != null && !scope.disposed && path.StartsWith(scope.root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
            scope.written.GetOrAdd(path, _ => Interlocked.Increment(ref scope.sequence));
    }
    internal static string Text(JsonNode? value) => value is JsonValue v && v.TryGetValue<string>(out var s) ? s : "";
    internal static bool Settled(JsonObject value) => Text(value["state"]) == "completed"
        && Text(value["presentation"]) is "" or "settled" or "completed"
        && (Text(value["role"]) is not (DailyFreeDrawProof.Role or DailyFriendshipProof.Role or DailyManagementProof.Role
            or DailyManagementProof.Helpers or DailyManagementProof.Cafeteria or DailyManagementProof.Fishing)
            || value["presentation_closed"] is JsonValue closed && closed.TryGetValue<bool>(out var yes) && yes);

    // Keep native values, identity, request/response ordering and business proof.
    // Only UI trees and redundant snapshots are removed from settled recovery data.
    internal static void RemoveUiTrees(JsonNode? node)
    {
        if (node is JsonObject obj)
        {
            if (obj.ContainsKey("ProcessId") && obj.ContainsKey("Instance"))
            {
                obj.Remove("Surfaces");
                obj.Remove("Targets");
                obj.Remove("SquareNavigation");
            }
            foreach (var pair in obj.ToArray()) RemoveUiTrees(pair.Value);
        }
        else if (node is JsonArray array) foreach (var child in array) RemoveUiTrees(child);
    }
    // An archived event and its in-flight copy can straddle compaction. Compare
    // the same recovery facts that compaction preserves, not optional UI trees.
    // Identity, timestamps, sequence, role and every native result remain strict.
    internal static bool SameEventFacts(JsonObject left, JsonObject right)
    {
        if (JsonNode.DeepEquals(left, right)) return true;
        JsonObject Facts(JsonObject source)
        {
            var copy = source.DeepClone().AsObject();
            RemoveUiTrees(copy);
            if (Text(copy["diagnostic_storage"]) == "recovery-facts-v1") copy.Remove("diagnostic_storage");
            return copy;
        }
        return JsonNode.DeepEquals(Facts(left), Facts(right));
    }
    internal static JsonObject QueueSnapshot(JsonObject record)
    {
        var saved = record.DeepClone().AsObject();
        // Queue history needs outcomes, counts, native proof and progress, not
        // another copy of every button tree already held by the step/business
        // journals. Incomplete stages keep their full diagnostic result.
        if (saved["items"] is JsonArray items)
            foreach (var item in items.OfType<JsonObject>())
                if (Text(item["state"]) is "completed" or "skipped") RemoveUiTrees(item["result"]);
        return saved;
    }
    static void Summary(JsonObject value)
    {
        foreach (string key in new[] { "before", "after", "opening_frame", "last_observed", "transport", "events", "last_observation", "preview_frame", "preview_opening_frame", "presentation_frame" }) value.Remove(key);
        value["diagnostic_storage"] = "summary-v1";
    }
    static bool TrimStaticDefinitions(JsonObject value)
    {
        if (value["scope"] is not JsonObject scope) return false;
        bool changed = false;
        if (scope["definitions"] is JsonArray defs && defs.Count > 1)
        {
            scope["definitions_count"] = defs.Count;
            scope.Remove("definitions");
            changed = true;
        }
        if (scope["section_definitions"] is JsonArray sections && sections.Count > 0)
        {
            scope["section_definitions_count"] = sections.Count;
            scope.Remove("section_definitions");
            changed = true;
        }
        return changed;
    }
    static void DeduplicateBefore(JsonNode? node)
    {
        if (node is JsonObject obj && obj["before"] != null && JsonNode.DeepEquals(obj["before"], obj["receipt"]?["Before"]))
            obj.Remove("before");
    }
    static bool FieldTalentSettled(JsonObject value) =>
        Text(value["state"]) == "completed"
        || string.IsNullOrEmpty(Text(value["state"])) && Text(value["transport"]?["state"]) == "observed_receipt";
    static bool SafePath(string root, string path)
    {
        if (!path.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) return false;
        for (string? p = path; p != null; p = Path.GetDirectoryName(p))
            if ((File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0) return false;
        return true;
    }
    static readonly ConcurrentDictionary<string, object> ShardLocks = new(StringComparer.OrdinalIgnoreCase);
    static readonly JsonSerializerOptions CompactJson = new(DailyJson.Options) { WriteIndented = false };
    static readonly UTF8Encoding Utf8NoBom = new(false);

    static void AppendJsonLine(string shardPath, JsonObject lineObj)
    {
        shardPath = Path.GetFullPath(shardPath);
        var gate = ShardLocks.GetOrAdd(shardPath, _ => new object());
        lock (gate)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(shardPath)!);
            using var stream = new FileStream(shardPath, FileMode.Append, FileAccess.Write, FileShare.Read);
            using var writer = new StreamWriter(stream, Utf8NoBom);
            writer.WriteLine(lineObj.ToJsonString(CompactJson));
        }
    }

    internal static void AppendTalentLog(string root, string commandId, JsonObject log)
    {
        Try(() =>
        {
            root = Path.GetFullPath(root);
            string folder = Path.Combine(root, "live", "field-talents");
            if (Directory.Exists(folder) && !SafePath(root, folder)) return false;
            var entry = log.DeepClone().AsObject();
            entry["id"] = commandId;
            entry["at"] = DateTime.UtcNow.ToString("O");
            DeduplicateBefore(entry["transport"]);
            RemoveUiTrees(entry);
            entry["diagnostic_storage"] = "recovery-facts-v1";
            string shard = Path.Combine(folder, $"talents-{DateTime.UtcNow:yyyyMMdd}.jsonl");
            AppendJsonLine(shard, entry);
            return true;
        });
    }

    internal static void RetireFieldTalentCopy(string root, string path)
    {
        Try(() =>
        {
            root = Path.GetFullPath(root); path = Path.GetFullPath(path);
            if (Path.GetDirectoryName(path) != Path.Combine(root, "live", "field-talents")
                || !GuildStore.ValidId(Path.GetFileNameWithoutExtension(path))
                || !File.Exists(path) || !SafePath(root, path)) return false;
            var file = new FileInfo(path);
            return DailyLogFileRemoval.Delete(new(path, file.Length, file.LastWriteTimeUtc, file.CreationTimeUtc));
        });
    }

    // Called only after a flushed successor contains the complete earlier record.
    // A busy/changed file is harmless duplication, never an automation failure.
    internal static void RetireStepCopy(string root, string folder, string name)
    {
        Try(() =>
        {
            root = Path.GetFullPath(root); folder = Path.GetFullPath(folder);
            if (Path.GetDirectoryName(folder) != Path.Combine(root, "live", "steps")
                || !GuildStore.ValidId(Path.GetFileName(folder)) || name is not ("before.json" or "transport.json")) return false;
            string path = Path.Combine(folder, name);
            if (!File.Exists(path) || !SafePath(root, path)) return false;
            var file = new FileInfo(path);
            return DailyLogFileRemoval.Delete(new(path, file.Length, file.LastWriteTimeUtc, file.CreationTimeUtc));
        });
    }
    internal static bool CompactRecord(string root, string path, bool workflowCompleted, bool expired = false, bool healOversized = false)
    {
        if (!workflowCompleted || !SafePath(root, path)) return false;
        string tree = Path.GetFileName(Path.GetDirectoryName(path)) ?? "";
        if (tree == "event-journal" && Path.GetExtension(path).Equals(".jsonl", StringComparison.OrdinalIgnoreCase))
            return !healOversized && DailyEventJournal.CompactShard(path);
        var value = DailyJson.TryRead<JsonObject>(path);
        if (value == null) return false;
        string existingStorage = Text(value["diagnostic_storage"]);
        if (!healOversized && (existingStorage == "summary-v1" || value.ContainsKey("diagnostic_storage") && !expired)) return false;
        if (tree is "weekly-npc-queries" or "reward-queries")
        {
            if (healOversized || tree == "weekly-npc-queries" && Text(value["state"]) != "completed") return false;
            // Query results may themselves contain an entire inventory. Keep a count,
            // not another full response; the workflow consumes the original in memory.
            value["result_fields"] = value["result"] is JsonObject result ? result.Count : 0;
            value.Remove("result"); Summary(value);
        }
        else if (tree is "business" or "managed-business")
        {
            // Conflicting/duplicated journals are deliberately compared byte-for-
            // value by recovery. Do not rewrite one side of that comparison.
            string peer = Path.Combine(root,"live",tree == "business" ? "managed-business" : "business",Path.GetFileName(path));
            if(File.Exists(peer))return false;
            if (expired ? Text(value["state"]) is not ("completed" or "rejected" or "server_rejected" or "superseded") : !Settled(value)) return false;
            if (healOversized && existingStorage.Length > 0 && (!expired || existingStorage == "summary-v1"))
            {
                if (!TrimStaticDefinitions(value)) return false;
                RemoveUiTrees(value);
            }
            else if (expired)
            {
                // Historical ownership checks still inspect before.Frame. Keep its
                // identity and configuration, but not inventories or UI snapshots.
                var snapshots = new Dictionary<string,JsonObject>();
                foreach (string key in new[] { "before", "after" })
                    if (value[key] is JsonObject snapshot)
                    {
                        snapshots[key] = snapshot.DeepClone().AsObject();
                        snapshots[key].Remove("Readings"); snapshots[key].Remove("Taps");
                        RemoveUiTrees(snapshots[key]);
                    }
                TrimStaticDefinitions(value);
                Summary(value);
                foreach (var pair in snapshots) value[pair.Key] = pair.Value;
                RemoveUiTrees(value);
            }
            else
            {
                if (JsonNode.DeepEquals(value["last_observation"], value["after"])) value.Remove("last_observation");
                value.Remove("preview_frame"); value.Remove("opening_frame"); value.Remove("preview_opening_frame"); value.Remove("presentation_frame");
                TrimStaticDefinitions(value);
                RemoveUiTrees(value);
                value["diagnostic_storage"] = "recovery-facts-v1";
            }
        }
        else if (tree == "event-journal" && !healOversized && string.IsNullOrEmpty(Text(value["Error"])) && Text(value["Kind"]) is "request" or "response")
        {
            RemoveUiTrees(value);
            value["diagnostic_storage"] = "recovery-facts-v1";
        }
        else if (tree == "field-talents" && !healOversized
            && (expired ? Text(value["state"]) is "" or "completed" or "rejected" or "server_rejected" or "superseded" : FieldTalentSettled(value))
            && value["transport"]?["command"] is JsonObject command && BusinessResolved(root, command))
        {
            if (expired)
            {
                if (Text(command["Id"]) is { Length: > 0 } commandId) value["command_id"] = commandId;
                Summary(value);
            }
            else
            {
                value.Remove("after");
                value.Remove("events");
                value.Remove("last_observation");
                DeduplicateBefore(value["transport"]);
                RemoveUiTrees(value);
                value["diagnostic_storage"] = "recovery-facts-v1";
            }
        }
        else if (tree is "trade-closes" or "trade-previews" && !healOversized
            && Text(value["state"]) is "completed" or "cancelled")
        {
            if (expired)
            {
                value.Remove("close");
                value.Remove("confirm");
                Summary(value);
            }
            else
            {
                DeduplicateBefore(value["close"]);
                DeduplicateBefore(value["confirm"]);
                DeduplicateBefore(value["transport"]);
                RemoveUiTrees(value);
                value["diagnostic_storage"] = "recovery-facts-v1";
            }
        }
        else return false;
        var writtenAt = File.GetLastWriteTimeUtc(path);
        DailyJson.Write(path, value);
        File.SetLastWriteTimeUtc(path, writtenAt); // Compaction is not new evidence.
        return true;
    }
    internal static bool BusinessResolved(string root, JsonObject? intent)
    {
        string reason = Text(intent?["Reason"]);
        int start = reason.IndexOf("business:", StringComparison.Ordinal);
        if (start < 0) return true;
        string id = reason[(start + 9)..].Split('|')[0];
        if (!GuildStore.ValidId(id)) return false;
        bool found = false;
        foreach (string tree in new[] { "business", "managed-business" })
        {
            string path = Path.Combine(root, "live", tree, id + ".json");
            if (!File.Exists(path)) continue;
            if (!SafePath(root, path)) return false;
            var record = DailyJson.TryRead<JsonObject>(path);
            if (record == null || Text(record["state"]) is not ("completed" or "rejected" or "server_rejected" or "superseded")) return false;
            found = true;
        }
        return found;
    }
    static readonly HashSet<string> StandardStepFiles = new(StringComparer.Ordinal) { "before.json", "intent.json", "transport.json", "result.json" };

    static bool TryRollUpObservedStep(string root, string folder, JsonObject? intent, JsonObject result)
    {
        string id = Path.GetFileName(folder);
        if (!GuildStore.ValidId(id) || Text(result["state"]) != "observed_expected_ui") return false;
        // Keep individual step folders whenever a field-talent sidecar still references this step.
        if (File.Exists(Path.Combine(root, "live", "field-talents", id + ".json"))) return false;
        if (!SafePath(root, folder)) return false;
        var entries = new DirectoryInfo(folder).GetFileSystemInfos();
        var files = entries.OfType<FileInfo>().ToArray();
        if (entries.Length != files.Length || files.Length == 0
            || files.Any(f => !StandardStepFiles.Contains(f.Name) || (f.Attributes & FileAttributes.ReparsePoint) != 0))
            return false;
        string resultPath = Path.Combine(folder, "result.json");
        var writtenAt = File.Exists(resultPath) ? File.GetLastWriteTimeUtc(resultPath) : DateTime.UtcNow;
        var summary = result.DeepClone().AsObject();
        Summary(summary);
        RemoveUiTrees(summary);
        var line = new JsonObject
        {
            ["id"] = id,
            ["at"] = writtenAt.ToString("O"),
            ["result"] = summary
        };
        if (intent != null) line["intent"] = intent.DeepClone();
        string stepsRoot = Path.Combine(root, "live", "steps");
        string shard = Path.Combine(stepsRoot, $"steps-{writtenAt:yyyyMMdd}.jsonl");
        if (File.Exists(shard) && !SafePath(root, shard)) return false;
        AppendJsonLine(shard, line);
        bool allRemoved = true;
        foreach (var f in files)
            if (!DailyLogFileRemoval.Delete(new(f.FullName, f.Length, f.LastWriteTimeUtc, f.CreationTimeUtc)))
                allRemoved = false;
        if (allRemoved)
            Try(() => { if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder); return true; });
        return allRemoved;
    }

    internal static bool CompactStep(string root, string folder, bool workflowCompleted)
    {
        var intent = DailyJson.TryRead<JsonObject>(Path.Combine(folder, "intent.json"));
        string path = Path.Combine(folder, "result.json");
        var result = DailyJson.TryRead<JsonObject>(path);
        if (result == null || !BusinessResolved(root, intent)
            || Text(result["state"]) != "observed_expected_ui" && !(workflowCompleted && Text(result["state"]) == "dispatched_only")) return false;
        if (!SafePath(root, path)) return false;
        // Completed observed_expected_ui steps outside failure neighborhoods roll directly
        // into the daily JSONL shard, avoiding tens of thousands of tiny step folders.
        if (Text(result["state"]) == "observed_expected_ui" && TryRollUpObservedStep(root, folder, intent, result))
            return true;
        if (result.ContainsKey("diagnostic_storage")) return false;
        var nativeAfter = (result["receipt"] as JsonObject)?["After"];
        var distinctAfter = result["after"] is JsonObject after && !JsonNode.DeepEquals(after,nativeAfter) ? after : null;
        if (distinctAfter != null && nativeAfter != null) result["receipt"]!.AsObject().Remove("After");
        Summary(result);
        // Retain the receipt for pending talent/route recovery; the full command is
        // still in intent.json. No in-memory result or native receipt is altered.
        RemoveUiTrees(result);
        if (distinctAfter != null) result["after"] = distinctAfter;
        if (distinctAfter != null && nativeAfter != null) result["receipt"]!["After"] = nativeAfter;
        var writtenAt = File.GetLastWriteTimeUtc(path);
        DailyJson.Write(path, result);
        File.SetLastWriteTimeUtc(path, writtenAt);
        foreach (string name in new[] { "before.json", "transport.json" })
        {
            string old = Path.Combine(folder, name);
            if (!File.Exists(old) || !SafePath(root, old)) continue;
            var f = new FileInfo(old);
            DailyLogFileRemoval.Delete(new(old, f.Length, f.LastWriteTimeUtc, f.CreationTimeUtc));
        }
        return true;
    }

    // Call only for a step outside the failure neighborhood of a confirmed workflow.
    // Compare both originals before either one's UI diagnostics are compacted.
    static void MergeTalentReceipt(string root, string step)
    {
        string id = Path.GetFileName(step);
        string field = Path.Combine(root,"live","field-talents",id+".json");
        if (!GuildStore.ValidId(id) || !File.Exists(field) || !SafePath(root,field)) return;
        var log = DailyJson.TryRead<JsonObject>(field);
        if (log?["transport"] is not JsonObject transport || transport["receipt"] is not JsonObject receipt ||
            transport["command"] is not JsonObject command || Text(command["Kind"]) != "mainline_talent" ||
            Text(command["Id"]) != id || receipt["Command"] is not JsonObject attached || Text(attached["Id"]) != id ||
            Text(log["state"]) is not ("" or "completed")) return;
        string reason = Text(command["Reason"]);
        if (!reason.StartsWith("business:",StringComparison.Ordinal)) return;
        string owner = reason[9..].Split('|')[0];
        if (!GuildStore.ValidId(owner)) return;
        // Practice writes a transport-only file. The owning business operation,
        // never dispatch or a missing field state, establishes final completion.
        string businessPath = Path.Combine(root,"live","managed-business",owner+".json");
        if (!File.Exists(businessPath) || !SafePath(root,businessPath) || File.Exists(Path.Combine(root,"live","business",owner+".json"))) return;
        var op = DailyJson.TryRead<JsonObject>(businessPath);
        if (op == null || !Settled(op) || op["result"] is not JsonObject || Text(op["command_id"]) != id || Text(op["id"]) != owner) return;
        string result = Path.Combine(step,"result.json");
        if (!File.Exists(result) || !SafePath(root,result)) return;
        var saved = DailyJson.TryRead<JsonObject>(result);
        if (Text(saved?["id"]) != id || !JsonNode.DeepEquals(saved?["receipt"],receipt)) return;
        var at = File.GetLastWriteTimeUtc(field);
        transport.Remove("receipt");
        transport["receipt_step_id"] = id;
        RemoveUiTrees(log);
        DailyJson.Write(field,log);
        File.SetLastWriteTimeUtc(field,at);
    }

    // Field journals and steps have different retention windows. Before removing
    // a step, put its receipt back into a surviving field journal atomically.
    internal static bool PreserveTalentReceipt(string root, string step)
    {
        string id = Path.GetFileName(step);
        string path = Path.Combine(root,"live","field-talents",id+".json");
        if (!File.Exists(path)) return true;
        if (!SafePath(root,path)) return false;
        var log = DailyJson.TryRead<JsonObject>(path);
        if (log == null) return false;
        if (log["transport"] is not JsonObject transport || !transport.ContainsKey("receipt_step_id")) return true;
        var at = File.GetLastWriteTimeUtc(path);
        if (!GuildStore.ValidId(id) || Text(transport["receipt_step_id"]) != id) return false;
        string source = Path.Combine(step,"result.json");
        if (!File.Exists(source) || !SafePath(root,source)) return false;
        var result = DailyJson.TryRead<JsonObject>(source);
        if (Text(result?["id"]) != id || result?["receipt"] is not JsonObject receipt ||
            receipt["Command"] is not JsonObject command || Text(command["Id"]) != id) return false;
        transport["receipt"] = receipt.DeepClone();
        transport.Remove("receipt_step_id");
        DailyJson.Write(path,log);
        File.SetLastWriteTimeUtc(path,at);
        return true;
    }
    public void Dispose() => Close(compactNow: false);
    void Close(bool compactNow)
    {
        if (disposed) return;
        disposed = true; Current.Value = parent;
        if (written.IsEmpty) return;
        // Persist the work before compacting. Even an interruption between two
        // files leaves an idempotent job for the next idle sweep.
        Try(() =>
        {
            string job = Path.Combine(root,"live","log-compaction",Guid.NewGuid().ToString("N")+".json");
            string[] paths = written.OrderBy(p => p.Value).Select(p => p.Key).ToArray();
            DailyJson.Write(job,new { complete, order = "write-sequence-v1", paths = paths.Select(p => Path.GetRelativePath(root,p)).ToArray() });
            if (compactNow)
            {
                CompactWritten(root,paths.Where(p=>File.Exists(p)&&SafePath(root,p)).ToArray(),complete,true,CancellationToken.None);
                var f=new FileInfo(job);
                DailyLogFileRemoval.Delete(new(job,f.Length,f.LastWriteTimeUtc,f.CreationTimeUtc));
            }
            return true;
        });
    }
    static void CompactWritten(string root, string[] written, bool complete, bool ordered, CancellationToken token)
    {
        // Diagnostics must never turn an otherwise completed stage into a failure.
        // Compaction is bounded to files produced by this stage, never a whole-root scan.
        var steps = written.Where(p => string.Equals(Path.GetDirectoryName(Path.GetDirectoryName(p)), Path.Combine(root, "live", "steps"),StringComparison.OrdinalIgnoreCase))
            .Select(p => Path.GetDirectoryName(p)!).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        // File timestamps may tie or go backwards, and dictionary enumeration
        // is not execution order. New journals carry first-write order durably.
        if (!ordered) steps = steps.OrderBy(p => File.GetLastWriteTimeUtc(Path.Combine(p, "intent.json"))).ToArray();
        var preserve = new HashSet<int>();
        for (int i = 0; i < steps.Length; i++)
        {
            token.ThrowIfCancellationRequested();
            var result = DailyJson.TryRead<JsonObject>(Path.Combine(steps[i], "result.json"));
            if (Text(result?["state"]) is not ("observed_expected_ui" or "dispatched_only") || !complete && i >= steps.Length - 3)
                for (int j = Math.Max(0, i - 3); j <= Math.Min(steps.Length - 1, i + 2); j++) preserve.Add(j);
        }
        if (!ordered)
        {
            // Older journals cannot disambiguate equal timestamps. Retain the
            // whole tied group instead of discarding a possible failure neighbor.
            var times = preserve.Select(i => File.GetLastWriteTimeUtc(Path.Combine(steps[i], "intent.json"))).ToHashSet();
            for (int i = 0; i < steps.Length; i++)
                if (times.Contains(File.GetLastWriteTimeUtc(Path.Combine(steps[i], "intent.json")))) preserve.Add(i);
        }
        for (int i = 0; i < steps.Length; i++)
        {
            token.ThrowIfCancellationRequested();
            if (!preserve.Contains(i))
            {
                if (complete) MergeTalentReceipt(root,steps[i]);
                CompactStep(root, steps[i], complete);
            }
        }
        if (complete) foreach (string path in written)
        {
            token.ThrowIfCancellationRequested();
            if (File.Exists(path)) CompactRecord(root, path, true);
        }
    }
    public static bool HasPending(string root)
    {
        try { return Directory.Exists(Path.Combine(root,"live","log-compaction"))
            && Directory.EnumerateFiles(Path.Combine(root,"live","log-compaction"),"*.json").Any(); }
        catch(Exception e) when(e is IOException or UnauthorizedAccessException) { return false; }
    }
    public static Task FlushAsync(string root, CancellationToken token = default) => Task.Run(() =>
    {
        root=Path.GetFullPath(root);string folder=Path.Combine(root,"live","log-compaction");
        if(!Directory.Exists(folder)||!SafePath(root,folder))return;
        foreach(string file in Directory.EnumerateFiles(folder,"*.json"))
        {
            token.ThrowIfCancellationRequested();
            Try(() =>
            {
                if(!SafePath(root,file))return false;
                var value=DailyJson.TryRead<JsonObject>(file);
                if(value?["paths"] is not JsonArray paths || paths.Count>100000 || value["complete"] is not JsonValue finished || !finished.TryGetValue<bool>(out var complete))return false;
                string[] records=paths.Select(p=>Text(p)).Select(p=>Path.GetFullPath(Path.Combine(root,p)))
                    .Where(p=>p.StartsWith(Path.Combine(root,"live")+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)&&File.Exists(p)&&SafePath(root,p)).ToArray();
                CompactWritten(root,records,complete,Text(value["order"]) == "write-sequence-v1",token);
                var f=new FileInfo(file);
                return DailyLogFileRemoval.Delete(new(file,f.Length,f.LastWriteTimeUtc,f.CreationTimeUtc));
            });
        }
    },token);
    // Legacy successful journals receive the same policy on the next idle sweep.
    // Pending operations stay independent of diagnostic retention: deleting their
    // proof would make safe recovery impossible. They are never classified as success.
    public static Task MaintainAsync(string root, CancellationToken token = default) => Task.Run(() =>
    {
        root = Path.GetFullPath(root);
        var expiryCutoff = DateTime.UtcNow.AddDays(-7);
        var settledSummaryCutoff = DateTime.UtcNow.AddDays(-2);
        var recentCutoff = DateTime.UtcNow.AddMinutes(-5);
        foreach (string tree in new[] { "business", "managed-business", "field-talents", "trade-closes", "trade-previews", "weekly-npc-queries", "reward-queries" })
        {
            string folder = Path.Combine(root, "live", tree);
            if (!Directory.Exists(folder) || !SafePath(root, folder)) continue;
            foreach (string path in Directory.EnumerateFiles(folder, "*.json"))
            {
                token.ThrowIfCancellationRequested();
                var written = File.GetLastWriteTimeUtc(path);
                bool expired = written < expiryCutoff;
                if (!expired && written >= recentCutoff) continue;
                var peek = DailyBusinessHeader.PeekCompactionState(path);
                if (!peek.Valid) continue;
                bool businessTree = tree is "business" or "managed-business";
                if (peek.DiagnosticStorage == "summary-v1")
                {
                    if (businessTree && new FileInfo(path).Length > 64 * 1024)
                        Try(() => CompactRecord(root, path, true, expired: expired, healOversized: true));
                    continue;
                }
                // Settled business records older than 48h no longer need full inventory
                // Readings/events; transition them to summary-v1 while keeping result + identity.
                // Unsettled/rejected/unclosed-popup records still wait for the full 7-day window.
                bool settledSummary = businessTree && !expired && written < settledSummaryCutoff && peek.State == "completed";
                if (settledSummary)
                {
                    Try(() =>
                    {
                        var record = DailyJson.TryRead<JsonObject>(path);
                        return record != null && Settled(record) && CompactRecord(root, path, true, expired: true);
                    });
                    continue;
                }
                if (!expired && !string.IsNullOrEmpty(peek.DiagnosticStorage))
                {
                    if (businessTree && new FileInfo(path).Length > 64 * 1024)
                        Try(() => CompactRecord(root, path, true, expired: false, healOversized: true));
                    continue;
                }
                if (tree is "trade-closes" or "trade-previews")
                {
                    if (peek.State is not ("completed" or "cancelled")) continue;
                }
                else if (tree == "weekly-npc-queries")
                {
                    if (peek.State != "completed") continue;
                }
                else if (tree == "reward-queries")
                {
                    // Queries are summarized to result_fields once older than 5 minutes.
                }
                else if (tree == "field-talents")
                {
                    if (!expired && peek.State is not (null or "" or "completed")) continue;
                    if (expired && peek.State is not (null or "" or "completed" or "rejected" or "server_rejected" or "superseded")) continue;
                }
                else
                {
                    if (!expired && peek.State != "completed") continue;
                    if (expired && peek.State is not ("completed" or "rejected" or "server_rejected" or "superseded")) continue;
                }
                Try(() => CompactRecord(root, path, true, expired: expired));
            }
        }
        MaintainSteps(root, token);
        string eventJournal = Path.Combine(root, "live", "event-journal");
        if (Directory.Exists(eventJournal) && SafePath(root, eventJournal))
            foreach (string path in Directory.EnumerateFiles(eventJournal, "events-*.jsonl"))
            {
                token.ThrowIfCancellationRequested();
                if (File.GetLastWriteTimeUtc(path) >= recentCutoff) continue;
                Try(() => SafePath(root, path) && DailyEventJournal.CompactShard(path));
            }
        // Legacy disk receipts predate the pipe mailbox. Retain their identity,
        // command and outcome, but not obsolete UI trees after the diagnostic window.
        string receipts=Path.Combine(root,"live","receipts");
        if(Directory.Exists(receipts)&&SafePath(root,receipts))foreach(string path in Directory.EnumerateFiles(receipts,"*.json"))
        {
            token.ThrowIfCancellationRequested();
            if(File.GetLastWriteTimeUtc(path)>=DateTime.UtcNow.AddDays(-7))continue;
            Try(()=>
            {
                if(!SafePath(root,path))return false;
                var value=DailyJson.TryRead<JsonObject>(path);
                if(value==null || value.ContainsKey("diagnostic_storage") || value["Command"] is not JsonObject command
                    || Text(command["Id"])!=Path.GetFileNameWithoutExtension(path) || !GuildStore.ValidId(Text(command["Id"]))
                    || Text(value["State"]) is not ("observed_after_dispatch" or "rejected" or "detached") || !BusinessResolved(root,command))return false;
                DateTime written=File.GetLastWriteTimeUtc(path);
                RemoveUiTrees(value);value["diagnostic_storage"]="recovery-facts-v1";
                DailyJson.Write(path,value);File.SetLastWriteTimeUtc(path,written);return true;
            });
        }
        string recovery=Path.Combine(root,"live","step-recovery");
        if(Directory.Exists(recovery)&&SafePath(root,recovery))foreach(string path in Directory.EnumerateFiles(recovery,"*.json"))
        {
            token.ThrowIfCancellationRequested();
            Try(() =>
            {
                if(!SafePath(root,path))return false;
                var value=DailyJson.TryRead<JsonObject>(path);
                if(value?["intent"] is not JsonObject intent || !BusinessResolved(root,intent))return false;
                var f=new FileInfo(path);
                return DailyLogFileRemoval.Delete(new(path,f.Length,f.LastWriteTimeUtc,f.CreationTimeUtc));
            });
        }
    }, token);
    // Catch-up compaction for historical steps left uncompacted after interrupted runs.
    // Failure steps and their surrounding neighborhood always keep full diagnostic frames,
    // and dispatch-only steps always respect the 48-hour evidence floor.
    static void MaintainSteps(string root, CancellationToken token)
    {
        string stepsDir = Path.Combine(root, "live", "steps");
        if (!Directory.Exists(stepsDir) || !SafePath(root, stepsDir)) return;
        var now = DateTime.UtcNow;
        var recentUiCutoff = now.AddHours(-1);
        var dispatchFloor = now.AddDays(-2);
        var entries = new List<(string Folder, string ResultPath, DateTime Written, bool Success, string? State, string? Storage)>();
        foreach (string folder in Directory.EnumerateDirectories(stepsDir))
        {
            token.ThrowIfCancellationRequested();
            string id = Path.GetFileName(folder);
            if (!GuildStore.ValidId(id) || !SafePath(root, folder)) continue;
            string resultPath = Path.Combine(folder, "result.json");
            if (!File.Exists(resultPath))
            {
                entries.Add((folder, resultPath, Directory.GetLastWriteTimeUtc(folder), false, null, null));
                continue;
            }
            var written = File.GetLastWriteTimeUtc(resultPath);
            var peek = DailyBusinessHeader.PeekCompactionState(resultPath);
            bool success = peek.Valid && peek.State is "observed_expected_ui" or "dispatched_only";
            entries.Add((folder, resultPath, written, success, peek.State, peek.DiagnosticStorage));
        }
        if (entries.Count == 0) return;
        entries.Sort((a, b) => a.Written.CompareTo(b.Written));
        var preserve = new HashSet<int>();
        for (int i = 0; i < entries.Count; i++)
        {
            token.ThrowIfCancellationRequested();
            if (entries[i].Success) continue;
            for (int j = Math.Max(0, i - 3); j <= Math.Min(entries.Count - 1, i + 2); j++) preserve.Add(j);
            DateTime failTime = entries[i].Written;
            for (int j = i - 4; j >= 0 && failTime - entries[j].Written <= TimeSpan.FromSeconds(5); j--) preserve.Add(j);
            for (int j = i + 3; j < entries.Count && entries[j].Written - failTime <= TimeSpan.FromSeconds(5); j++) preserve.Add(j);
        }
        for (int i = 0; i < entries.Count; i++)
        {
            token.ThrowIfCancellationRequested();
            if (preserve.Contains(i)) continue;
            var e = entries[i];
            bool canCompact = e.State == "observed_expected_ui" && e.Written < recentUiCutoff
                || e.State == "dispatched_only" && e.Written < dispatchFloor;
            if (!canCompact) continue;
            if (string.IsNullOrEmpty(e.Storage) || e.State == "observed_expected_ui")
            {
                Try(() =>
                {
                    if (e.Written < dispatchFloor) MergeTalentReceipt(root, e.Folder);
                    return CompactStep(root, e.Folder, workflowCompleted: true);
                });
            }
            if (e.Written < dispatchFloor && File.Exists(e.ResultPath) && new FileInfo(e.ResultPath).Length > 16 * 1024)
            {
                Try(() =>
                {
                    if (!SafePath(root, e.ResultPath)) return false;
                    var intent = DailyJson.TryRead<JsonObject>(Path.Combine(e.Folder, "intent.json"));
                    if (!BusinessResolved(root, intent)) return false;
                    var result = DailyJson.TryRead<JsonObject>(e.ResultPath);
                    if (result == null || Text(result["diagnostic_storage"]) != "summary-v1") return false;
                    if (result["after"] == null && result["receipt"]?["After"]?["Surfaces"] == null) return false;
                    var writtenAt = File.GetLastWriteTimeUtc(e.ResultPath);
                    result.Remove("after");
                    RemoveUiTrees(result);
                    DailyJson.Write(e.ResultPath, result);
                    File.SetLastWriteTimeUtc(e.ResultPath, writtenAt);
                    return true;
                });
            }
        }
    }
    static void Try(Func<bool> action)
    {
        try { action(); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or System.Text.Json.JsonException or InvalidOperationException or ArgumentException or NotSupportedException or FormatException) { }
    }
}
