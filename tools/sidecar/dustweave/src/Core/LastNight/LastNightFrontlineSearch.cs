using System.Security.Cryptography;
using System.Text.Json;
using System.Diagnostics;

namespace Dustweave.LastNight;

/// <summary>The evaluator must execute the mode's complete frontline with the
/// cheering bonus set to zero. Its identity covers the kernel, rules, stats and
/// sampling policy. Display ATK and summed skill multipliers are not evaluators.</summary>
public interface ILastNightFrontlineEvaluator
{
    string Identity { get; }
    decimal Evaluate(LastNightInputs inputs, LastNightPlan plan, CancellationToken token);
}

public sealed record LastNightFrontlineCandidate(LastNightPlan Plan, decimal Damage, string Key, int EquippedSlots);
public sealed record LastNightSearchProgress(long Evaluations, LastNightFrontlineCandidate Best);
public enum LastNightSearchStatus { Paused, Searching, NeighborhoodExhausted }
public enum LastNightSearchStopReason { None, EvaluationBudget, TimeBudget, Cancelled, EvaluationFailed }
public sealed record LastNightSearchRecord(int Schema, string Account, string Player, string Server,
    string Inventory, string Rules, string Evaluator, int BeamWidth, int Round, int Parent, int Neighbor,
    long Evaluations, LastNightFrontlineCandidate Best, LastNightFrontlineCandidate[] Beam,
    LastNightFrontlineCandidate[] Next, string[] Visited, LastNightSearchStatus Status)
{
    public int RememberedCandidates { get; init; } = 20000;
    public long CacheEvictions { get; init; }
    public LastNightSearchStopReason StopReason { get; init; }
    public int NeighborSchedule { get; init; }
}

/// <summary>Deterministic, resumable beam search over costumes, action order and
/// physical equipment allocation. This is a bounded heuristic, not a proof of
/// global optimality. The support stage never participates in this objective.</summary>
public sealed partial class LastNightFrontlineSearch(string path)
{
    readonly SemaphoreSlim gate = new(1, 1);
    public LastNightSearchRecord Read() => DailyJson.TryRead<LastNightSearchRecord>(path)
        ?? throw new IOException("lastnight.search_record_unreadable");

    internal void Restore(LastNightInputs inputs, ILastNightFrontlineEvaluator evaluator, LastNightSearchRecord record)
    {
        if(File.Exists(path))throw new InvalidOperationException("lastnight.search_record_exists");
        ValidateRecord(inputs,evaluator,record);
        DailyJson.Write(path,record);
    }

    internal static LastNightSearchRecord IncludeSeed(LastNightInputs inputs, ILastNightFrontlineEvaluator evaluator,
        LastNightSearchRecord record,LastNightPlan seed,CancellationToken token)
    {
        if(seed.Fighters.Length==0||CombatKey(inputs,seed)==record.Best.Key)return record;
        var candidate=Evaluate(inputs,ValidateRecord(inputs,evaluator,record),seed.Copy(),evaluator,token);
        record=record with{Evaluations=record.Evaluations+1};
        if(Compare(candidate,record.Best)>=0)return record;
        if(record.Status==LastNightSearchStatus.NeighborhoodExhausted)
            return record with{Best=candidate,Beam=[candidate],Next=[],Parent=0,Neighbor=0,Round=record.Round+1,
                Status=LastNightSearchStatus.Paused,StopReason=LastNightSearchStopReason.None};
        var next=record.Next.Where(c=>c.Key!=candidate.Key).Append(candidate).ToList();next.Sort(Compare);
        return record with{Best=candidate,Next=next.Take(record.BeamWidth).ToArray()};
    }

    public LastNightSearchRecord Prepare(LastNightInputs inputs, LastNightPlan seed,
        ILastNightFrontlineEvaluator evaluator, int beamWidth = 6, CancellationToken token = default,
        int rememberedCandidates = 20000)
    {
        var validator = new LastNightPlanValidator(inputs);
        validator.Validate(seed);
        if (beamWidth is < 1 or > 64 || rememberedCandidates is < 32 or > 200000 ||
            string.IsNullOrWhiteSpace(evaluator.Identity)) throw new ArgumentException("lastnight.search_options_invalid");
        if (File.Exists(path)) throw new InvalidOperationException("lastnight.search_record_exists");
        token.ThrowIfCancellationRequested();
        var candidate = Evaluate(inputs, validator, seed.Copy(), evaluator, token);
        var record = new LastNightSearchRecord(2, inputs.Account, inputs.Player, inputs.Server,
            inputs.InventoryFingerprint, inputs.RulesFingerprint, evaluator.Identity, beamWidth, 0, 0, 0, 1,
            candidate, [candidate], [], [candidate.Key], LastNightSearchStatus.Paused)
            { RememberedCandidates = rememberedCandidates, NeighborSchedule = 1 };
        DailyJson.Write(path, record);
        return Read();
    }

