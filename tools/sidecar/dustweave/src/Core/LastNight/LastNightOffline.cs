using System.IO.Compression;
using System.Text.Json;

namespace Dustweave.LastNight;

// A portable calculation input, not a game-session or save-journal backup.
// Imported scores are never trusted: both incumbents are evaluated locally.
public sealed record LastNightOfflineFile(string Format, int Schema, DateTimeOffset ExportedUtc,
    LastNightCapturedAccount Capture, LastNightPlan Frontline, LastNightPlan Result);

public static class LastNightOfflineFiles
{
    const int MaximumBytes = 128 * 1024 * 1024;
    public const string Extension = ".dustweave-lastnight";

    public static LastNightOfflineFile Read(string path, CancellationToken token = default)
    {
        try
        {
            using var source = File.OpenRead(path);
            if (source.Length > MaximumBytes) throw new InvalidDataException("lastnight.file_too_large");
            using var gzip = new GZipStream(source, CompressionMode.Decompress);
            using var buffer = new MemoryStream();
            byte[] block = new byte[65536]; int count;
            while ((count = gzip.Read(block)) != 0)
            {
                token.ThrowIfCancellationRequested();
                if (buffer.Length + count > MaximumBytes) throw new InvalidDataException("lastnight.file_too_large");
                buffer.Write(block, 0, count);
            }
            var file = JsonSerializer.Deserialize<LastNightOfflineFile>(buffer.GetBuffer().AsSpan(0, checked((int)buffer.Length)))
                ?? throw new InvalidDataException("lastnight.file_invalid");
            Validate(file); return file;
        }
        catch (InvalidDataException e) when (e.Message != "lastnight.file_too_large" && e.Message != "lastnight.file_invalid")
        { throw new InvalidDataException("lastnight.file_invalid", e); }
        catch (Exception e) when (e is JsonException or NullReferenceException or ArgumentException)
        { throw new InvalidDataException("lastnight.file_invalid", e); }
    }

    public static void Write(string path, LastNightOfflineFile file, CancellationToken token = default)
    {
        Validate(file);
        byte[] bytes = JsonSerializer.SerializeToUtf8Bytes(file);
        if (bytes.Length > MaximumBytes) throw new InvalidDataException("lastnight.file_too_large");
        path = Path.GetFullPath(path);
        string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            token.ThrowIfCancellationRequested();
            using (var output = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                using (var gzip = new GZipStream(output, CompressionLevel.Optimal, leaveOpen: true)) gzip.Write(bytes);
                output.Flush(true);
            }
            token.ThrowIfCancellationRequested();
            File.Move(temporary, path, overwrite: true);
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }

    static void Validate(LastNightOfflineFile file)
    {
        if (file.Format != "dustweave-last-night" || file.Schema != 1 || file.Capture?.State == null ||
            file.Capture.Inventory == null || file.Capture.Tables == null || file.Frontline == null || file.Result == null ||
            !file.Capture.State.Authoritative || file.Capture.State.SaveInFlight)
            throw new InvalidDataException("lastnight.file_invalid");
        var input = file.Capture.State.Inputs;
        input.Validate(file.Capture.State.Plan, allowEmptyFrontline: true);
        input.Validate(file.Frontline); input.Validate(file.Result);
    }
}

public sealed partial class LastNightWorkflow
{
    /// <summary>Prepare the saved snapshot with today's kernel, including any
    /// needed incumbent re-scoring after upgrade. No session is accepted here.</summary>
    public Task<LastNightWorkflowView> PrepareOfflineAsync(CancellationToken token = default)
        => BeginAsync(RequireRun().Capture, token);

