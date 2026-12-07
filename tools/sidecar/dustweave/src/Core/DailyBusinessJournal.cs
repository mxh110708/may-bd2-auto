using System.Text.Json.Nodes;
namespace Dustweave;

public sealed partial class DailyManagedBusiness
{
    // Retain only routing/state metadata, not the large captured frames in each record.
    // Discover history once (accelerated across restarts by an NTFS ChangeTime-verified
    // persistent index). Kernel change notifications refresh only changed paths; a cached
    // lookup never opens every historical file for its stamp.
    private readonly Dictionary<string, JournalHeader> journalHeaders = new(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, DailyDirectoryChanges> journalChanges = new(StringComparer.OrdinalIgnoreCase);
    private readonly HashSet<string> journalPolling = new(StringComparer.OrdinalIgnoreCase);
    private readonly HashSet<string> journalChanged = new(StringComparer.OrdinalIgnoreCase);
    private readonly Dictionary<string, (JournalStamp First, JournalStamp Second)> journalDuplicates = new(StringComparer.OrdinalIgnoreCase);
    private bool journalLoaded, journalDisposed;
    private bool journalRefresh;
    private bool diskIndexDirty;
    internal int JournalFullScans { get; private set; }
    internal int JournalMetadataReads { get; private set; }
    internal int JournalDiskIndexHits { get; private set; }
    internal int JournalContentReads { get; private set; }

    private JournalStamp Stamp(string path)
    {
        JournalMetadataReads++;
        return DailyBusinessHeader.Stamp(path);
    }
    private void SyncJournalHeaders(bool interruptible)
    {
        ObjectDisposedException.ThrowIf(journalDisposed, this);
        bool rescan = !journalLoaded;
        bool useDiskIndex = !journalLoaded && !journalRefresh;
        Dictionary<string, JournalHeader>? diskIndex = null;
        try
        {
            foreach (string name in new[] { "managed-business", "business" })
            {
                string folder = Path.Combine(root, "live", name);
                if (!journalChanges.ContainsKey(folder)) rescan = true;
                CaptureJournalChanges(folder);
            }
            rescan |= journalRefresh;
            if (journalRefresh) useDiskIndex = false;
            var changed = journalChanged.ToHashSet(StringComparer.OrdinalIgnoreCase);
            if (rescan)
            {
                JournalFullScans++;
                if (useDiskIndex) diskIndex = DailyBusinessHeader.LoadDiskIndex(root);
                var paths = journalChanges.Keys.Concat(journalPolling).SelectMany(d => Directory.EnumerateFiles(d, "*.json")).ToHashSet(StringComparer.OrdinalIgnoreCase);
                foreach (string removed in journalHeaders.Keys.Where(p => !paths.Contains(p)).ToArray())
                {
                    journalHeaders.Remove(removed);
                    diskIndexDirty = true;
                }
                changed.UnionWith(paths);
                if (diskIndex != null && diskIndex.Count != paths.Count) diskIndexDirty = true;
            }
            int visited = 0;
            foreach (string path in changed)
            {
                if (interruptible && visited++ % 64 == 0) Stop();
                // File.Exists treats access errors as absence. Only actual
                // deletion may retire a cached intent; unreadable records retry.
                try
                {
                    if ((File.GetAttributes(path) & FileAttributes.Directory) == 0)
                        ReadHeader(path, journalRefresh || journalChanged.Contains(path), diskIndex);
                    else journalHeaders.Remove(path);
                }
                catch (FileNotFoundException) { journalHeaders.Remove(path); diskIndexDirty = true; }
                catch (DirectoryNotFoundException) { journalHeaders.Remove(path); diskIndexDirty = true; }
            }
            journalLoaded = true;
            journalRefresh = false;
            journalChanged.Clear();
            if (diskIndexDirty && rescan)
            {
                DailyBusinessHeader.SaveDiskIndex(root, journalHeaders);
                diskIndexDirty = false;
            }
        }
        catch { journalLoaded = false; journalRefresh = true; throw; } // Never lose an unreadable changed intent.
    }
    private void CaptureJournalChanges(string folder)
    {
        if (journalPolling.Contains(folder)) { Directory.CreateDirectory(folder); journalRefresh = true; return; }
        try
        {
            if (!journalChanges.TryGetValue(folder, out var watcher))
            {
                Directory.CreateDirectory(folder);
                // Arm BEFORE enumeration so writes during discovery are retained.
                journalChanges.Add(folder, watcher = new DailyDirectoryChanges(folder));
            }
            var delta = watcher.Poll();
            journalRefresh |= delta.Rescan;
            foreach (string file in delta.Names) journalChanged.Add(Path.Combine(folder, file));
        }
        catch (Exception ex) when (ex is IOException or System.ComponentModel.Win32Exception or UnauthorizedAccessException)
        {
            // Unsupported notifications must not strand a queue or trust
            // a stale index. Fall back to fresh reads for this session.
            if (journalChanges.Remove(folder, out var broken)) broken.Dispose();
            journalPolling.Add(folder);
            Directory.CreateDirectory(folder);
            journalRefresh = true;
        }
    }
    private KeyValuePair<string, JournalHeader>[] JournalEntries(string? role = null, bool includeLegacy = true, bool interruptible = false)
    {
        SyncJournalHeaders(interruptible);
        return journalHeaders.Where(p => (includeLegacy || Path.GetFileName(Path.GetDirectoryName(p.Key)) == "managed-business")
            && (role == null || p.Value.Summary["role"]?.GetValue<string>() == role)).ToArray();
    }
    internal JsonArray UnknownPending(JsonObject context, ISet<string> knownRoles)
    {
        var result = new JsonArray();
        foreach (var entry in JournalEntries(interruptible: true))
        {
            var header = entry.Value.Summary;
            DailyManagedReconciliation.ValidateRecord(entry.Key, header);
            if (knownRoles.Contains(header["role"]?.GetValue<string>() ?? "")
                || !Pending(header)
                || !JsonNode.DeepEquals(header["account"], context["actor"]![3])
                || !JsonNode.DeepEquals(header["player"], context["actor"]![4])
                || !JsonNode.DeepEquals(header["server"], context["server"]))
                continue;
            result.Add(DailyData.O(("id", header["id"]), ("role", header["role"]), ("stages", new JsonArray("*")), ("recover_in_stage", false), ("reason", "没有已注册的原操作核账规则；保留原记录，未重放请求")));
        }
        return result;
    }
    internal List<(string Path, JsonObject Record)> PendingLegacyRecords(JsonObject context, ISet<string> roles)
    {
        var rows = new List<(string Path, JsonObject Record)>();
        foreach (var entry in JournalEntries(interruptible: true))
        {
            if (!string.Equals(Path.GetFileName(Path.GetDirectoryName(entry.Key)), "business", StringComparison.OrdinalIgnoreCase))
                continue;
            var header = entry.Value.Summary;
            if (!roles.Contains(header["role"]?.GetValue<string>() ?? ""))
                continue;
            DailyManagedReconciliation.ValidateRecord(entry.Key, header);
            if (header["state"]!.GetValue<string>() is not ("prepared" or "dispatching" or "unknown"))
                continue;
            if (!JsonNode.DeepEquals(header["account"], context["actor"]![3])
                || !JsonNode.DeepEquals(header["player"], context["actor"]![4])
                || !JsonNode.DeepEquals(header["server"], context["server"]))
                continue;
            rows.Add((entry.Key, ReadJournalRecord(entry.Key)));
        }
        return rows;
    }
    internal List<(string Path, JsonObject Record)> PendingLegacyFieldTalents(JsonObject context)
    {
        var rows = new List<(string Path, JsonObject Record)>();
        foreach (var entry in JournalEntries(interruptible: true))
        {
            if (!string.Equals(Path.GetFileName(Path.GetDirectoryName(entry.Key)), "business", StringComparison.OrdinalIgnoreCase))
                continue;
            if (!entry.Value.FieldTalentOwns) continue;
            var header = entry.Value.Summary;
            if (header["state"]?.GetValue<string>() is not ("dispatching" or "unknown"))
                continue;
            DailyManagedReconciliation.ValidateRecord(entry.Key, header);
            if (!JsonNode.DeepEquals(header["account"], context["actor"]![3])
                || !JsonNode.DeepEquals(header["player"], context["actor"]![4])
                || !JsonNode.DeepEquals(header["server"], context["server"])
                || !JsonNode.DeepEquals(header["cycle"], context["cycle"]))
                continue;
            rows.Add((entry.Key, ReadJournalRecord(entry.Key)));
        }
        return rows;
    }
    internal void NotifyExternalWrite(string path, JsonObject op)
    {
        if (journalDisposed) return;
        RememberHeader(path, op);
    }
    public void Dispose()
    {
        if (journalDisposed) return;
        journalDisposed = true;
        if (diskIndexDirty && journalLoaded)
        {
            DailyBusinessHeader.SaveDiskIndex(root, journalHeaders);
            diskIndexDirty = false;
        }
        foreach (var watcher in journalChanges.Values) watcher.Dispose();
        journalChanges.Clear();
        journalPolling.Clear();
        journalChanged.Clear();
        journalHeaders.Clear();
    }
    private static JsonObject Summary(JsonObject op)
    {
        var summary = new JsonObject();
        foreach (string key in new[] { "id", "role", "account", "player", "server", "cycle", "state", "presentation", "presentation_closed", "confirmation_not_submitted", "preview_cleanup" })
            summary[key] = op[key]?.DeepClone();
        // Only dispatch.start uses scope to distinguish a trade operation.
        summary["trade"] = DailyTradeJournal.IsTrade(op);
        if (op["role"]?.GetValue<string>() == "dispatch.start" && op["scope"] is JsonObject scope)
            summary["talent_kind"] = scope["kind"]?.DeepClone();
        // Completed journals may contain only compact snapshots. Location is
        // needed to guard unfinished work, never to re-prove a settled action.
        if (Pending(op))
        {
            if (DailyFieldTalentProof.AbsorptionLocation(op) is { } location)
                summary["absorption_map"] = location.Map;
            if (DailyPickupRecovery.Location(op) is { } pickup)
                summary["pickup_map"] = pickup.Map;
        }
        return summary;
    }
    private void RememberHeader(string path, JsonObject op)
    {
        // Consume our own already-known atomic save, retaining every other
        // changed path. Later external edits get their own notification.
        string folder = Path.GetDirectoryName(path)!;
        if (journalChanges.ContainsKey(folder)) CaptureJournalChanges(folder);
        journalChanged.Remove(path);
        var summary = Summary(op);
        bool fieldTalentOwns = DailyFieldTalentProof.Owns(op);
        bool popupClosed = op["recovery_cleanup"]?["popup_closed"]?.GetValue<bool>() == true;
        journalHeaders[path] = new(Stamp(path), summary, fieldTalentOwns, popupClosed);
        journalDuplicates.Remove(op["id"]!.GetValue<string>());
        if (!Pending(summary)) diskIndexDirty = true;
    }
    private JsonObject ReadHeader(string path, bool changed = false, Dictionary<string, JournalHeader>? diskIndex = null)
    {
        var stamp = Stamp(path);
        if (!changed && journalHeaders.TryGetValue(path, out var cached) && cached.Stamp == stamp)
            return cached.Summary;
        if (!changed && diskIndex != null && stamp.ChangeTime != 0
            && diskIndex.TryGetValue(DailyBusinessHeader.RelativeKey(root, path), out var persisted)
            && persisted.Stamp == stamp && !Pending(persisted.Summary))
        {
            JournalDiskIndexHits++;
            journalHeaders[path] = persisted;
            journalDuplicates.Remove(persisted.Summary["id"]?.GetValue<string>() ?? "");
            return persisted.Summary;
        }
        JournalContentReads++;
        var parsed = DailyBusinessHeader.TryReadHeader(path) ?? throw new InvalidDataException("Unreadable business record");
        if (Stamp(path) != stamp)
            throw new StageHostException("pending", "业务记录正在更新；稍后重新核对，未重复提交。");
        journalHeaders[path] = new(stamp, parsed.Summary, parsed.FieldTalentOwns, parsed.PopupClosed);
        journalDuplicates.Remove(parsed.Summary["id"]?.GetValue<string>() ?? "");
        if (stamp.ChangeTime != 0 && !Pending(parsed.Summary)) diskIndexDirty = true;
        return parsed.Summary;
    }
    private JsonObject ReadJournalRecord(string path)
    {
        var stamp = Stamp(path);
        if (!journalHeaders.TryGetValue(path, out var header) || header.Stamp != stamp)
            throw new StageHostException("pending", "业务记录正在更新；稍后重新核对，未重复提交。");
        var op = DailyJson.TryRead<JsonObject>(path) ?? throw new InvalidDataException("Unreadable business record");
        if (Stamp(path) != stamp)
            throw new StageHostException("pending", "业务记录正在更新；稍后重新核对，未重复提交。");
        return op;
    }
    private bool HasUnresolvedRecord(JsonObject context, string role, JsonObject? requestedScope = null)
    {
        Stop();
        var seen = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var entry in JournalEntries(role, interruptible: true))
        {
            string path = entry.Key;
            var op = entry.Value.Summary;
            DailyManagedReconciliation.ValidateRecord(path, op);
            string id = op["id"]!.GetValue<string>();
            if (seen.TryGetValue(id, out var previous))
            {
                // Conflicting copies remain an error even if their headers match.
                CheckJournalDuplicate(id, previous, path);
                continue;
            }
            seen.Add(id, path);
            recordPaths[id] = path;
            if (Pending(op) && op["trade"]?.GetValue<bool>() != true
                && JsonNode.DeepEquals(op["account"], context["actor"]![3])
                && JsonNode.DeepEquals(op["player"], context["actor"]![4])
                && JsonNode.DeepEquals(op["server"], context["server"]))
            {
                // Stealing uses the same network endpoint as research/absorption.
                if (role == "mainline.pickup" && op["pickup_map"] is JsonValue pickupMap && requestedScope?["map"] != null
                    && DailyData.N(requestedScope["map"]) != DailyData.N(pickupMap)) continue;
                // Absorption uncertainty is likewise local to its map. A new
                // cast there remains blocked until a fresh server map query.
                if (role == "dispatch.start" && op["absorption_map"] is JsonValue absorptionMap
                    && requestedScope?["kind"] != null && requestedScope["map"] != null
                    && (DailyData.N(requestedScope["kind"]) != 4 || DailyData.N(requestedScope["map"]) != DailyData.N(absorptionMap))) continue;
                // An unknown steal still blocks more theft, not unrelated talents.
                if (role == "dispatch.start" && DailyData.N(op["talent_kind"]) == 1 && requestedScope?["kind"] is JsonValue kind &&
                    kind.TryGetValue<int>(out var requested) && requested is 2 or 3 or 4 or 6 or 17 or 20) continue;
                return true;
            }
        }
        return false;
    }
    private void CheckJournalDuplicate(string id, string first, string second)
    {
        var stamps = (journalHeaders[first].Stamp, journalHeaders[second].Stamp);
        if (journalDuplicates.TryGetValue(id, out var prior) && prior == stamps) return;
        if (!JsonNode.DeepEquals(ReadJournalRecord(first), ReadJournalRecord(second)))
            throw new StageHostException("pending", "发现同一操作的冲突记录，未覆盖或重复提交：" + id);
        journalDuplicates[id] = stamps;
    }
}
