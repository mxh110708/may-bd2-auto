using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;

namespace Dustweave.LastNight;

public sealed record LastNightRunHeader(int Schema, string Id, DateTimeOffset CreatedUtc, string Account, string Player,
    string Server, string Inventory, string Rules, string CaptureHash);
public sealed record LastNightStoredRun(LastNightRunHeader Header, LastNightCapturedAccount Capture, string Directory)
{
    public string SearchPath => Path.Combine(Directory, "search.json");
    public string ResultPath => Path.Combine(Directory, "result.json");
    public string SavePath(string resultId) => Path.Combine(Directory, "save-" + LastNightRunStore.ValidId(resultId) + ".json");
}

/// <summary>Account-scoped calculation snapshots. Publish the active pointer
/// only after snapshot and initial search checkpoint are durable. A cancelled
/// new calculation cannot overwrite the previous resumable run or pending save.</summary>
public sealed class LastNightRunStore(string directory)
{
    const long MaximumSnapshotBytes = 96L * 1024 * 1024;
    readonly string root = Path.GetFullPath(directory);
    string ActivePath => Path.Combine(root, "active.json");

    public LastNightStoredRun Begin(LastNightCapturedAccount capture, ILastNightFrontlineEvaluator evaluator,
        LastNightPlan seed, CancellationToken token = default, LastNightSearchRecord? continuation = null,
        LastNightOptimizationResult? result = null)
    {
        if (!capture.State.Authoritative || capture.State.SaveInFlight) throw new InvalidDataException("lastnight.read_again");
        capture.State.Inputs.Validate(capture.State.Plan, allowEmptyFrontline:true);
        capture.State.Inputs.Validate(seed);
        token.ThrowIfCancellationRequested();
        var bytes = JsonSerializer.SerializeToUtf8Bytes(capture);
        if (bytes.LongLength > MaximumSnapshotBytes) throw new InvalidDataException("lastnight.snapshot_too_large");
        var owned = JsonSerializer.Deserialize<LastNightCapturedAccount>(bytes) ?? throw new InvalidDataException("lastnight.capture_invalid");
        var inputs = owned.State.Inputs;
        string id = Guid.NewGuid().ToString("N"), runDirectory = Path.Combine(root, id);
        Directory.CreateDirectory(runDirectory);
        var header = new LastNightRunHeader(1,id,DateTimeOffset.UtcNow,inputs.Account,inputs.Player,inputs.Server,
            inputs.InventoryFingerprint,inputs.RulesFingerprint,Convert.ToHexString(SHA256.HashData(bytes)));
        var run = new LastNightStoredRun(header,owned,runDirectory);
        WriteSnapshot(Path.Combine(runDirectory,"capture.json.gz"),bytes);
        var search=new LastNightFrontlineSearch(run.SearchPath);
        if(continuation==null)search.Prepare(inputs,seed,evaluator,token:token);
        else search.Restore(inputs,evaluator,continuation);
        if(result!=null)
        {
            if(result.Account!=inputs.Account||result.Player!=inputs.Player||result.Server!=inputs.Server||
                result.Inventory!=inputs.InventoryFingerprint||result.Rules!=inputs.RulesFingerprint||
                result.Evaluator!=evaluator.Identity||result.Before.Fingerprint!=owned.State.Plan.Fingerprint)
                throw new InvalidDataException("lastnight.result_inputs_changed");
            inputs.Validate(result.Plan);result.Final.Validate(result.Plan);
            LastNightResultBuilder.Store(Path.Combine(runDirectory,"result-"+ValidId(result.Id)+".json"),result);
            LastNightResultBuilder.Store(run.ResultPath,result);
        }
        DailyJson.Write(Path.Combine(runDirectory,"run.json"),header);
        // Read the data from disk before making it the new active generation.
        var verified = Read(id);
        token.ThrowIfCancellationRequested();
        DailyJson.Write(ActivePath,header);
        if (DailyJson.TryRead<LastNightRunHeader>(ActivePath)?.Id != id) throw new IOException("lastnight.run_unreadable");
        return verified;
    }

    public LastNightStoredRun? ReadActive()
    {
        if (!File.Exists(ActivePath)) return null;
        var header = DailyJson.TryRead<LastNightRunHeader>(ActivePath) ?? throw new IOException("lastnight.run_unreadable");
        return Read(header.Id);
    }