    public async Task<LastNightSearchRecord> ContinueAsync(LastNightInputs inputs, ILastNightFrontlineEvaluator evaluator,
        int? evaluationBudget = 10000, CancellationToken token = default, TimeSpan? timeBudget = null,
        IProgress<LastNightSearchProgress>? progress = null)
    {
        if (evaluationBudget is < 1) throw new ArgumentOutOfRangeException(nameof(evaluationBudget));
        var duration = timeBudget ?? TimeSpan.FromSeconds(30);
        if (duration < TimeSpan.FromMilliseconds(20) || duration > TimeSpan.FromMinutes(LastNightSearchSettings.MaximumMinutes))
            throw new ArgumentOutOfRangeException(nameof(timeBudget));
        await gate.WaitAsync(token);
        try
        {
            // Never execute the combinatorial search on a caller's UI thread.
            return await Task.Run(() => ContinueCore(inputs, evaluator, evaluationBudget, duration, token, progress), token).ConfigureAwait(false);
        }
        finally { gate.Release(); }
    }

    LastNightSearchRecord ContinueCore(LastNightInputs inputs, ILastNightFrontlineEvaluator evaluator,
        int? evaluationBudget, TimeSpan timeBudget, CancellationToken userToken, IProgress<LastNightSearchProgress>? progress)
    {
        if(evaluator is ILastNightBatchEvaluator batch)
            return ContinueBatches(inputs,batch,evaluationBudget,timeBudget,userToken,progress);
        var record = Read();
        var validator = ValidateRecord(inputs,evaluator,record);
        using var keyWriter = new LastNightCombatKeyWriter(inputs);
        // FIFO ordering is persisted. Reloading therefore has the same cache
        // behavior as an uninterrupted run, including after eviction starts.
        var remembered = new Queue<string>(record.Visited.Distinct(StringComparer.Ordinal).TakeLast(record.RememberedCandidates));
        var seen = remembered.ToHashSet(StringComparer.Ordinal);
        var next = record.Next.ToList();
        long initial = record.Evaluations;
        long persistedAt = initial;
        var clock = Stopwatch.StartNew();
        var progressClock = Stopwatch.StartNew();
        void Report()
        {
            // Only counters and the immutable best candidate cross into the UI;
            // never serialize the beam or 20,000 visited keys for live display.
            progress?.Report(new(record.Evaluations, record.Best)); progressClock.Restart();
        }
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(userToken);
        deadline.CancelAfter(timeBudget);
        var token = deadline.Token;
        record = record with { Schema = 2, StopReason = LastNightSearchStopReason.None };
        void Store()
        {
            DailyJson.Write(path, record with { Next = next.ToArray(), Visited = remembered.ToArray() });
            persistedAt = record.Evaluations; clock.Restart();
        }
        void Remember(string key)
        {
            if (remembered.Count == record.RememberedCandidates)
            {
                seen.Remove(remembered.Dequeue());
                record = record with { CacheEvictions = checked(record.CacheEvictions + 1) };
            }
            remembered.Enqueue(key); seen.Add(key);
        }
        try
        {
                Report();
                while (record.Status != LastNightSearchStatus.NeighborhoodExhausted)
                {
                    token.ThrowIfCancellationRequested();
                    if (evaluationBudget.HasValue && record.Evaluations - initial >= evaluationBudget.Value)
                    { record = record with { StopReason = LastNightSearchStopReason.EvaluationBudget }; break; }
                    if (record.Parent >= record.Beam.Length)
                    {
                        if (next.Count == 0)
                        {
                            record = record with { Status = LastNightSearchStatus.NeighborhoodExhausted };
                            break;
                        }
                        record = record with { Round = record.Round + 1, Parent = 0, Neighbor = 0, Beam = next.ToArray(), Status = LastNightSearchStatus.Searching };
                        next.Clear();
                    }
                    int index = record.Neighbor;
                    bool interrupted = false;
                    foreach (var plan in record.NeighborSchedule == 0
                        ? Neighbors(inputs, record.Beam[record.Parent].Plan, record.Neighbor, token)
                        : BalancedNeighbors(inputs, record.Beam[record.Parent].Plan, record.Neighbor, token))
                    {
                        index++;
                        token.ThrowIfCancellationRequested();
                        if (evaluationBudget.HasValue && record.Evaluations - initial >= evaluationBudget.Value)
                        { record = record with { StopReason = LastNightSearchStopReason.EvaluationBudget }; interrupted = true; break; }
                        string key = keyWriter.Key(plan);
                        if (!seen.Contains(key) && key != record.Best.Key &&
                            !record.Beam.Any(c => c.Key == key) && !next.Any(c => c.Key == key))
                        {
                            // Evaluate before advancing the cursor or adding the
                            // key. A cancelled/failed evaluation is retried after
                            // recovery, while all completed evaluations survive.
                            var candidate = Evaluate(inputs, validator, plan, evaluator, token, key);
                            Remember(key);
                            next.Add(candidate); next.Sort(Compare);
                            if (next.Count > record.BeamWidth) next.RemoveRange(record.BeamWidth, next.Count - record.BeamWidth);
                            record = record with { Evaluations = record.Evaluations + 1,
                                Best = Compare(candidate, record.Best) < 0 ? candidate : record.Best, Status = LastNightSearchStatus.Searching };
                        }
                        record = record with { Neighbor = index };
                        if (progress != null && progressClock.Elapsed >= TimeSpan.FromSeconds(1)) Report();
                        // Bound both journal size and write amplification. Fast
                        // searches do not rewrite megabytes every 100 trials.
                        if (record.Evaluations - persistedAt >= 2048 || clock.Elapsed >= TimeSpan.FromSeconds(5)) Store();
                    }
                    if (interrupted) break;
                    record = record with { Parent = record.Parent + 1, Neighbor = 0 };
                }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested)
        {
            record = record with { StopReason = userToken.IsCancellationRequested ? LastNightSearchStopReason.Cancelled : LastNightSearchStopReason.TimeBudget };
            if (userToken.IsCancellationRequested) throw;
        }
        catch
        {
            record = record with { StopReason = LastNightSearchStopReason.EvaluationFailed };
            throw;
        }
        finally
        {
            if (record.Status != LastNightSearchStatus.NeighborhoodExhausted) record = record with { Status = LastNightSearchStatus.Paused };
            Store();
            Report();
        }
        return Read();
    }

