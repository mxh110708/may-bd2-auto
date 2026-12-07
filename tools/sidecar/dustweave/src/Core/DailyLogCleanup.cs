using System.Text.Json;
namespace Dustweave;

public sealed record DailyLogPolicy(bool Automatic = true, int Days = 7, int LimitMiB = 512)
{
    public DailyLogPolicy Normalize() => this with { Days = Math.Clamp(Days, 2, 7), LimitMiB = Math.Clamp(LimitMiB, 128, 4096) };
}
public sealed record DailyLogFile(string Path, long Bytes, DateTime Written, DateTime Created)
{
    public long DiskBytes { get; init; } = Bytes;
}
public sealed record DailyLogUnit(string Path, bool Step, DailyLogFile[] Files)
{
    internal string Kind { get; init; } = "";
    public long Bytes => Files.Sum(f => f.DiskBytes);
    public DateTime Written => Files.Max(f => f.Written);
}
public sealed record DailyLogPlan(string Root, DailyLogPolicy Policy, DateTime At, long ManagedBytes, DailyLogUnit[] Units, int Skipped)
{
    public long ReclaimableBytes => Units.Sum(u => u.Bytes);
    public int Files => Units.Sum(u => u.Files.Length);
}
public sealed record DailyLogScanProgress(int Entries, long Bytes, int Examined);
public sealed record DailyLogCleanupResult(int Files, long Bytes, int Skipped)
{
    public int CompressedFiles { get; init; }
    public bool MoreWork { get; init; }
    public DailyLogCleanupResult Add(DailyLogCleanupResult other) => new(Files + other.Files, Bytes + other.Bytes, Skipped + other.Skipped)
        { CompressedFiles = CompressedFiles + other.CompressedFiles, MoreWork = MoreWork || other.MoreWork };
}