    public LastNightStoredRun Read(string id)
    {
        string path = Path.Combine(root,ValidId(id));
        var header = DailyJson.TryRead<LastNightRunHeader>(Path.Combine(path,"run.json"));
        if (header is not {Schema:1} || header.Id != id) throw new IOException("lastnight.run_unreadable");
        using var file = File.OpenRead(Path.Combine(path,"capture.json.gz"));
        if (file.Length > MaximumSnapshotBytes) throw new InvalidDataException("lastnight.snapshot_too_large");
        using var gzip = new GZipStream(file,CompressionMode.Decompress);
        using var buffer = new MemoryStream();
        var block = new byte[65536]; int count;
        while ((count = gzip.Read(block)) != 0)
        {
            if (buffer.Length + count > MaximumSnapshotBytes) throw new InvalidDataException("lastnight.snapshot_too_large");
            buffer.Write(block,0,count);
        }
        var bytes = buffer.ToArray();
        if (Convert.ToHexString(SHA256.HashData(bytes)) != header.CaptureHash) throw new InvalidDataException("lastnight.capture_invalid");
        var capture = JsonSerializer.Deserialize<LastNightCapturedAccount>(bytes) ?? throw new InvalidDataException("lastnight.capture_invalid");
        var input = capture.State.Inputs;
        if (input.Account != header.Account || input.Player != header.Player || input.Server != header.Server ||
            input.InventoryFingerprint != header.Inventory || input.RulesFingerprint != header.Rules)
            throw new InvalidDataException("lastnight.capture_invalid");
        input.Validate(capture.State.Plan,allowEmptyFrontline:true);
        return new(header,capture,path);
    }

    // Explicitly adopting a fresh authoritative configuration for a new run is
    // the recovery route for changed resources or manual edits. Existing result
    // and save journals remain in their generation; nothing is blindly resent.
    public static void ValidateContinuation(LastNightStoredRun run, LastNightGameState current)
    {
        if (!current.Authoritative || current.SaveInFlight) throw new IOException("lastnight.read_again");
        if (!run.Capture.State.Inputs.SameActor(current.Inputs)) throw new IOException("lastnight.account_changed");
        if (!run.Capture.State.Inputs.SameResources(current.Inputs)) throw new IOException("lastnight.recalculate");
        current.Inputs.Validate(current.Plan,allowEmptyFrontline:true);
        if (run.Capture.State.Plan.Fingerprint != current.Plan.Fingerprint) throw new IOException("lastnight.deck_changed");
    }

    /// <summary>Retain active work, an unresolved save's generation, and two
    /// previous complete runs. Only this store's generated flat directories
    /// qualify; unrelated files, links and unknown layouts are left alone.</summary>
    public string[] Trim(LastNightPendingSave? pending = null)
    {
        if(!Directory.Exists(root))return [];
        var active=DailyJson.TryRead<LastNightRunHeader>(ActivePath)??throw new IOException("lastnight.run_unreadable");
        var keep=new HashSet<string>(StringComparer.OrdinalIgnoreCase){ValidId(active.Id)};
        if(pending!=null)keep.Add(ValidId(pending.RunId));
        var runs=new List<(DirectoryInfo Directory,LastNightRunHeader Header)>();
        foreach(var directory in new DirectoryInfo(root).EnumerateDirectories())
        {
            if(!Guid.TryParseExact(directory.Name,"N",out _)||directory.Attributes.HasFlag(FileAttributes.ReparsePoint))continue;
            var header=DailyJson.TryRead<LastNightRunHeader>(Path.Combine(directory.FullName,"run.json"));
            if(header is {Schema:1} && header.Id==directory.Name)runs.Add((directory,header));
        }
        foreach(var prior in runs.Where(r=>!keep.Contains(r.Header.Id)).OrderByDescending(r=>r.Header.CreatedUtc).Take(2))keep.Add(prior.Header.Id);
        var removed=new List<string>();
        foreach(var candidate in runs.Where(r=>!keep.Contains(r.Header.Id)))
        {
            string path=Path.GetFullPath(candidate.Directory.FullName);
            if(!string.Equals(Path.GetDirectoryName(path),root,StringComparison.OrdinalIgnoreCase))continue;
            var entries=candidate.Directory.EnumerateFileSystemInfos().ToArray();
            bool Known(string name)=>name is "capture.json.gz" or "run.json" or "search.json" or "result.json" ||
                ((name.StartsWith("save-",StringComparison.Ordinal)||name.StartsWith("result-",StringComparison.Ordinal))&&name.EndsWith(".json",StringComparison.Ordinal)&&
                Guid.TryParseExact(name[(name.StartsWith("save-",StringComparison.Ordinal)?5:7)..^5],"N",out _));
            if(entries.Any(e=>e is not FileInfo||e.Attributes.HasFlag(FileAttributes.ReparsePoint)||!Known(e.Name)))continue;
            // Re-read the pointer immediately before removal; never retire a
            // generation that became active while the list was being built.
            if(DailyJson.TryRead<LastNightRunHeader>(ActivePath)?.Id==candidate.Header.Id)continue;
            foreach(var entry in entries)File.Delete(entry.FullName);
            Directory.Delete(path,recursive:false);removed.Add(candidate.Header.Id);
        }
        if(removed.Count>0)DailyJson.Write(Path.Combine(root,"retention.json"),new{atUtc=DateTimeOffset.UtcNow,removed,retained=keep.ToArray()});
        return removed.ToArray();
    }

    internal static string ValidId(string id) => Guid.TryParseExact(id,"N",out _) ? id : throw new InvalidDataException("lastnight.run_id_invalid");
    static void WriteSnapshot(string path,byte[] bytes)
    {
        using var stream = new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None);
        using (var gzip = new GZipStream(stream,CompressionLevel.Fastest,leaveOpen:true)) gzip.Write(bytes);
        stream.Flush(flushToDisk:true);
    }
}