    internal static LastNightPlanValidator ValidateRecord(LastNightInputs inputs, ILastNightFrontlineEvaluator evaluator, LastNightSearchRecord record)
    {
        var validator = new LastNightPlanValidator(inputs);
        if (record.Schema is not (1 or 2) || record.Account != inputs.Account || record.Player != inputs.Player || record.Server != inputs.Server)
            throw new InvalidDataException("lastnight.search_account_changed");
        if (record.Inventory != inputs.InventoryFingerprint || record.Rules != inputs.RulesFingerprint || record.Evaluator != evaluator.Identity)
            throw new InvalidDataException("lastnight.search_inputs_changed");
        if (record.RememberedCandidates is < 32 or > 200000 || record.BeamWidth is < 1 or > 64 ||
            record.Beam.Length > record.BeamWidth || record.Next.Length > record.BeamWidth ||
            record.Parent < 0 || record.Parent > record.Beam.Length || record.Neighbor < 0 || record.NeighborSchedule is < 0 or > 1)
            throw new InvalidDataException("lastnight.search_record_invalid");
        validator.Validate(record.Best.Plan);
        foreach (var candidate in record.Beam.Concat(record.Next)) validator.Validate(candidate.Plan);
        return validator;
    }

    static LastNightFrontlineCandidate Evaluate(LastNightInputs inputs, LastNightPlanValidator validator, LastNightPlan plan,
        ILastNightFrontlineEvaluator evaluator, CancellationToken token, string? key = null)
    {
        validator.Validate(plan);
        string fingerprint = plan.Fingerprint;
        decimal damage = evaluator.Evaluate(inputs, plan, token);
        if (damage < 0 || plan.Fingerprint != fingerprint) throw new InvalidDataException("lastnight.evaluation_invalid");
        var front = inputs.Costumes.Where(c => plan.Fighters.Contains(c.Id)).Select(c => c.Character).ToHashSet();
        return new(plan, damage, key ?? CombatKey(inputs, plan), plan.Loadouts.Where(l => front.Contains(l.Character)).Sum(l => l.Equipment.Count(id => id != 0)));
    }