    public async Task ExportAsync(string path, CancellationToken token = default)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        try
        {
            var active = RequireRun(); var result = ReadResult(active) ?? throw new IOException("lastnight.calculate_first");
            var search = new LastNightFrontlineSearch(active.SearchPath).Read();
            var file = new LastNightOfflineFile("dustweave-last-night", 1, DateTimeOffset.UtcNow,
                active.Capture, search.Best.Plan, result.Plan);
            LastNightOfflineFiles.Write(path, file, token);
        }
        finally { gate.Release(); }
    }

    public async Task<LastNightWorkflowView> ImportAsync(string path, string account, string server, CancellationToken token = default)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        ILastNightSettlementEvaluator? next = null;
        try
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            var file = LastNightOfflineFiles.Read(path, token);
            var imported = file.Capture.State.Inputs;
            if (imported.Account != account || imported.Server != server) throw new IOException("lastnight.file_account_changed");
            var previous = run;
            if (previous == null)
            {
                try { previous = store.ReadActive(); }
                catch (Exception e) when (e is IOException or InvalidDataException) { RecordReadRecovery(e); }
            }
            if (previous != null && !previous.Capture.State.Inputs.SameActor(imported))
                throw new IOException("lastnight.file_account_changed");
            // Current local inventory wins over a possibly old file. Missing
            // items can be adapted, never invented or written to the game.
            var capture = previous?.Capture ?? file.Capture;
            var input = capture.State.Inputs;
            next = factory(capture);
            LastNightOptimizationResult? oldResult = null;
            LastNightSearchRecord? saved = null;
            LastNightSearchRecord? continuation = null;
            if (previous != null)
            {
                try
                {
                    saved = new LastNightFrontlineSearch(previous.SearchPath).Read();
                    if (saved.Evaluator == next.Identity)
                    { LastNightFrontlineSearch.ValidateRecord(input, next, saved); continuation = saved; }
                }
                catch (Exception e) when (e is IOException or InvalidDataException) { saved = null; RecordReadRecovery(e); }
                try { oldResult = ReadBestResult(previous, saved?.Evaluator ?? next.Identity) ?? ReadResult(previous); }
                catch (Exception e) when (e is IOException or InvalidDataException) { RecordReadRecovery(e); }
            }
            var plans = new[] { file.Frontline, file.Result, oldResult?.Plan, saved?.Best.Plan, capture.State.Plan }.OfType<LastNightPlan>()
                .Select(p => AdaptSeed(input, capture.State.Plan, p, next as ILastNightExclusiveOptionCatalog)).Where(p => p.Fighters.Length > 0)
                .DistinctBy(p => p.Fingerprint).ToArray();
            if (plans.Length == 0) throw new IOException("lastnight.no_owned_costumes");
            LastNightBattleEvaluation Score(LastNightPlan plan, double ratio)
            { token.ThrowIfCancellationRequested(); var score = next.Settle(input, plan.Copy(), ratio, token); score.Validate(plan); return score; }
            var seed = plans[0]; decimal bestFront = -1;
            LastNightPlan complete = seed; LastNightBattleEvaluation? best = null;
            foreach (var plan in plans)
            {
                input.Validate(plan);
                var front = Score(plan, 0);
                if (front.MeanDamage > bestFront) { bestFront = front.MeanDamage; seed = plan; }
                var support = LastNightSupportScoring.Evaluate(input, plan);
                var score = Score(plan, (double)(support.BonusHundredths / 10000m));
                if (best == null || score.MeanDamage > best.MeanDamage) { complete = plan; best = score; }
                if (continuation != null) continuation = LastNightFrontlineSearch.IncludeSeed(input, next, continuation, plan, token);
            }
            var baseline = capture.State.Plan.Fighters.Length == 0 ? null : Score(capture.State.Plan,
                (double)(LastNightSupportScoring.Evaluate(input, capture.State.Plan).BonusHundredths / 10000m));
            var cheering = LastNightSupportScoring.Evaluate(input, complete);
            var result = new LastNightOptimizationResult(Guid.NewGuid().ToString("N"), input.Account, input.Player, input.Server,
                input.RulesFingerprint, input.InventoryFingerprint, next.Identity, capture.State.Plan.Copy(), complete.Copy(),
                baseline, Score(complete, 0), best!, best!, cheering, cheering, false, null);
            token.ThrowIfCancellationRequested();
            // Publish once, after all imported plans have passed local scoring.
            // A failed import leaves both active work and pending saves intact.
            var prepared = store.Begin(capture, next, continuation?.Best.Plan ?? seed, token, continuation, result);
            ReleaseEvaluator(); evaluator = next; next = null; run = prepared; TrimDerivedRuns();
            return View();
        }
        finally { (next as IDisposable)?.Dispose(); gate.Release(); }
    }
}