// An explicit deletion allowlist, deliberately much narrower than diagnostic export.
// Queue/account/history/business journals are durable state, not disposable logs.
public static class DailyLogCleanup
{
    public static bool HasLegacyEquipmentLogs(string source) => Maintenance.EquipmentLogs.HasLegacy(source);
    public static Task ImportLegacyEquipmentLogsAsync(string root, string source, CancellationToken token = default)
        => Task.Run(() => Maintenance.EquipmentLogs.Import(source, root, token), token);
    static readonly HashSet<string> StepNames = new(StringComparer.Ordinal) { "before.json", "intent.json", "transport.json", "result.json" };
    // These are observations, not account, queue or consuming-operation state.
    static readonly string[] EvidenceTrees = ["live/event-journal", "live/reward-queries", "live/weekly-npc-queries", "live/log-compaction", "live/trade-quote-reads", "trade/diagnostics", "live/travel-diagnostics"];
    static readonly string[] TerminalRecordTrees = ["live/trade-closes", "live/trade-previews", "live/event-battles"];
    static readonly string[] LegacyLogTrees = ["live/events", "live/claimed"];
    static bool Digits(string value) => value.Length > 0 && value.All(char.IsAsciiDigit);
    static bool TerminalRecord(string path)
    {
        var peek = DailyBusinessHeader.PeekCompactionState(path);
        return peek.Valid && peek.State is "completed" or "cancelled";
    }
    static bool TerminalQueueResult(string folder)
    {
        string result = Path.Combine(folder, "result.json");
        if (!File.Exists(result)) return false;
        var peek = DailyBusinessHeader.PeekCompactionState(result);
        return peek.Valid && peek.State is "completed" or "stopped" or "cancelled" or "failed" or "partial";
    }
    static bool InactiveWorkflow(string folder)
    {
        string result = Path.Combine(folder, "result.json");
        if (!File.Exists(result)) return true;
        var peek = DailyBusinessHeader.PeekCompactionState(result);
        return peek.Valid && peek.State != "running";
    }
    static bool ExpirableTradeExecution(string folder, DateTime written, DateTime now)
    {
        string exec = Path.Combine(folder, "execution.json");
        if (!File.Exists(exec)) return written < now.AddDays(-14);
        var peek = DailyBusinessHeader.PeekCompactionState(exec);
        if (!peek.Valid) return false;
        return peek.State == "completed" || written < now.AddDays(-30) && peek.State is not ("running" or "prepared");
    }
    static bool AgedSummaryTalent(string path)
    {
        var peek = DailyBusinessHeader.PeekCompactionState(path);
        return peek.Valid && peek.DiagnosticStorage == "summary-v1";
    }
    static bool AgedSettledBusiness(string root, string path)
    {
        string tree = Path.GetFileName(Path.GetDirectoryName(path) ?? "");
        if (tree is not ("business" or "managed-business")) return false;
        string id = Path.GetFileNameWithoutExtension(path);
        if (!Id(id)) return false;
        // Never remove one side of a duplicate/conflicting record pair.
        string peer = Path.Combine(root, "live", tree == "business" ? "managed-business" : "business", id + ".json");
        if (File.Exists(peer)) return false;
        var peek = DailyBusinessHeader.PeekCompactionState(path);
        if (!peek.Valid || peek.DiagnosticStorage != "summary-v1"
            || peek.State is not ("completed" or "rejected" or "server_rejected" or "superseded"))
            return false;
        var record = DailyJson.TryRead<System.Text.Json.Nodes.JsonObject>(path);
        return record != null
            && string.Equals(DailyLogEvidence.Text(record["id"]), id, StringComparison.Ordinal)
            && !DailyManagedBusiness.Pending(record);
    }
    static bool LegacyReceiptSettled(string root, string path)
    {
        string id = Path.GetFileNameWithoutExtension(path);
        if (!Id(id)) return false;
        var value = DailyJson.TryRead<System.Text.Json.Nodes.JsonObject>(path);
        if (value == null || value["Command"] is not System.Text.Json.Nodes.JsonObject command) return false;
        return string.Equals(DailyLogEvidence.Text(command["Id"]), id, StringComparison.Ordinal)
            && DailyLogEvidence.Text(value["State"]) is "observed_after_dispatch" or "rejected" or "detached"
            && DailyLogEvidence.BusinessResolved(root, command);
    }
    static bool TerminalManagedGuild(string path)
    {
        string id = Path.GetFileNameWithoutExtension(path);
        if (!Id(id)) return false;
        var row = DailyJson.TryRead<System.Text.Json.Nodes.JsonObject>(path);
        return row != null
            && row["schema"] is System.Text.Json.Nodes.JsonValue s && s.TryGetValue<int>(out int schema) && schema == 1
            && string.Equals(DailyLogEvidence.Text(row["id"]), id, StringComparison.Ordinal)
            && DailyLogEvidence.Text(row["entry_status"]) is "confirmed" or "rejected" or "superseded" or "none";
    }
    static HashSet<string> NewestIdChildNames(string parent, int keepCount)
    {
        var keep = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        if (!Directory.Exists(parent)) return keep;
        try
        {
            foreach (var dir in new DirectoryInfo(parent).EnumerateDirectories()
                .Where(d => Id(d.Name) && (d.Attributes & FileAttributes.ReparsePoint) == 0)
                .OrderByDescending(FolderWritten)
                .ThenByDescending(d => d.Name, StringComparer.Ordinal)
                .Take(keepCount))
                keep.Add(dir.Name);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        return keep;
    }
    static HashSet<string> ProtectedQueueIds(string root)
    {
        var keep = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        string queuesDir = Path.GetFullPath(Path.Combine(root, "live", "queues"));
        void ProtectPointer(string pointerPath)
        {
            if (!File.Exists(pointerPath) || !Safe(root, pointerPath)) return;
            try
            {
                using var doc = DailyJson.TryRead<JsonDocument>(pointerPath);
                if (doc?.RootElement.ValueKind != JsonValueKind.Object) return;
                if (!doc.RootElement.TryGetProperty("record", out var rec) || rec.ValueKind != JsonValueKind.String) return;
                string? target = rec.GetString();
                if (string.IsNullOrWhiteSpace(target)) return;
                string full = Path.GetFullPath(target);
                if (!full.StartsWith(queuesDir + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) return;
                string id = Path.GetFileName(Path.GetDirectoryName(full) ?? "");
                if (Id(id)) keep.Add(id);
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or ArgumentException) { }
        }
        ProtectPointer(Path.Combine(root, "queue-ui.json"));
        string historyDir = Path.Combine(root, "queue-history");
        if (Directory.Exists(historyDir) && Safe(root, historyDir))
        {
            try
            {
                foreach (string file in Directory.EnumerateFiles(historyDir, "*.json"))
                    ProtectPointer(file);
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }
        if (Directory.Exists(queuesDir) && Safe(root, queuesDir))
        {
            try
            {
                DateTime QueueWritten(DirectoryInfo d)
                {
                    string res = Path.Combine(d.FullName, "result.json");
                    return File.Exists(res) ? File.GetLastWriteTimeUtc(res) : d.LastWriteTimeUtc;
                }
                foreach (var dir in new DirectoryInfo(queuesDir).EnumerateDirectories()
                    .Where(d => Id(d.Name) && (d.Attributes & FileAttributes.ReparsePoint) == 0)
                    .OrderByDescending(QueueWritten).Take(2))
                    keep.Add(dir.Name);
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }
        return keep;
    }
    static DateTime FolderWritten(DirectoryInfo dir)
    {
        try
        {
            DateTime latest = DateTime.MinValue;
            foreach (var file in dir.EnumerateFiles())
                if (file.LastWriteTimeUtc > latest) latest = file.LastWriteTimeUtc;
            return latest > DateTime.MinValue ? latest : dir.LastWriteTimeUtc;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { return dir.LastWriteTimeUtc; }
    }
    static HashSet<string> NewestNumericChildNames(string parent, int keepCount)
    {
        var keep = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        if (!Directory.Exists(parent)) return keep;
        try
        {
            foreach (var dir in new DirectoryInfo(parent).EnumerateDirectories()
                .Where(d => Digits(d.Name) && (d.Attributes & FileAttributes.ReparsePoint) == 0)
                .OrderByDescending(FolderWritten)
                .ThenByDescending(d => d.Name.Length)
                .ThenByDescending(d => d.Name, StringComparer.Ordinal)
                .Take(keepCount))
                keep.Add(dir.Name);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        return keep;
    }
    static bool EventJournalFile(string root, string path)
    {
        string relative = Path.GetRelativePath(root, path).Replace('\\', '/');
        return relative.StartsWith("live/event-journal/", StringComparison.Ordinal)
            && Path.GetExtension(path).ToLowerInvariant() is ".json" or ".jsonl";
    }
    public static DailyLogPolicy Load(string root) => (DailyJson.TryRead<DailyLogPolicy>(Path.Combine(root, "log-retention.json")) ?? new()).Normalize();
    public static void Save(string root, DailyLogPolicy policy) => DailyJson.Write(Path.Combine(root, "log-retention.json"), policy.Normalize());
    static bool Id(string value) => value.Length == 32 && value.All(char.IsAsciiHexDigit);
    static bool Safe(string root, string path)
    {
        root = Path.GetFullPath(root); path = Path.GetFullPath(path);
        if (!path.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) return false;
        for (string? p = path; p != null; p = Path.GetDirectoryName(p))
        {
            if ((File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0) return false;
        }
        return true;
    }
    static DailyLogFile Stamp(FileInfo f, bool refresh = true) { if(refresh) f.Refresh(); return new(f.FullName, f.Length, f.LastWriteTimeUtc, f.CreationTimeUtc) { DiskBytes = DailyStorageCompression.StoredBytes(f.FullName, f.Length, f.Attributes) }; }
    sealed record CommandHeader(string? Id, string? Reason);
    sealed record ResultHeader(string? id, string? state, string? engine, string? diagnostic_storage);
    sealed record BusinessHeader(string? id, string? state);
    static T? Read<T>(string path, long maximum = 16 * 1024 * 1024)
    {
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (stream.Length > maximum) throw new InvalidDataException("Record too large for automatic cleanup");
        // Only materialize cleanup metadata. Historical results can contain large UI
        // snapshots that are irrelevant to eligibility and must not become DOM trees.
        return JsonSerializer.Deserialize<T>(stream);
    }
    static bool CompletedStep(string root, string folder, Dictionary<string,bool>? businessStates = null, bool inspectedFolder = false)
    {
        string id = Path.GetFileName(folder);
        if (!Id(id)) return false;
        string intent = Path.Combine(folder,"intent.json"), result = Path.Combine(folder,"result.json");
        if (!File.Exists(intent) || !File.Exists(result) || (!inspectedFolder && !Safe(root,folder))
            || (File.GetAttributes(intent)&FileAttributes.ReparsePoint)!=0 || (File.GetAttributes(result)&FileAttributes.ReparsePoint)!=0) return false;
        var command = Read<CommandHeader>(intent, 128 * 1024);
        if (command?.Id != id) return false;
        var final = Read<ResultHeader>(result);
        bool successful = final?.state == "observed_expected_ui"
            || final?.state == "dispatched_only" && final.diagnostic_storage == "summary-v1";
        if (!successful || final?.id != id || final.engine != "dotnet-driver-v1") return false;
        // UI visibility is not proof of a transaction. Keep its command until the
        // owning business record itself confirms completion. Unknown formats stay.
        string reason = command.Reason ?? "";
        if (reason.Contains("business:",StringComparison.Ordinal))
        {
            int start = reason.IndexOf("business:",StringComparison.Ordinal) + 9;
            string business = reason[start..].Split('|')[0];
            if (!Id(business)) return false;
            if(businessStates?.TryGetValue(business,out bool prior)==true)return prior;
            bool Resolved()
            {
                bool found=false;
                foreach (var tree in new[]{"business","managed-business"})
                {
                    string path = Path.Combine(root,"live",tree,business+".json");
                    if (!File.Exists(path)) continue;
                    if (!Safe(root,path)) return false;
                    var record = Read<BusinessHeader>(path);
                    if (record?.id != business || record.state is not ("completed" or "rejected" or "server_rejected" or "superseded")) return false;
                    found = true;
                }
                return found;
            }
            bool resolved=Resolved();if(businessStates!=null)businessStates[business]=resolved;
            return resolved;
        }
        return true;
    }
    static bool LogName(string name) => name.EndsWith(".log",StringComparison.OrdinalIgnoreCase) || name.EndsWith(".jsonl",StringComparison.OrdinalIgnoreCase)
        || Enumerable.Range(1,4).Any(n => name.EndsWith(".jsonl."+n,StringComparison.OrdinalIgnoreCase) || name.EndsWith(".log."+n,StringComparison.OrdinalIgnoreCase))
        || name.EndsWith(".log.previous",StringComparison.OrdinalIgnoreCase);
    static IEnumerable<FileInfo> Logs(string root, string folder, int depth, CancellationToken token)
    {
        if (!Directory.Exists(folder)) yield break;
        var pending = new Stack<(string Path,int Depth)>(); pending.Push((folder,depth));
        while(pending.TryPop(out var entry))
        {
            token.ThrowIfCancellationRequested();
            FileSystemInfo[] items;
            try { items = new DirectoryInfo(entry.Path).GetFileSystemInfos(); } catch(IOException) { continue; } catch(UnauthorizedAccessException) { continue; }
            foreach(var item in items)
            {
                token.ThrowIfCancellationRequested();
                if((item.Attributes & FileAttributes.ReparsePoint)!=0) continue;
                // Scan only: the root was checked and every traversed directory rejects links.
                // Apply revalidates every ancestor and file immediately before deletion.
                if(item is FileInfo file && (LogName(file.Name) || DiagnosticJson(root,file.FullName))) yield return file;
                else if(item is DirectoryInfo dir && entry.Depth>0) pending.Push((dir.FullName,entry.Depth-1));
            }
        }
    }
    static bool DiagnosticJson(string root, string path)
    {
        string relative = Path.GetRelativePath(root, path).Replace('\\', '/');
        if (relative.StartsWith("tools/fishing/diagnostics/", StringComparison.Ordinal) || relative.StartsWith("tools/territory/diagnostics/", StringComparison.Ordinal) || relative.StartsWith("tools/sichuan/diagnostics/", StringComparison.Ordinal) || relative.StartsWith("tools/secret-vision/diagnostics/", StringComparison.Ordinal)) return Path.GetExtension(path) is ".json" or ".png";
        return Path.GetExtension(path).Equals(".json", StringComparison.OrdinalIgnoreCase)
            && new[] { "suite/diagnostics/", "live/diagnostics/" }.Concat(EvidenceTrees.Select(t => t + "/")).Any(p => relative.StartsWith(p, StringComparison.Ordinal));
    }
    /// <summary>Display classification only: a log or diagnostic snapshot in a tree this cleanup manages.</summary>
    internal static bool Managed(string root, string path)
    {
        string relative = Path.GetRelativePath(root, path).Replace(Path.DirectorySeparatorChar, '/');
        if (relative.StartsWith("../", StringComparison.Ordinal)) return false;
        if (!relative.Contains('/')) return LogName(Path.GetFileName(path));
        if (Path.GetExtension(path).Equals(".json", StringComparison.OrdinalIgnoreCase)
            && new[] { "live/events/", "live/claimed/", "live/workflows/", "live/queue-bootstrap/" }.Any(p => relative.StartsWith(p, StringComparison.Ordinal)))
            return true;
        return DiagnosticJson(root, path) || LogName(Path.GetFileName(path)) && new[] { "suite/diagnostics/", "live/diagnostics/", "live/field-talents/", "tools/", "parallel-workers/" }
            .Concat(EvidenceTrees.Select(t => t + "/")).Any(p => relative.StartsWith(p, StringComparison.Ordinal));
    }
    public static Task<DailyLogPlan> ScanAsync(string root, DailyLogPolicy policy, CancellationToken token = default, IProgress<DailyLogScanProgress>? progress = null) => Task.Run(()=>Scan(root,policy,DateTime.UtcNow,token,progress),token);
    public static DailyLogPlan Scan(string root, DailyLogPolicy policy, DateTime now, CancellationToken token = default, IProgress<DailyLogScanProgress>? progress = null)
    {
        root=DailyStoragePath.ResolveRoot(root);DailyCacheStorage.NoLinks(root);policy=policy.Normalize();long total=0;int skipped=0;
        var candidates=new List<DailyLogUnit>();int entriesCount=0,examined=0;
        void Report(){progress?.Report(new(entriesCount,total,examined));}
        // Never include caches, account stores, exported ZIPs or active/pending transaction evidence.
        foreach(var (tree,depth) in new[]{("",0),("suite/diagnostics",1),("live/diagnostics",1),("live/steps",0),("live/field-talents",0),("tools",5),("parallel-workers",2)}.Concat(EvidenceTrees.Select(t => (t,0))))
        {
            string folder=Path.Combine(root,tree);
            if(!Directory.Exists(folder) || tree.Length>0 && !Safe(root,folder)) continue;
            foreach(var file in Logs(root,folder,depth,token))
            {
                try { var stamp=Stamp(file);total+=stamp.DiskBytes;if(stamp.Written<now.AddDays(-2)) candidates.Add(new(file.FullName,false,[stamp])); }
                catch(IOException){skipped++;}catch(UnauthorizedAccessException){skipped++;}
            }
        }
        string steps=Path.Combine(root,"live","steps");
        if(Directory.Exists(steps) && Safe(root,steps)) foreach(var folder in new DirectoryInfo(steps).EnumerateDirectories())
        {
            token.ThrowIfCancellationRequested();
            try {
                if(!Id(folder.Name)||(folder.Attributes & FileAttributes.ReparsePoint)!=0)continue;
                var entries=folder.GetFileSystemInfos();
                var files=entries.OfType<FileInfo>().ToArray();
                if(entries.Length!=files.Length || files.Length==0 || files.Any(f=>!StepNames.Contains(f.Name)||(f.Attributes & FileAttributes.ReparsePoint)!=0)) {skipped++;continue;}
                var unit=new DailyLogUnit(folder.FullName,true,files.Select(f=>Stamp(f,false)).ToArray());total+=unit.Bytes;entriesCount+=files.Length;if(entriesCount%500<files.Length)Report();
                if(unit.Written<now.AddDays(-2))candidates.Add(unit);
            }catch(IOException){skipped++;}catch(UnauthorizedAccessException){skipped++;}
        }
        Report();var selected=new List<DailyLogUnit>();long remaining=total;
        var businessStates=new Dictionary<string,bool>(StringComparer.Ordinal);
        DateTime policyCutoff = now.AddDays(-policy.Days);
        foreach(var unit in candidates.OrderBy(u=>u.Written))
        {
            token.ThrowIfCancellationRequested();
            if(unit.Written>=policyCutoff && remaining <= policy.LimitMiB*1024L*1024)continue;
            // High-volume event-journal files participate in capacity trimming beyond 48h,
            // while small diagnostic snapshots remain protected until policy.Days.
            if(!unit.Step && DiagnosticJson(root,unit.Path) && !EventJournalFile(root,unit.Path) && unit.Written>=policyCutoff)continue;
            if(++examined%100==0)Report();
            try { if(unit.Step && unit.Written>=policyCutoff && !CompletedStep(root,unit.Path,businessStates,true)){skipped++;continue;} }
            catch(Exception e) when(e is IOException or UnauthorizedAccessException or JsonException){skipped++;continue;}
            selected.Add(unit);remaining-=unit.Bytes;
        }
        // Historical operational records that are strictly past retention and verified terminal/unreferenced.
        // These never eat into the LimitMiB log budget or delete active/pending recovery data.
        void ScanDirUnit(DirectoryInfo folder, string kind, DateTime cutoff, bool allowDocs, Func<string, DateTime, bool> eligible, bool countAsLog)
        {
            token.ThrowIfCancellationRequested();
            try
            {
                if ((folder.Attributes & FileAttributes.ReparsePoint) != 0) return;
                var entries = folder.GetFileSystemInfos();
                var files = entries.OfType<FileInfo>().ToArray();
                if (entries.Length != files.Length || files.Length == 0) return;
                if (files.Any(f => (f.Attributes & FileAttributes.ReparsePoint) != 0
                    || !(f.Extension.Equals(".json", StringComparison.OrdinalIgnoreCase)
                        || allowDocs && (f.Extension.Equals(".txt", StringComparison.OrdinalIgnoreCase) || f.Extension.Equals(".md", StringComparison.OrdinalIgnoreCase)))))
                    return;
                var unit = new DailyLogUnit(folder.FullName, false, files.Select(f => Stamp(f, false)).ToArray()) { Kind = kind };
                if (countAsLog) total += unit.Bytes;
                if (unit.Written >= cutoff || unit.Written >= now.AddDays(-2)) return;
                if (eligible(folder.FullName, unit.Written)) selected.Add(unit);
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { skipped++; }
        }
        foreach (string tree in TerminalRecordTrees)
        {
            string folder = Path.GetFullPath(Path.Combine(root, tree));
            if (!Directory.Exists(folder) || !Safe(root, folder)) continue;
            foreach (var file in new DirectoryInfo(folder).EnumerateFiles("*.json"))
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    if ((file.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                    var stamp = Stamp(file, false);
                    if (stamp.Written < policyCutoff && stamp.Written < now.AddDays(-2) && TerminalRecord(file.FullName))
                        selected.Add(new(file.FullName, false, [stamp]) { Kind = "terminal-record" });
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { skipped++; }
            }
        }
        foreach (string tree in new[] { "live/workflows", "live/queue-bootstrap" })
        {
            string folder = Path.GetFullPath(Path.Combine(root, tree));
            if (!Directory.Exists(folder) || !Safe(root, folder)) continue;
            string kind = tree == "live/workflows" ? "workflow" : "queue-bootstrap";
            foreach (var sub in new DirectoryInfo(folder).EnumerateDirectories())
                if (Id(sub.Name)) ScanDirUnit(sub, kind, policyCutoff, allowDocs: false,
                    (p, _) => kind == "queue-bootstrap" || InactiveWorkflow(p), countAsLog: true);
        }
        string queuesDir = Path.Combine(root, "live", "queues");
        if (Directory.Exists(queuesDir) && Safe(root, queuesDir))
        {
            var protectedQueues = ProtectedQueueIds(root);
            foreach (var sub in new DirectoryInfo(queuesDir).EnumerateDirectories())
                if (Id(sub.Name) && !protectedQueues.Contains(sub.Name))
                    ScanDirUnit(sub, "queue", policyCutoff, allowDocs: false, (p, _) => TerminalQueueResult(p), countAsLog: false);
        }
        DateTime collectionCutoff = now.AddDays(-Math.Max(policy.Days, 21));
        string collectionDir = Path.Combine(root, "live", "server-collection");
        if (Directory.Exists(collectionDir) && Safe(root, collectionDir))
        {
            foreach (var accountDir in new DirectoryInfo(collectionDir).EnumerateDirectories())
            {
                token.ThrowIfCancellationRequested();
                if (!DailyProfiles.ValidKey(accountDir.Name) || (accountDir.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                var keepWeeks = NewestNumericChildNames(accountDir.FullName, 1);
                foreach (var weekDir in accountDir.EnumerateDirectories())
                    if (Digits(weekDir.Name) && !keepWeeks.Contains(weekDir.Name))
                        ScanDirUnit(weekDir, "server-collection", collectionCutoff, allowDocs: false, (_, _) => true, countAsLog: false);
            }
        }
        string tradeExecDir = Path.Combine(root, "trade", "executions");
        if (Directory.Exists(tradeExecDir) && Safe(root, tradeExecDir))
        {
            foreach (var accountDir in new DirectoryInfo(tradeExecDir).EnumerateDirectories())
            {
                token.ThrowIfCancellationRequested();
                if (!DailyProfiles.ValidKey(accountDir.Name) || (accountDir.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                var keepCycles = NewestNumericChildNames(accountDir.FullName, 2);
                foreach (var cycleDir in accountDir.EnumerateDirectories())
                    if (Digits(cycleDir.Name) && !keepCycles.Contains(cycleDir.Name))
                        ScanDirUnit(cycleDir, "trade-execution", policyCutoff, allowDocs: true, (p, w) => ExpirableTradeExecution(p, w, now), countAsLog: false);
            }
        }
        DateTime legacyCutoff = now.AddDays(-Math.Max(policy.Days, 14));
        foreach (string tree in LegacyLogTrees)
        {
            string folder = Path.GetFullPath(Path.Combine(root, tree));
            if (!Directory.Exists(folder) || !Safe(root, folder)) continue;
            foreach (var file in new DirectoryInfo(folder).EnumerateFiles("*.json"))
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    if ((file.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                    var stamp = Stamp(file, false);
                    total += stamp.DiskBytes;
                    if (stamp.Written < legacyCutoff && stamp.Written < now.AddDays(-2))
                        selected.Add(new(file.FullName, false, [stamp]) { Kind = "legacy-tree" });
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException) { skipped++; }
            }
        }
        DateTime agedTalentCutoff = now.AddDays(-Math.Max(policy.Days, 30));
        string talentDir = Path.Combine(root, "live", "field-talents");
        if (Directory.Exists(talentDir) && Safe(root, talentDir))
        {
            foreach (var file in new DirectoryInfo(talentDir).EnumerateFiles("*.json"))
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    if ((file.Attributes & FileAttributes.ReparsePoint) != 0 || !Id(Path.GetFileNameWithoutExtension(file.Name))) continue;
                    var stamp = Stamp(file, false);
                    if (stamp.Written < agedTalentCutoff && stamp.Written < now.AddDays(-2) && AgedSummaryTalent(file.FullName))
                        selected.Add(new(file.FullName, false, [stamp]) { Kind = "aged-talent" });
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { skipped++; }
            }
        }
        // Legacy disk receipts predating the pipe mailbox, once owning business records are resolved.
        DateTime receiptCutoff = now.AddDays(-Math.Max(policy.Days, 14));
        string receiptsDir = Path.Combine(root, "live", "receipts");
        if (Directory.Exists(receiptsDir) && Safe(root, receiptsDir))
        {
            foreach (var file in new DirectoryInfo(receiptsDir).EnumerateFiles("*.json"))
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    if ((file.Attributes & FileAttributes.ReparsePoint) != 0 || !Id(Path.GetFileNameWithoutExtension(file.Name))) continue;
                    var stamp = Stamp(file, false);
                    if (stamp.Written < receiptCutoff && stamp.Written < now.AddDays(-2) && LegacyReceiptSettled(root, file.FullName))
                        selected.Add(new(file.FullName, false, [stamp]) { Kind = "aged-receipt" });
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { skipped++; }
            }
        }
        // Settled, non-pending business records well past weekly resets (21d+) and already compacted to summary-v1.
        DateTime agedBusinessCutoff = now.AddDays(-Math.Max(policy.Days, 21));
        foreach (string tree in new[] { "business", "managed-business" })
        {
            string bizDir = Path.Combine(root, "live", tree);
            if (!Directory.Exists(bizDir) || !Safe(root, bizDir)) continue;
            foreach (var file in new DirectoryInfo(bizDir).EnumerateFiles("*.json"))
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    if ((file.Attributes & FileAttributes.ReparsePoint) != 0 || !Id(Path.GetFileNameWithoutExtension(file.Name))) continue;
                    var stamp = Stamp(file, false);
                    if (stamp.Written < agedBusinessCutoff && stamp.Written < now.AddDays(-2) && AgedSettledBusiness(root, file.FullName))
                        selected.Add(new(file.FullName, false, [stamp]) { Kind = "aged-business" });
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { skipped++; }
            }
        }
        // Historical equipment planning snapshots (keep newest 2 plans, expire older after 14d).
        DateTime equipPlanCutoff = now.AddDays(-Math.Max(policy.Days, 14));
        string equipPlansDir = Path.Combine(root, "live", "equipment-plans");
        if (Directory.Exists(equipPlansDir) && Safe(root, equipPlansDir))
        {
            var keepPlans = NewestIdChildNames(equipPlansDir, 2);
            foreach (var sub in new DirectoryInfo(equipPlansDir).EnumerateDirectories())
                if (Id(sub.Name) && !keepPlans.Contains(sub.Name))
                    ScanDirUnit(sub, "equipment-plan", equipPlanCutoff, allowDocs: false, (_, _) => true, countAsLog: false);
        }
        // Historical tactics records older than 21d.
        DateTime tacticsCutoff = now.AddDays(-Math.Max(policy.Days, 21));
        string tacticsDir = Path.Combine(root, "live", "tactics");
        if (Directory.Exists(tacticsDir) && Safe(root, tacticsDir))
        {
            foreach (var file in new DirectoryInfo(tacticsDir).EnumerateFiles("*.json"))
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    if ((file.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                    var stamp = Stamp(file, false);
                    if (stamp.Written < tacticsCutoff && stamp.Written < now.AddDays(-2))
                        selected.Add(new(file.FullName, false, [stamp]) { Kind = "tactics-record" });
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException) { skipped++; }
            }
        }
        // Terminal managed-guild entry records older than 14d (never touch prepared/dispatching/unknown).
        DateTime guildCutoff = now.AddDays(-Math.Max(policy.Days, 14));
        string guildDir = Path.Combine(root, "live", "managed-guild");
        if (Directory.Exists(guildDir) && Safe(root, guildDir))
        {
            foreach (var file in new DirectoryInfo(guildDir).EnumerateFiles("*.json"))
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    if ((file.Attributes & FileAttributes.ReparsePoint) != 0 || !Id(Path.GetFileNameWithoutExtension(file.Name))) continue;
                    var stamp = Stamp(file, false);
                    if (stamp.Written < guildCutoff && stamp.Written < now.AddDays(-2) && TerminalManagedGuild(file.FullName))
                        selected.Add(new(file.FullName, false, [stamp]) { Kind = "managed-guild" });
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { skipped++; }
            }
        }
        // Diagnostic-only mainline network snapshots older than policy.Days.
        string mainlineDir = Path.Combine(root, "live", "mainline");
        if (Directory.Exists(mainlineDir) && Safe(root, mainlineDir))
        {
            foreach (var accountDir in new DirectoryInfo(mainlineDir).EnumerateDirectories())
            {
                token.ThrowIfCancellationRequested();
                if (!DailyProfiles.ValidKey(accountDir.Name) || (accountDir.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                foreach (var file in accountDir.EnumerateFiles("network-*.json"))
                {
                    token.ThrowIfCancellationRequested();
                    try
                    {
                        if ((file.Attributes & FileAttributes.ReparsePoint) != 0) continue;
                        var stamp = Stamp(file, false);
                        if (stamp.Written < policyCutoff && stamp.Written < now.AddDays(-2))
                            selected.Add(new(file.FullName, false, [stamp]) { Kind = "mainline-snapshot" });
                    }
                    catch (Exception e) when (e is IOException or UnauthorizedAccessException) { skipped++; }
                }
            }
        }
        Report();return new(root,policy,DateTime.UtcNow,total,selected.ToArray(),skipped);
    }
    static bool AllowedUnit(string root, DailyLogUnit unit)
    {
        if(unit.Files.Length==0)return false;
        if(unit.Step)return Path.GetDirectoryName(unit.Path)==Path.Combine(root,"live","steps") && Id(Path.GetFileName(unit.Path))
            && unit.Files.All(f=>Path.GetDirectoryName(f.Path)==unit.Path && StepNames.Contains(Path.GetFileName(f.Path)));
        string relative=Path.GetRelativePath(root,unit.Path).Replace(Path.DirectorySeparatorChar,'/');
        if (relative.StartsWith("../", StringComparison.Ordinal)) return false;
        if (unit.Kind == "terminal-record")
            return unit.Files.Length == 1 && unit.Path == unit.Files[0].Path
                && Path.GetExtension(unit.Path).Equals(".json", StringComparison.OrdinalIgnoreCase)
                && TerminalRecordTrees.Any(t => string.Equals(Path.GetDirectoryName(unit.Path), Path.GetFullPath(Path.Combine(root, t)), StringComparison.OrdinalIgnoreCase));
        if (unit.Kind is "workflow" or "queue-bootstrap" or "queue" or "equipment-plan")
        {
            string expectedParent = unit.Kind switch
            {
                "workflow" => Path.Combine(root, "live", "workflows"),
                "queue-bootstrap" => Path.Combine(root, "live", "queue-bootstrap"),
                "equipment-plan" => Path.Combine(root, "live", "equipment-plans"),
                _ => Path.Combine(root, "live", "queues")
            };
            return string.Equals(Path.GetDirectoryName(unit.Path), expectedParent, StringComparison.OrdinalIgnoreCase)
                && Id(Path.GetFileName(unit.Path))
                && unit.Files.All(f => string.Equals(Path.GetDirectoryName(f.Path), unit.Path, StringComparison.OrdinalIgnoreCase) && Path.GetExtension(f.Path).Equals(".json", StringComparison.OrdinalIgnoreCase));
        }
        if (unit.Kind is "server-collection" or "trade-execution")
        {
            string expectedGrandparent = unit.Kind == "server-collection" ? Path.Combine(root, "live", "server-collection") : Path.Combine(root, "trade", "executions");
            string? accountDir = Path.GetDirectoryName(unit.Path);
            bool allowDocs = unit.Kind == "trade-execution";
            return accountDir != null
                && string.Equals(Path.GetDirectoryName(accountDir), expectedGrandparent, StringComparison.OrdinalIgnoreCase)
                && DailyProfiles.ValidKey(Path.GetFileName(accountDir))
                && Digits(Path.GetFileName(unit.Path))
                && unit.Files.All(f => string.Equals(Path.GetDirectoryName(f.Path), unit.Path, StringComparison.OrdinalIgnoreCase)
                    && (Path.GetExtension(f.Path).Equals(".json", StringComparison.OrdinalIgnoreCase)
                        || allowDocs && (Path.GetExtension(f.Path).Equals(".txt", StringComparison.OrdinalIgnoreCase) || Path.GetExtension(f.Path).Equals(".md", StringComparison.OrdinalIgnoreCase))));
        }
        if (unit.Kind == "legacy-tree")
            return unit.Files.Length == 1 && unit.Path == unit.Files[0].Path
                && Path.GetExtension(unit.Path).Equals(".json", StringComparison.OrdinalIgnoreCase)
                && LegacyLogTrees.Any(t => string.Equals(Path.GetDirectoryName(unit.Path), Path.GetFullPath(Path.Combine(root, t)), StringComparison.OrdinalIgnoreCase));
        if (unit.Kind == "aged-talent")
            return unit.Files.Length == 1 && unit.Path == unit.Files[0].Path
                && Path.GetExtension(unit.Path).Equals(".json", StringComparison.OrdinalIgnoreCase)
                && Id(Path.GetFileNameWithoutExtension(unit.Path))
                && string.Equals(Path.GetDirectoryName(unit.Path), Path.Combine(root, "live", "field-talents"), StringComparison.OrdinalIgnoreCase);
        if (unit.Kind == "aged-receipt")
            return unit.Files.Length == 1 && unit.Path == unit.Files[0].Path
                && Path.GetExtension(unit.Path).Equals(".json", StringComparison.OrdinalIgnoreCase)
                && Id(Path.GetFileNameWithoutExtension(unit.Path))
                && string.Equals(Path.GetDirectoryName(unit.Path), Path.Combine(root, "live", "receipts"), StringComparison.OrdinalIgnoreCase);
        if (unit.Kind == "aged-business")
            return unit.Files.Length == 1 && unit.Path == unit.Files[0].Path
                && Path.GetExtension(unit.Path).Equals(".json", StringComparison.OrdinalIgnoreCase)
                && Id(Path.GetFileNameWithoutExtension(unit.Path))
                && (string.Equals(Path.GetDirectoryName(unit.Path), Path.Combine(root, "live", "business"), StringComparison.OrdinalIgnoreCase)
                    || string.Equals(Path.GetDirectoryName(unit.Path), Path.Combine(root, "live", "managed-business"), StringComparison.OrdinalIgnoreCase));
        if (unit.Kind == "tactics-record")
            return unit.Files.Length == 1 && unit.Path == unit.Files[0].Path
                && Path.GetExtension(unit.Path).Equals(".json", StringComparison.OrdinalIgnoreCase)
                && string.Equals(Path.GetDirectoryName(unit.Path), Path.Combine(root, "live", "tactics"), StringComparison.OrdinalIgnoreCase);
        if (unit.Kind == "managed-guild")
            return unit.Files.Length == 1 && unit.Path == unit.Files[0].Path
                && Path.GetExtension(unit.Path).Equals(".json", StringComparison.OrdinalIgnoreCase)
                && Id(Path.GetFileNameWithoutExtension(unit.Path))
                && string.Equals(Path.GetDirectoryName(unit.Path), Path.Combine(root, "live", "managed-guild"), StringComparison.OrdinalIgnoreCase);
        if (unit.Kind == "mainline-snapshot")
        {
            string? accountDir = Path.GetDirectoryName(unit.Path);
            string fileName = Path.GetFileName(unit.Path);
            return unit.Files.Length == 1 && unit.Path == unit.Files[0].Path
                && accountDir != null
                && string.Equals(Path.GetDirectoryName(accountDir), Path.Combine(root, "live", "mainline"), StringComparison.OrdinalIgnoreCase)
                && DailyProfiles.ValidKey(Path.GetFileName(accountDir))
                && fileName.StartsWith("network-", StringComparison.OrdinalIgnoreCase)
                && fileName.EndsWith(".json", StringComparison.OrdinalIgnoreCase);
        }
        if(unit.Files.Length!=1 || unit.Path!=unit.Files[0].Path || !(LogName(Path.GetFileName(unit.Path)) || DiagnosticJson(root,unit.Path)))return false;
        return !relative.Contains('/') || new[]{"suite/diagnostics/","live/diagnostics/","live/steps/","live/field-talents/","tools/","parallel-workers/"}.Concat(EvidenceTrees.Select(t=>t+"/")).Any(prefix=>relative.StartsWith(prefix,StringComparison.Ordinal));
    }
    public static Task<DailyLogCleanupResult> ApplyAsync(DailyLogPlan plan, CancellationToken token = default) => Task.Run(()=>Apply(plan,token),token);
    public static DailyLogCleanupResult Apply(DailyLogPlan plan, CancellationToken token = default)
    {
        // Only a freshly scanned plan may be applied. Recheck each whole step before
        // touching it, including the owning transaction and all file timestamps.
        if(DateTime.UtcNow-plan.At>TimeSpan.FromMinutes(30))throw new InvalidOperationException("logs.rescan");
        int deleted=0,skipped=plan.Skipped;long bytes=0;
        var policy = plan.Policy.Normalize();
        HashSet<string>? protectedQueues = null;
        HashSet<string>? keepEquipPlans = null;
        var keepWeeksCache = new Dictionary<string, HashSet<string>>(StringComparer.OrdinalIgnoreCase);
        var keepCyclesCache = new Dictionary<string, HashSet<string>>(StringComparer.OrdinalIgnoreCase);
        foreach(var unit in plan.Units)
        {
            token.ThrowIfCancellationRequested();
            try {
                DateTime now = DateTime.UtcNow;
                if(!AllowedUnit(plan.Root,unit) || unit.Written>=now.AddDays(-2) || unit.Files.Any(f=>!Safe(plan.Root,f.Path)||Stamp(new FileInfo(f.Path))!=f)) {skipped++;continue;}
                bool expired = unit.Written < now.AddDays(-policy.Days);
                if(unit.Step && ((!expired && !CompletedStep(plan.Root,unit.Path))||Directory.GetFileSystemEntries(unit.Path).Length!=unit.Files.Length)){skipped++;continue;}
                bool dirUnit = unit.Step || unit.Kind is "queue" or "workflow" or "queue-bootstrap" or "equipment-plan" or "server-collection" or "trade-execution";
                if (!unit.Step && unit.Kind.Length > 0)
                {
                    if (!expired) { skipped++; continue; }
                    if (dirUnit && (!Safe(plan.Root, unit.Path) || Directory.GetFileSystemEntries(unit.Path).Length != unit.Files.Length)) { skipped++; continue; }
                    if (unit.Kind == "terminal-record" && !TerminalRecord(unit.Path)) { skipped++; continue; }
                    if (unit.Kind == "workflow" && !InactiveWorkflow(unit.Path)) { skipped++; continue; }
                    if (unit.Kind == "queue")
                    {
                        protectedQueues ??= ProtectedQueueIds(plan.Root);
                        if (protectedQueues.Contains(Path.GetFileName(unit.Path)) || !TerminalQueueResult(unit.Path)) { skipped++; continue; }
                    }
                    if (unit.Kind == "equipment-plan")
                    {
                        keepEquipPlans ??= NewestIdChildNames(Path.Combine(plan.Root, "live", "equipment-plans"), 2);
                        if (unit.Written >= now.AddDays(-Math.Max(policy.Days, 14)) || keepEquipPlans.Contains(Path.GetFileName(unit.Path))) { skipped++; continue; }
                    }
                    if (unit.Kind == "server-collection")
                    {
                        string accountDir = Path.GetDirectoryName(unit.Path)!;
                        if (!keepWeeksCache.TryGetValue(accountDir, out var keepWeeks))
                            keepWeeksCache[accountDir] = keepWeeks = NewestNumericChildNames(accountDir, 1);
                        if (unit.Written >= now.AddDays(-Math.Max(policy.Days, 21)) || keepWeeks.Contains(Path.GetFileName(unit.Path))) { skipped++; continue; }
                    }
                    if (unit.Kind == "trade-execution")
                    {
                        string accountDir = Path.GetDirectoryName(unit.Path)!;
                        if (!keepCyclesCache.TryGetValue(accountDir, out var keepCycles))
                            keepCyclesCache[accountDir] = keepCycles = NewestNumericChildNames(accountDir, 2);
                        if (keepCycles.Contains(Path.GetFileName(unit.Path)) || !ExpirableTradeExecution(unit.Path, unit.Written, now)) { skipped++; continue; }
                    }
                    if (unit.Kind == "legacy-tree" && unit.Written >= now.AddDays(-Math.Max(policy.Days, 14))) { skipped++; continue; }
                    if (unit.Kind == "aged-talent" && (unit.Written >= now.AddDays(-Math.Max(policy.Days, 30)) || !AgedSummaryTalent(unit.Path))) { skipped++; continue; }
                    if (unit.Kind == "aged-receipt" && (unit.Written >= now.AddDays(-Math.Max(policy.Days, 14)) || !LegacyReceiptSettled(plan.Root, unit.Path))) { skipped++; continue; }
                    if (unit.Kind == "aged-business" && (unit.Written >= now.AddDays(-Math.Max(policy.Days, 21)) || !AgedSettledBusiness(plan.Root, unit.Path))) { skipped++; continue; }
                    if (unit.Kind == "tactics-record" && unit.Written >= now.AddDays(-Math.Max(policy.Days, 21))) { skipped++; continue; }
                    if (unit.Kind == "managed-guild" && (unit.Written >= now.AddDays(-Math.Max(policy.Days, 14)) || !TerminalManagedGuild(unit.Path))) { skipped++; continue; }
                }
                // A pending operation may still need its receipt to avoid replay.
                // Preserve that independent recovery checkpoint before expiring logs.
                if (unit.Step && expired && !DailyLogEvidence.BusinessResolved(plan.Root, DailyJson.TryRead<System.Text.Json.Nodes.JsonObject>(Path.Combine(unit.Path,"intent.json"))))
                {
                    var result = DailyJson.TryRead<System.Text.Json.Nodes.JsonObject>(Path.Combine(unit.Path,"result.json"));
                    if (result?["receipt"] is System.Text.Json.Nodes.JsonObject receipt)
                        DailyJson.Write(Path.Combine(plan.Root,"live","step-recovery",Path.GetFileName(unit.Path)+".json"), new { receipt, intent = DailyJson.TryRead<System.Text.Json.Nodes.JsonObject>(Path.Combine(unit.Path,"intent.json")), diagnosticExpired = true });
                }
                if (unit.Step && !DailyLogEvidence.PreserveTalentReceipt(plan.Root,unit.Path)) { skipped++; continue; }
                foreach(var file in unit.Files)
                {
                    token.ThrowIfCancellationRequested();
                    if(!Safe(plan.Root,file.Path)||Stamp(new FileInfo(file.Path))!=file){skipped++;continue;}
                    // A locked file is skipped. Cleanup never waits for a writer or retries an operation.
                    if(DailyLogFileRemoval.Delete(file)){deleted++;bytes+=file.DiskBytes;}else skipped++;
                }
                if(dirUnit && Directory.Exists(unit.Path) && !Directory.EnumerateFileSystemEntries(unit.Path).Any())Directory.Delete(unit.Path,false);
            }catch(IOException){skipped++;}catch(UnauthorizedAccessException){skipped++;}catch(JsonException){skipped++;}
        }
        return new(deleted,bytes,skipped);
    }
}