    // Equal damage releases items for the later allocation stage; empty here
    // is not a permanent restriction on a character whose other costumes cheer.
    // Fewer costumes then leave more cheering members. Never trade damage for growth.
    static int Compare(LastNightFrontlineCandidate a, LastNightFrontlineCandidate b)
    {
        int d = b.Damage.CompareTo(a.Damage); if (d != 0) return d;
        d = a.EquippedSlots.CompareTo(b.EquippedSlots); if (d != 0) return d;
        d = a.Plan.Fighters.Length.CompareTo(b.Plan.Fighters.Length); if (d != 0) return d;
        return string.CompareOrdinal(a.Key, b.Key);
    }

    public static string CombatKey(LastNightInputs inputs, LastNightPlan plan)
    {
        var front = inputs.Costumes.Where(c => plan.Fighters.Contains(c.Id)).Select(c => c.Character).ToHashSet();
        return Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(new
        {
            plan.Fighters,
            Loadouts = plan.Loadouts.Where(l => front.Contains(l.Character)).OrderBy(l => l.Character).ToArray()
        })));
    }

    // New runs give order, composition and EVERY frontline equipment slot an
    // opportunity within one short slice. Previously thousands of costume
    // replacements delayed the first equipment candidate for many minutes.
    // The schedule version preserves older checkpoint cursor interpretation.
    static IEnumerable<LastNightPlan> BalancedNeighbors(LastNightInputs inputs, LastNightPlan parent, int skip, CancellationToken token)
    {
        int index=0;
        var order = parent.Fighters; var used = order.ToHashSet();
        var gear = inputs.Equipment.ToDictionary(e => e.Id);
        IEnumerable<LastNightPlan> Orders()
        {
            for(int from=0;from<order.Length;from++)for(int to=0;to<order.Length;to++)
            {
                if(from==to)continue; token.ThrowIfCancellationRequested();
                if(index<skip){yield return null!;continue;}
                var moved=order.ToList();long id=moved[from];moved.RemoveAt(from);moved.Insert(to,id);
                yield return parent.Copy() with { Fighters=moved.ToArray() };
            }
        }
        IEnumerable<LastNightPlan> Costumes()
        {
            foreach(var costume in inputs.Costumes.OrderBy(c=>c.Id).Where(c=>!used.Contains(c.Id)))
            {
                for(int slot=0;slot<order.Length;slot++)
                {
                    token.ThrowIfCancellationRequested();if(index<skip){yield return null!;continue;}var changed=order.ToArray();changed[slot]=costume.Id;
                    yield return parent.Copy() with { Fighters=changed };
                }
                if(order.Length<inputs.MaxFighters)for(int slot=0;slot<=order.Length;slot++)
                {
                    token.ThrowIfCancellationRequested();if(index<skip){yield return null!;continue;}var changed=order.ToList();changed.Insert(slot,costume.Id);
                    yield return parent.Copy() with { Fighters=changed.ToArray() };
                }
            }
        }
        IEnumerable<LastNightPlan> Removals()
        {
            if(order.Length>1)for(int slot=0;slot<order.Length;slot++)
                yield return index<skip?null!:parent.Copy() with { Fighters=order.Where((_,i)=>i!=slot).ToArray() };
        }
        IEnumerable<LastNightPlan> Equipment(long character,int slot)
        {
            long old=parent.Loadouts.Single(l=>l.Character==character).Equipment[slot];
            foreach(long item in inputs.Equipment.Where(e=>e.Slot==slot&&e.Allows(character)).Select(e=>e.Id).Order().Prepend(0))
            {
                token.ThrowIfCancellationRequested();if(item==old)continue;
                var donor=item==0?null:parent.Loadouts.SingleOrDefault(l=>l.Equipment[slot]==item);
                long replacement=donor!=null&&old!=0&&gear[old].Allows(donor.Character)?old:0;
                LastNightPlan Move(long donorItem)
                {
                    var plan=parent.Copy();if(donor!=null)plan.Loadouts.Single(l=>l.Character==donor.Character).Equipment[slot]=donorItem;
                    plan.Loadouts.Single(l=>l.Character==character).Equipment[slot]=item;return plan;
                }
                yield return index<skip?null!:Move(replacement);
                if(donor!=null&&replacement!=0)yield return index<skip?null!:Move(0);
            }
        }
        var sources=new List<IEnumerator<LastNightPlan>>{Orders().GetEnumerator(),Costumes().GetEnumerator(),Removals().GetEnumerator()};
        foreach(long character in inputs.Costumes.Where(c=>used.Contains(c.Id)).Select(c=>c.Character).Distinct().Order())
            for(int slot=0;slot<5;slot++)sources.Add(Equipment(character,slot).GetEnumerator());
        var active=sources.ToList();
        try
        {
            while(active.Count>0)
                for(int i=0;i<active.Count;)
                {
                    token.ThrowIfCancellationRequested();var source=active[i];
                    if(!source.MoveNext()){active.RemoveAt(i);continue;}
                    i++;if(index++>=skip)yield return source.Current;
                }
        }
        finally{foreach(var source in sources)source.Dispose();}
    }

    static IEnumerable<LastNightPlan> Neighbors(LastNightInputs inputs, LastNightPlan parent, int skip, CancellationToken token)
    {
        int cursor = 0;
        bool Next() { token.ThrowIfCancellationRequested(); return cursor++ >= skip; }
        long[] order = parent.Fighters;
        var used = order.ToHashSet();
        // Insertion moves can move a buffer before several attackers in one
        // step. Adjacent swaps alone make that ordinary improvement too costly.
        for (int from = 0; from < order.Length; from++)
        for (int to = 0; to < order.Length; to++)
        {
            if (from == to) continue;
            if (!Next()) continue;
            var moved = order.ToList(); long id = moved[from]; moved.RemoveAt(from); moved.Insert(to, id);
            yield return parent.Copy() with { Fighters = moved.ToArray() };
        }
        foreach (var costume in inputs.Costumes.OrderBy(c => c.Id))
        {
            token.ThrowIfCancellationRequested();
            if (used.Contains(costume.Id)) continue;
            for (int slot = 0; slot < order.Length; slot++)
            {
                if (!Next()) continue;
                var changed = order.ToArray(); changed[slot] = costume.Id;
                yield return parent.Copy() with { Fighters = changed };
            }
            if (order.Length < inputs.MaxFighters)
                for (int slot = 0; slot <= order.Length; slot++)
                {
                    if (!Next()) continue;
                    var changed = order.ToList(); changed.Insert(slot, costume.Id);
                    yield return parent.Copy() with { Fighters = changed.ToArray() };
                }
        }
        if (order.Length > 1)
            for (int slot = 0; slot < order.Length; slot++)
            {
                if (!Next()) continue;
                yield return parent.Copy() with { Fighters = order.Where((_, index) => index != slot).ToArray() };
            }
        var front = inputs.Costumes.Where(c => used.Contains(c.Id)).Select(c => c.Character).Distinct().Order();
        var items = inputs.Equipment.ToDictionary(e => e.Id);
        foreach (long character in front)
        for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
        {
            long old = parent.Loadouts.Single(l => l.Character == character).Equipment[slot];
            foreach (long item in inputs.Equipment.Where(e => e.Slot == slot && e.Allows(character)).Select(e => e.Id).Order().Prepend(0))
            {
                token.ThrowIfCancellationRequested();
                if (item == old) continue;
                // The whole character changes loadout, never an individual
                // costume. Transfer equipment physically, with a legal swap
                // when possible, rather than duplicating a donor's item.
                var donor = item == 0 ? null : parent.Loadouts.SingleOrDefault(l => l.Equipment[slot] == item);
                long replacement = donor != null && old != 0 && items[old].Allows(donor.Character) ? old : 0;
                LastNightPlan Move(long donorItem)
                {
                    var plan = parent.Copy();
                    if (donor != null) plan.Loadouts.Single(l => l.Character == donor.Character).Equipment[slot] = donorItem;
                    plan.Loadouts.Single(l => l.Character == character).Equipment[slot] = item;
                    return plan;
                }
                if (Next()) yield return Move(replacement);
                // Sometimes leaving the donor empty is better than swapping
                // (HP thresholds, buff conditions). Include that legal choice.
                if (donor != null && replacement != 0)
                {
                    if (Next()) yield return Move(0);
                }
            }
        }
    }
}
