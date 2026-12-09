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
        var neighborCtx = new NeighborContext(inputs, evaluator as ILastNightExclusiveOptionCatalog);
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
                        ? NeighborsFast(inputs, neighborCtx, record.Beam[record.Parent].Plan, record.Neighbor, copyOnWrite: false, token)
                        : BalancedNeighborsFast(inputs, neighborCtx, record.Beam[record.Parent].Plan, record.Neighbor, copyOnWrite: false, token))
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
    // Fewer costumes then leave more cheering members; fewer exclusive main
    // option switches avoid unnecessary inventory edits. Never trade damage.
    static int Compare(LastNightFrontlineCandidate a, LastNightFrontlineCandidate b)
    {
        int d = b.Damage.CompareTo(a.Damage); if (d != 0) return d;
        d = a.EquippedSlots.CompareTo(b.EquippedSlots); if (d != 0) return d;
        d = a.Plan.Fighters.Length.CompareTo(b.Plan.Fighters.Length); if (d != 0) return d;
        d = (a.Plan.MainOptions?.Length ?? 0).CompareTo(b.Plan.MainOptions?.Length ?? 0); if (d != 0) return d;
        return string.CompareOrdinal(a.Key, b.Key);
    }

    public static string CombatKey(LastNightInputs inputs, LastNightPlan plan)
    {
        var front = inputs.Costumes.Where(c => plan.Fighters.Contains(c.Id)).Select(c => c.Character).ToHashSet();
        var frontLoads = plan.Loadouts.Where(l => front.Contains(l.Character)).OrderBy(l => l.Character).ToArray();
        var options = plan.NormalizedMainOptions;
        if (options.Length > 0)
        {
            var frontEquip = frontLoads.SelectMany(l => l.Equipment).Where(id => id != 0).ToHashSet();
            options = options.Where(m => frontEquip.Contains(m.Equipment)).ToArray();
        }
        if (options.Length == 0)
            return Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(new
            {
                plan.Fighters,
                Loadouts = frontLoads
            })));
        return Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(new
        {
            plan.Fighters,
            Loadouts = frontLoads,
            MainOptions = options
        })));
    }

    // Pre-indexed read-only account lookup shared across all parents in one
    // search slice. Eliminates repeated LINQ filtering/sorting of thousands of
    // items and deep loadout cloning while preserving exact neighbor order.
    internal sealed class NeighborContext
    {
        internal readonly LastNightCostume[] SortedCostumes;
        internal readonly Dictionary<long, LastNightEquipment> GearById;
        internal readonly Dictionary<long, long> OwnerByCostume;
        internal readonly Dictionary<long, int> CharRank;
        internal readonly long[] SortedChars;
        internal readonly Dictionary<long, LastNightSwitchableMainOption> SwitchableById;
        internal readonly Dictionary<long, LastNightCostumeRole> RoleByCostume;
        internal readonly bool HasCostumeRoles;
        readonly LastNightEquipment[][] sortedEquipBySlot = new LastNightEquipment[LastNightInputs.EquipmentSlots][];
        readonly long[][][] allowedByCharSlot;

        internal NeighborContext(LastNightInputs inputs, ILastNightExclusiveOptionCatalog? exclusiveCatalog = null)
        {
            SortedCostumes = inputs.Costumes.OrderBy(c => c.Id).ToArray();
            GearById = new Dictionary<long, LastNightEquipment>(inputs.Equipment.Length);
            SwitchableById = new Dictionary<long, LastNightSwitchableMainOption>();
            var bySlot = new List<LastNightEquipment>[LastNightInputs.EquipmentSlots];
            for (int s = 0; s < LastNightInputs.EquipmentSlots; s++) bySlot[s] = [];
            foreach (var eq in inputs.Equipment)
            {
                GearById.Add(eq.Id, eq);
                bySlot[eq.Slot].Add(eq);
                if (eq.AllowedCharacters.Length == 1)
                {
                    if (exclusiveCatalog != null && exclusiveCatalog.SwitchableMainOptions.TryGetValue(eq.Id, out var catOpt))
                        SwitchableById[eq.Id] = catOpt;
                    else if (eq.SwitchableMainOption != null)
                        SwitchableById[eq.Id] = eq.SwitchableMainOption;
                }
            }
            for (int s = 0; s < LastNightInputs.EquipmentSlots; s++)
            {
                bySlot[s].Sort((a, b) => a.Id.CompareTo(b.Id));
                sortedEquipBySlot[s] = bySlot[s].ToArray();
            }
            OwnerByCostume = new Dictionary<long, long>(inputs.Costumes.Length);
            RoleByCostume = new Dictionary<long, LastNightCostumeRole>(inputs.Costumes.Length);
            bool hasRoles = false;
            foreach (var c in inputs.Costumes)
            {
                OwnerByCostume.Add(c.Id, c.Character);
                LastNightCostumeRole role;
                if (exclusiveCatalog != null && exclusiveCatalog.TryGetCostumeRole(c.Id, out var catRole))
                {
                    role = catRole;
                    hasRoles = true;
                }
                else
                {
                    role = LastNightExclusiveOptions.RoleFromCostume(c);
                    if (c.IsDamageDealer) hasRoles = true;
                }
                RoleByCostume.Add(c.Id, role);
            }
            HasCostumeRoles = hasRoles;
            SortedChars = inputs.Characters.Select(c => c.Id).Order().ToArray();
            CharRank = new Dictionary<long, int>(SortedChars.Length);
            for (int i = 0; i < SortedChars.Length; i++) CharRank.Add(SortedChars[i], i);
            allowedByCharSlot = new long[SortedChars.Length][][];
        }

        internal bool TryGetEligibleSwitchable(long equipId, long characterId, ReadOnlySpan<long> fighters, out LastNightSwitchableMainOption option)
        {
            if (SwitchableById.Count == 0 || equipId == 0 || !SwitchableById.TryGetValue(equipId, out option!))
            {
                option = null!;
                return false;
            }
            if (!GearById.TryGetValue(equipId, out var item) || item.AllowedCharacters.Length != 1 || item.AllowedCharacters[0] != characterId)
                return false;
            if (!HasCostumeRoles)
            {
                for (int i = 0; i < fighters.Length; i++)
                    if (OwnerByCostume.TryGetValue(fighters[i], out long owner) && owner == characterId) return true;
                return false;
            }
            return LastNightExclusiveOptions.MatchesAnyFrontlineRole(option.AlternateOptionId, characterId, fighters, OwnerByCostume,
                cid => RoleByCostume.GetValueOrDefault(cid));
        }

        internal LastNightMainOptionOverride[]? PruneMainOptions(LastNightMainOptionOverride[]? current, ReadOnlySpan<long> fighters, LastNightLoadout[] loadouts)
        {
            if (current == null || current.Length == 0) return null;
            List<LastNightMainOptionOverride>? kept = null;
            for (int i = 0; i < current.Length; i++)
            {
                var opt = current[i];
                bool valid = GearById.TryGetValue(opt.Equipment, out var item) && item.AllowedCharacters.Length == 1 &&
                    TryGetEligibleSwitchable(opt.Equipment, item.AllowedCharacters[0], fighters, out var sw) &&
                    sw.GroupId == opt.GroupId && sw.AlternateOptionId == opt.OptionId &&
                    IsEquipped(loadouts, item.AllowedCharacters[0], item.Slot, opt.Equipment);
                if (valid)
                {
                    kept?.Add(opt);
                }
                else if (kept == null)
                {
                    kept = new List<LastNightMainOptionOverride>(current.Length - 1);
                    for (int j = 0; j < i; j++) kept.Add(current[j]);
                }
            }
            if (kept == null) return current;
            return kept.Count > 0 ? kept.ToArray() : null;
        }

        static bool IsEquipped(LastNightLoadout[] loadouts, long character, int slot, long item)
        {
            for (int i = 0; i < loadouts.Length; i++)
                if (loadouts[i].Character == character) return loadouts[i].Equipment[slot] == item;
            return false;
        }

        internal long[] GetAllowed(long character, int slot)
        {
            int rank = CharRank[character];
            var perChar = allowedByCharSlot[rank];
            if (perChar == null)
            {
                perChar = new long[LastNightInputs.EquipmentSlots][];
                allowedByCharSlot[rank] = perChar;
            }
            var cached = perChar[slot];
            if (cached != null) return cached;
            var slotItems = sortedEquipBySlot[slot];
            var list = new List<long>(slotItems.Length + 1) { 0L };
            for (int i = 0; i < slotItems.Length; i++)
            {
                if (slotItems[i].Allows(character)) list.Add(slotItems[i].Id);
            }
            cached = list.ToArray();
            perChar[slot] = cached;
            return cached;
        }
    }

    static LastNightMainOptionOverride[]? SetMainOption(LastNightMainOptionOverride[]? current, long equipmentId, LastNightSwitchableMainOption? alt)
    {
        int existing = -1;
        if (current != null)
            for (int i = 0; i < current.Length; i++)
                if (current[i].Equipment == equipmentId) { existing = i; break; }
        if (alt == null)
        {
            if (existing < 0) return current;
            if (current!.Length == 1) return null;
            var reduced = new LastNightMainOptionOverride[current.Length - 1];
            if (existing > 0) Array.Copy(current, 0, reduced, 0, existing);
            if (existing + 1 < current.Length) Array.Copy(current, existing + 1, reduced, existing, current.Length - existing - 1);
            return reduced;
        }
        var entry = new LastNightMainOptionOverride(equipmentId, alt.GroupId, alt.AlternateOptionId);
        if (current == null || current.Length == 0) return [entry];
        if (existing >= 0)
        {
            var replaced = (LastNightMainOptionOverride[])current.Clone();
            replaced[existing] = entry;
            return replaced;
        }
        var added = new LastNightMainOptionOverride[current.Length + 1];
        int insertAt = 0;
        while (insertAt < current.Length && current[insertAt].Equipment < equipmentId) insertAt++;
        if (insertAt > 0) Array.Copy(current, 0, added, 0, insertAt);
        added[insertAt] = entry;
        if (insertAt < current.Length) Array.Copy(current, insertAt, added, insertAt + 1, current.Length - insertAt);
        return added;
    }

    static bool HasMainOption(LastNightPlan plan, long equipmentId)
    {
        var opts = plan.MainOptions;
        if (opts == null) return false;
        for (int i = 0; i < opts.Length; i++) if (opts[i].Equipment == equipmentId) return true;
        return false;
    }

    static LastNightPlan ToggleMainOption(LastNightPlan parent, long equipmentId, LastNightSwitchableMainOption sw, bool copyOnWrite)
    {
        var nextOptions = HasMainOption(parent, equipmentId)
            ? SetMainOption(parent.MainOptions, equipmentId, null)
            : SetMainOption(parent.MainOptions, equipmentId, sw);
        return copyOnWrite
            ? new LastNightPlan(parent.Fighters, parent.Loadouts) { MainOptions = nextOptions }
            : parent.Copy() with { MainOptions = nextOptions };
    }

    static LastNightPlan CloneWithFighters(NeighborContext ctx, LastNightPlan parent, long[] fighters, bool copyOnWrite)
    {
        var pruned = ctx.PruneMainOptions(parent.MainOptions, fighters, parent.Loadouts);
        return copyOnWrite
            ? new LastNightPlan(fighters, parent.Loadouts) { MainOptions = pruned }
            : parent.Copy() with { Fighters = fighters, MainOptions = pruned };
    }

    static LastNightPlan MoveEquipment(NeighborContext ctx, LastNightPlan parent, int charIdx, int donorIdx, int slot, long item, long donorItem, bool copyOnWrite, LastNightSwitchableMainOption? altForItem = null)
    {
        long oldItem = parent.Loadouts[charIdx].Equipment[slot];
        var nextOptions = parent.MainOptions;
        if (nextOptions is { Length: > 0 })
        {
            if (oldItem != 0 && oldItem != item) nextOptions = SetMainOption(nextOptions, oldItem, null);
            if (item != 0 && altForItem == null) nextOptions = SetMainOption(nextOptions, item, null);
        }
        if (altForItem != null && item != 0)
            nextOptions = SetMainOption(nextOptions, item, altForItem);
        if (copyOnWrite)
        {
            var loads = (LastNightLoadout[])parent.Loadouts.Clone();
            if (donorIdx >= 0)
            {
                var deq = (long[])loads[donorIdx].Equipment.Clone();
                deq[slot] = donorItem;
                loads[donorIdx] = loads[donorIdx] with { Equipment = deq };
            }
            var eq = (long[])loads[charIdx].Equipment.Clone();
            eq[slot] = item;
            loads[charIdx] = loads[charIdx] with { Equipment = eq };
            return new LastNightPlan(parent.Fighters, loads) { MainOptions = nextOptions };
        }
        var plan = parent.Copy();
        if (donorIdx >= 0) plan.Loadouts[donorIdx].Equipment[slot] = donorItem;
        plan.Loadouts[charIdx].Equipment[slot] = item;
        return plan with { MainOptions = nextOptions };
    }

    static long[] MoveElement(long[] source, int from, int to)
    {
        int n = source.Length;
        var dest = new long[n];
        long moved = source[from];
        if (from < to)
        {
            if (from > 0) Array.Copy(source, 0, dest, 0, from);
            Array.Copy(source, from + 1, dest, from, to - from);
            dest[to] = moved;
            if (to + 1 < n) Array.Copy(source, to + 1, dest, to + 1, n - to - 1);
        }
        else
        {
            if (to > 0) Array.Copy(source, 0, dest, 0, to);
            dest[to] = moved;
            Array.Copy(source, to, dest, to + 1, from - to);
            if (from + 1 < n) Array.Copy(source, from + 1, dest, from + 1, n - from - 1);
        }
        return dest;
    }

    static long[] InsertElement(long[] source, int slot, long value)
    {
        var dest = new long[source.Length + 1];
        if (slot > 0) Array.Copy(source, 0, dest, 0, slot);
        dest[slot] = value;
        if (slot < source.Length) Array.Copy(source, slot, dest, slot + 1, source.Length - slot);
        return dest;
    }

    static long[] RemoveElement(long[] source, int slot)
    {
        var dest = new long[source.Length - 1];
        if (slot > 0) Array.Copy(source, 0, dest, 0, slot);
        if (slot + 1 < source.Length) Array.Copy(source, slot + 1, dest, slot, source.Length - slot - 1);
        return dest;
    }

    static (Dictionary<long, int> LoadoutByChar, Dictionary<long, int>[] DonorBySlot, long[] FrontChars) IndexParent(NeighborContext ctx, LastNightPlan parent)
    {
        var loadoutByChar = new Dictionary<long, int>(parent.Loadouts.Length);
        var donorBySlot = new Dictionary<long, int>[LastNightInputs.EquipmentSlots];
        for (int s = 0; s < LastNightInputs.EquipmentSlots; s++) donorBySlot[s] = new Dictionary<long, int>();
        for (int i = 0; i < parent.Loadouts.Length; i++)
        {
            var load = parent.Loadouts[i];
            loadoutByChar.Add(load.Character, i);
            var eq = load.Equipment;
            for (int s = 0; s < LastNightInputs.EquipmentSlots; s++)
                if (eq[s] != 0) donorBySlot[s][eq[s]] = i;
        }
        var frontSet = new HashSet<long>();
        foreach (long cid in parent.Fighters)
            if (ctx.OwnerByCostume.TryGetValue(cid, out long ch)) frontSet.Add(ch);
        var frontChars = frontSet.ToArray();
        Array.Sort(frontChars);
        return (loadoutByChar, donorBySlot, frontChars);
    }

    // New runs give order, composition and EVERY frontline equipment slot an
    // opportunity within one short slice. Previously thousands of costume
    // replacements delayed the first equipment candidate for many minutes.
    // The schedule version preserves older checkpoint cursor interpretation.
    static IEnumerable<LastNightPlan> BalancedNeighbors(LastNightInputs inputs, LastNightPlan parent, int skip, CancellationToken token) =>
        BalancedNeighborsFast(inputs, new NeighborContext(inputs), parent, skip, copyOnWrite: false, token);

    struct EquipStream
    {
        public int CharIdx, Slot, ItemCursor;
        public long Character;
        public long OldItem;
        public long[] Allowed;
        public Dictionary<long, int> Donors;
        public bool PendingToggleCurrent;
        public LastNightSwitchableMainOption? CurrentSwitchable;
        public bool PendingAltVariant;
        public LastNightSwitchableMainOption? PendingAltSwitchable;
        public long PendingReplacement;
        public bool PendingZero;
        public int PendingDonorIdx;
        public long PendingItem;
    }

    internal static IEnumerable<LastNightPlan> BalancedNeighborsFast(LastNightInputs inputs, NeighborContext ctx, LastNightPlan parent, int skip, bool copyOnWrite, CancellationToken token)
    {
        int index = 0;
        var order = parent.Fighters;
        int n = order.Length;
        var used = new HashSet<long>(order);
        var (loadoutByChar, donorBySlot, frontChars) = IndexParent(ctx, parent);
        var unusedCostumes = new List<long>(ctx.SortedCostumes.Length);
        for (int i = 0; i < ctx.SortedCostumes.Length; i++)
            if (!used.Contains(ctx.SortedCostumes[i].Id)) unusedCostumes.Add(ctx.SortedCostumes[i].Id);

        // Source IDs: 0 = Orders, 1 = Costumes, 2 = Removals, 3+ = Equipment(c, slot).
        int equipCount = frontChars.Length * LastNightInputs.EquipmentSlots;
        var equips = new EquipStream[equipCount];
        int eIdx = 0;
        for (int c = 0; c < frontChars.Length; c++)
        {
            long ch = frontChars[c];
            int charIdx = loadoutByChar[ch];
            var eq = parent.Loadouts[charIdx].Equipment;
            for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
            {
                bool canToggle = ctx.TryGetEligibleSwitchable(eq[slot], ch, order, out var currentSw);
                equips[eIdx++] = new EquipStream
                {
                    CharIdx = charIdx,
                    Character = ch,
                    Slot = slot,
                    OldItem = eq[slot],
                    Allowed = ctx.GetAllowed(ch, slot),
                    Donors = donorBySlot[slot],
                    PendingToggleCurrent = canToggle,
                    CurrentSwitchable = canToggle ? currentSw : null
                };
            }
        }

        int totalSources = 3 + equipCount;
        var active = new int[totalSources];
        for (int i = 0; i < totalSources; i++) active[i] = i;
        int activeCount = totalSources;

        // Orders cursor state
        int ordFrom = 0, ordTo = 0;
        // Costumes cursor state (phase 0 = replace 0..n-1, phase 1 = insert 0..n)
        int cosIdx = 0, cosPhase = 0, cosSlot = 0;
        bool canInsert = n < inputs.MaxFighters;
        // Removals cursor state
        int remSlot = n > 1 ? 0 : n;

        while (activeCount > 0)
        {
            for (int a = 0; a < activeCount;)
            {
                token.ThrowIfCancellationRequested();
                int src = active[a];
                bool produced = false;
                LastNightPlan? plan = null;
                bool emit = index >= skip;

                if (src == 0)
                {
                    while (ordFrom < n)
                    {
                        if (ordFrom != ordTo)
                        {
                            if (emit) plan = CloneWithFighters(ctx, parent, MoveElement(order, ordFrom, ordTo), copyOnWrite);
                            produced = true;
                            if (++ordTo >= n) { ordTo = 0; ordFrom++; }
                            break;
                        }
                        if (++ordTo >= n) { ordTo = 0; ordFrom++; }
                    }
                }
                else if (src == 1)
                {
                    if (cosIdx < unusedCostumes.Count)
                    {
                        long cid = unusedCostumes[cosIdx];
                        if (cosPhase == 0)
                        {
                            if (emit)
                            {
                                var changed = (long[])order.Clone();
                                changed[cosSlot] = cid;
                                plan = CloneWithFighters(ctx, parent, changed, copyOnWrite);
                            }
                            produced = true;
                            if (++cosSlot >= n)
                            {
                                cosSlot = 0;
                                if (canInsert) cosPhase = 1; else cosIdx++;
                            }
                        }
                        else
                        {
                            if (emit) plan = CloneWithFighters(ctx, parent, InsertElement(order, cosSlot, cid), copyOnWrite);
                            produced = true;
                            if (++cosSlot > n) { cosSlot = 0; cosPhase = 0; cosIdx++; }
                        }
                    }
                }
                else if (src == 2)
                {
                    if (remSlot < n)
                    {
                        if (emit) plan = CloneWithFighters(ctx, parent, RemoveElement(order, remSlot), copyOnWrite);
                        produced = true;
                        remSlot++;
                    }
                }
                else
                {
                    int esIdx = src - 3;
                    var es = equips[esIdx];
                    if (es.PendingToggleCurrent)
                    {
                        es.PendingToggleCurrent = false;
                        if (emit) plan = ToggleMainOption(parent, es.OldItem, es.CurrentSwitchable!, copyOnWrite);
                        produced = true;
                    }
                    else if (es.PendingAltVariant)
                    {
                        es.PendingAltVariant = false;
                        if (emit) plan = MoveEquipment(ctx, parent, es.CharIdx, es.PendingDonorIdx, es.Slot, es.PendingItem, es.PendingReplacement, copyOnWrite, es.PendingAltSwitchable);
                        produced = true;
                    }
                    else if (es.PendingZero)
                    {
                        es.PendingZero = false;
                        if (emit) plan = MoveEquipment(ctx, parent, es.CharIdx, es.PendingDonorIdx, es.Slot, es.PendingItem, 0, copyOnWrite);
                        produced = true;
                    }
                    else
                    {
                        var allowed = es.Allowed;
                        while (es.ItemCursor < allowed.Length)
                        {
                            long item = allowed[es.ItemCursor++];
                            if (item == es.OldItem) continue;
                            int donorIdx = item == 0 ? -1 : (es.Donors.TryGetValue(item, out int di) ? di : -1);
                            long replacement = donorIdx >= 0 && es.OldItem != 0 && ctx.GearById[es.OldItem].Allows(parent.Loadouts[donorIdx].Character) ? es.OldItem : 0;
                            if (item != 0 && ctx.TryGetEligibleSwitchable(item, es.Character, order, out var altSw))
                            {
                                es.PendingAltVariant = true;
                                es.PendingAltSwitchable = altSw;
                                es.PendingDonorIdx = donorIdx;
                                es.PendingItem = item;
                                es.PendingReplacement = replacement;
                            }
                            if (donorIdx >= 0 && replacement != 0)
                            {
                                es.PendingZero = true;
                                es.PendingDonorIdx = donorIdx;
                                es.PendingItem = item;
                            }
                            if (emit) plan = MoveEquipment(ctx, parent, es.CharIdx, donorIdx, es.Slot, item, replacement, copyOnWrite);
                            produced = true;
                            break;
                        }
                    }
                    equips[esIdx] = es;
                }

                if (!produced)
                {
                    activeCount--;
                    if (a < activeCount) Array.Copy(active, a + 1, active, a, activeCount - a);
                    continue;
                }
                a++;
                if (index++ >= skip) yield return plan!;
            }
        }
    }

    static IEnumerable<LastNightPlan> Neighbors(LastNightInputs inputs, LastNightPlan parent, int skip, CancellationToken token) =>
        NeighborsFast(inputs, new NeighborContext(inputs), parent, skip, copyOnWrite: false, token);

    internal static IEnumerable<LastNightPlan> NeighborsFast(LastNightInputs inputs, NeighborContext ctx, LastNightPlan parent, int skip, bool copyOnWrite, CancellationToken token)
    {
        int cursor = 0;
        bool Next() { token.ThrowIfCancellationRequested(); return cursor++ >= skip; }
        long[] order = parent.Fighters;
        var used = new HashSet<long>(order);
        // Insertion moves can move a buffer before several attackers in one
        // step. Adjacent swaps alone make that ordinary improvement too costly.
        for (int from = 0; from < order.Length; from++)
        for (int to = 0; to < order.Length; to++)
        {
            if (from == to) continue;
            if (!Next()) continue;
            yield return CloneWithFighters(ctx, parent, MoveElement(order, from, to), copyOnWrite);
        }
        foreach (var costume in ctx.SortedCostumes)
        {
            token.ThrowIfCancellationRequested();
            if (used.Contains(costume.Id)) continue;
            for (int slot = 0; slot < order.Length; slot++)
            {
                if (!Next()) continue;
                var changed = (long[])order.Clone(); changed[slot] = costume.Id;
                yield return CloneWithFighters(ctx, parent, changed, copyOnWrite);
            }
            if (order.Length < inputs.MaxFighters)
                for (int slot = 0; slot <= order.Length; slot++)
                {
                    if (!Next()) continue;
                    yield return CloneWithFighters(ctx, parent, InsertElement(order, slot, costume.Id), copyOnWrite);
                }
        }
        if (order.Length > 1)
            for (int slot = 0; slot < order.Length; slot++)
            {
                if (!Next()) continue;
                yield return CloneWithFighters(ctx, parent, RemoveElement(order, slot), copyOnWrite);
            }
        var (loadoutByChar, donorBySlot, frontChars) = IndexParent(ctx, parent);
        for (int c = 0; c < frontChars.Length; c++)
        {
            long character = frontChars[c];
            int charIdx = loadoutByChar[character];
            for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
            {
                long old = parent.Loadouts[charIdx].Equipment[slot];
                if (old != 0 && ctx.TryGetEligibleSwitchable(old, character, order, out var currentSw))
                {
                    if (Next()) yield return ToggleMainOption(parent, old, currentSw, copyOnWrite);
                }
                var donors = donorBySlot[slot];
                var allowed = ctx.GetAllowed(character, slot);
                for (int k = 0; k < allowed.Length; k++)
                {
                    long item = allowed[k];
                    token.ThrowIfCancellationRequested();
                    if (item == old) continue;
                    // The whole character changes loadout, never an individual
                    // costume. Transfer equipment physically, with a legal swap
                    // when possible, rather than duplicating a donor's item.
                    int donorIdx = item == 0 ? -1 : (donors.TryGetValue(item, out int di) ? di : -1);
                    long replacement = donorIdx >= 0 && old != 0 && ctx.GearById[old].Allows(parent.Loadouts[donorIdx].Character) ? old : 0;
                    if (Next()) yield return MoveEquipment(ctx, parent, charIdx, donorIdx, slot, item, replacement, copyOnWrite);
                    if (item != 0 && ctx.TryGetEligibleSwitchable(item, character, order, out var altSw))
                    {
                        if (Next()) yield return MoveEquipment(ctx, parent, charIdx, donorIdx, slot, item, replacement, copyOnWrite, altSw);
                    }
                    // Sometimes leaving the donor empty is better than swapping
                    // (HP thresholds, buff conditions). Include that legal choice.
                    if (donorIdx >= 0 && replacement != 0)
                    {
                        if (Next()) yield return MoveEquipment(ctx, parent, charIdx, donorIdx, slot, item, 0, copyOnWrite);
                    }
                }
            }
        }
    }
}
