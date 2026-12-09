namespace Dustweave.LastNight;

public sealed record LastNightActorDamage(long Costume, decimal TotalDamage);

/// <summary>Totals retain integer sums across the same deterministic sample
/// set. Divide only for display, so independently rounded actor averages cannot
/// disagree with the reported team average.</summary>
public sealed record LastNightBattleEvaluation(int Samples, long MinimumDamage, long MaximumDamage,
    LastNightActorDamage[] Actors)
{
    // Diagnostic only. Old persisted results legitimately have zero here.
    public int KernelRuns { get; init; }
    public decimal TotalDamage
    {
        get
        {
            decimal sum = 0m;
            for (int i = 0; i < Actors.Length; i++) sum = checked(sum + Actors[i].TotalDamage);
            return sum;
        }
    }
    public decimal MeanDamage => TotalDamage / Samples;

    public void Validate(LastNightPlan plan)
    {
        if (Samples is < 1 or > 65536 || MinimumDamage < 0 || MaximumDamage < MinimumDamage ||
            Actors.Length != plan.Fighters.Length)
            throw new InvalidDataException("lastnight.evaluation_invalid");
        decimal total = 0m;
        for (int i = 0; i < Actors.Length; i++)
        {
            var a = Actors[i];
            if (a.Costume != plan.Fighters[i] || a.TotalDamage < 0 || a.TotalDamage != decimal.Truncate(a.TotalDamage))
                throw new InvalidDataException("lastnight.evaluation_invalid");
            total = checked(total + a.TotalDamage);
        }
        if (total < (decimal)MinimumDamage * Samples || total > (decimal)MaximumDamage * Samples)
            throw new InvalidDataException("lastnight.evaluation_invalid");
    }
}

public interface ILastNightSettlementEvaluator : ILastNightFrontlineEvaluator
{
    // Use exactly the same skill execution, arithmetic and sample set as
    // Evaluate. Cheering belongs inside each resolved hit, before final rounding.
    LastNightBattleEvaluation Settle(LastNightInputs inputs, LastNightPlan plan, double cheeringRatio, CancellationToken token);
}

public sealed record LastNightOptimizationResult(string Id, string Account, string Player, string Server,
    string Rules, string Inventory, string Evaluator, LastNightPlan Before, LastNightPlan Plan,
    LastNightBattleEvaluation? Baseline, LastNightBattleEvaluation Frontline,
    LastNightBattleEvaluation BeforeSupport, LastNightBattleEvaluation Final,
    LastNightSupportScore SupportBefore, LastNightSupportScore SupportAfter,
    bool SupportProvenOptimal, long? SupportUpperBoundHundredths)
{
    public bool SupportNeutralSlotsReviewed { get; init; }
}

/// <summary>Combines a completed frontline candidate with an independent exact
/// support assignment. Search progress and the best complete settlement are
/// separate incumbents: a stronger frontline is not necessarily a better total.</summary>
public static class LastNightResultBuilder
{
    public static Task<LastNightOptimizationResult> BuildAsync(LastNightInputs inputs, LastNightPlan baseline,
        LastNightSearchRecord search, ILastNightSettlementEvaluator evaluator,
        double supportSeconds = 10, CancellationToken token = default, LastNightPlan? supportSeed = null)
    {
        // Own arrays before running on the worker thread. UI-side plan changes
        // cannot change the candidate halfway through final verification.
        baseline = baseline.Copy();
        search = search with { Best = search.Best with { Plan = search.Best.Plan.Copy() } };
        supportSeed=supportSeed?.Copy();
        return Task.Run(() => Build(inputs, baseline, search, evaluator, supportSeconds, token, supportSeed), token);
    }

    public static Task<LastNightOptimizationResult> RefineSupportAsync(LastNightInputs inputs, LastNightPlan baseline,
        LastNightSearchRecord search, ILastNightSettlementEvaluator evaluator, LastNightPlan current,
        double seconds, CancellationToken token = default)
    {
        baseline = baseline.Copy(); current = current.Copy();
        return Task.Run(() =>
        {
            inputs.Validate(current);
            var front = evaluator.Settle(inputs, current.Copy(), 0, token); front.Validate(current);
            var pinned = search with { Best = new(current, front.MeanDamage,
                LastNightFrontlineSearch.CombatKey(inputs, current), current.Loadouts.Sum(l => l.Equipment.Count(id => id != 0))) };
            var result = Build(inputs, baseline, pinned, evaluator, seconds, token, current, false, true);
            if (!result.Plan.Fighters.SequenceEqual(current.Fighters) || !SameBattle(front, result.Frontline) ||
                result.SupportAfter.BonusHundredths < LastNightSupportScoring.Evaluate(inputs, current).BonusHundredths)
                throw new InvalidDataException("lastnight.support_changed_frontline");
            return result;
        }, token);
    }

    static LastNightOptimizationResult Build(LastNightInputs inputs, LastNightPlan baseline,
        LastNightSearchRecord search, ILastNightSettlementEvaluator evaluator, double seconds, CancellationToken token, LastNightPlan? supportSeed,
        bool refineRetained = true, bool supportOnly = false)
    {
        var budget = System.Diagnostics.Stopwatch.StartNew();
        inputs.Validate(baseline, allowEmptyFrontline: true);
        if (search.Account != inputs.Account || search.Player != inputs.Player || search.Server != inputs.Server ||
            search.Inventory != inputs.InventoryFingerprint || search.Rules != inputs.RulesFingerprint || search.Evaluator != evaluator.Identity)
            throw new InvalidDataException("lastnight.search_inputs_changed");
        var candidate = search.Best.Plan.Copy(); inputs.Validate(candidate);
        if (supportSeed != null) inputs.Validate(supportSeed);
        LastNightBattleEvaluation Settle(LastNightPlan plan, double ratio)
        {
            token.ThrowIfCancellationRequested();
            var result = evaluator.Settle(inputs, plan.Copy(), ratio, token);
            result.Validate(plan); return result;
        }
        var front = Settle(candidate, 0);
        if (front.MeanDamage != search.Best.Damage)
            throw new InvalidDataException("lastnight.frontline_score_mismatch");

        var owner = inputs.Costumes.ToDictionary(c => c.Id, c => c.Character);
        var frontCharacters = candidate.Fighters.Select(id => owner[id]).ToHashSet();
        // Remove combat-neutral exclusive main option overrides so we never
        // recommend switching an item's main option when it does not improve damage.
        if (candidate.MainOptions is { Length: > 0 })
        {
            var kept = candidate.NormalizedMainOptions.ToList();
            for (int i = kept.Count - 1; i >= 0; i--)
            {
                var removed = kept[i];
                kept.RemoveAt(i);
                var trial = candidate with { MainOptions = kept.Count > 0 ? kept.ToArray() : null };
                if (SameBattle(front, Settle(trial, 0))) candidate = trial;
                else kept.Insert(i, removed);
            }
        }
        // A prior result can contain equipment placed solely for cheering.
        // Do not freeze that equipment forever when it becomes the next seed.
        // Remove one item at a time, settling the combined team after each
        // accepted change; equal damage for one actor alone is not a proof.
        if (seconds >= 5)
            foreach (var load in candidate.Loadouts.Where(l => frontCharacters.Contains(l.Character)))
                for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
                {
                    if (load.Equipment[slot] == 0) continue;
                    long item = load.Equipment[slot];
                    var prevOptions = candidate.MainOptions;
                    load.Equipment[slot] = 0;
                    if (prevOptions is { Length: > 0 })
                    {
                        var filtered = prevOptions.Where(m => m.Equipment != item).ToArray();
                        candidate = candidate with { MainOptions = filtered.Length > 0 ? filtered : null };
                    }
                    if (!SameBattle(front, Settle(candidate, 0)))
                    {
                        load.Equipment[slot] = item;
                        candidate = candidate with { MainOptions = prevOptions };
                    }
                }
        // Empty search slots are available to BACKSTAGE allocation, not a
        // requirement to remain naked. A character on stage can still have
        // other costumes cheering. Only the search's occupied slots are fixed.
        var fixedSlots = candidate.Loadouts.Where(l => frontCharacters.Contains(l.Character))
            .SelectMany(l => l.Equipment.Select((id, slot) => (Key: (l.Character, slot), Id: id)))
            .Where(x => x.Id != 0).ToDictionary(x => x.Key, x => x.Id);
        bool SameFront(LastNightPlan plan) => SameBattle(front, Settle(plan, 0));
        // Retain legal prior allocations even when the frontline order or some
        // damage gear changed. Move physical items, never duplicate a donor.
        foreach (var seed in new[] { baseline, supportSeed }.OfType<LastNightPlan>())
        {
            var projected = seed.Copy() with
            {
                Fighters = candidate.Fighters.ToArray(),
                MainOptions = candidate.MainOptions is { Length: > 0 } ? candidate.MainOptions.ToArray() : null
            };
            var loads = projected.Loadouts.ToDictionary(l => l.Character);
            var reserved = fixedSlots.Values.ToHashSet();
            foreach (var load in projected.Loadouts)
                for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
                    if (reserved.Contains(load.Equipment[slot])) load.Equipment[slot] = 0;
            foreach (var (key, id) in fixedSlots) loads[key.Character].Equipment[key.slot] = id;
            inputs.Validate(projected);
            candidate = AdoptNeutralAllocation(inputs, candidate, projected, frontCharacters, fixedSlots.Keys.ToHashSet(), SameFront, token);
        }
        bool otherFront = refineRetained && seconds >= 5 && supportSeed != null &&
            LastNightFrontlineSearch.CombatKey(inputs, supportSeed) != LastNightFrontlineSearch.CombatKey(inputs, candidate);
        var support = CompleteSupport(inputs, candidate, frontCharacters, fixedSlots.Keys.ToHashSet(),
            Math.Max(.02, (seconds - budget.Elapsed.TotalSeconds) * (otherFront ? .5 : 1)), SameFront, token);
        var afterFront = Settle(support.Plan, 0);
        if (!SameBattle(front, afterFront))
            throw new InvalidDataException("lastnight.support_changed_frontline");
        var beforeSupport = Settle(candidate, (double)(support.Before.BonusHundredths / 10000m));
        var final = Settle(support.Plan, (double)(support.After.BonusHundredths / 10000m));
        if (beforeSupport.Samples != front.Samples || final.Samples != front.Samples || final.TotalDamage < beforeSupport.TotalDamage)
            throw new InvalidDataException("lastnight.settlement_model_mismatch");
        LastNightBattleEvaluation? before = null;
        if (baseline.Fighters.Length > 0)
        {
            var score = LastNightSupportScoring.Evaluate(inputs, baseline);
            before = Settle(baseline, (double)(score.BonusHundredths / 10000m));
        }
        var result = new LastNightOptimizationResult(Guid.NewGuid().ToString("N"), inputs.Account, inputs.Player, inputs.Server,
            inputs.RulesFingerprint, inputs.InventoryFingerprint, evaluator.Identity, baseline, support.Plan.Copy(),
            before, front, beforeSupport, final, support.Before, support.After, support.ProvenOptimal, support.UpperBoundHundredths)
            {SupportNeutralSlotsReviewed=seconds>=5};
        // Compare complete settlements under this exact evaluator, not cached
        // scores, frontline scores or a multiplied/rounded approximation. This
        // never rewinds the separate 400-minute search checkpoint.
        // Support-only work is anchored to the displayed complete plan. The
        // capture baseline is still shown and backed up, never selected as a
        // different team just because it scores more than this constrained run.
        foreach (var seed in (supportOnly ? new[] { supportSeed } : new[] { supportSeed, baseline })
            .OfType<LastNightPlan>().Where(p => p.Fighters.Length > 0))
        {
            var score = LastNightSupportScoring.Evaluate(inputs, seed);
            var settled = Settle(seed, (double)(score.BonusHundredths / 10000m));
            if (settled.MeanDamage <= result.Final.MeanDamage) continue;
            result = result with { Plan = seed.Copy(), Frontline = Settle(seed, 0), BeforeSupport = settled,
                Final = settled, SupportBefore = score, SupportAfter = score, SupportProvenOptimal = false,
                SupportUpperBoundHundredths = null, SupportNeutralSlotsReviewed=false };
        }
        // Refine the best TOTAL's own allocation too. Merely preserving it
        // while repeatedly solving only the best frontline leaves it stranded.
        double remaining = seconds - budget.Elapsed.TotalSeconds;
        if (otherFront && remaining >= .02)
        {
            var retained = supportSeed!;
            var retainedFront = Settle(retained, 0);
            var retainedSearch = search with { Best = new(retained, retainedFront.MeanDamage,
                LastNightFrontlineSearch.CombatKey(inputs, retained), retained.Loadouts.Sum(l => l.Equipment.Count(id => id != 0))) };
            var improved = Build(inputs, baseline, retainedSearch, evaluator, remaining, token, retained, false);
            if (improved.Final.TotalDamage > result.Final.TotalDamage ||
                improved.Final.TotalDamage == result.Final.TotalDamage && improved.Plan.Fingerprint == result.Plan.Fingerprint &&
                improved.SupportProvenOptimal && !result.SupportProvenOptimal)
                result = improved;
        }
        token.ThrowIfCancellationRequested();
        return result;
    }

    static bool SameBattle(LastNightBattleEvaluation a, LastNightBattleEvaluation b) =>
        a.Samples == b.Samples && a.TotalDamage == b.TotalDamage && a.Actors.SequenceEqual(b.Actors) &&
        a.MinimumDamage == b.MinimumDamage && a.MaximumDamage == b.MaximumDamage;

    static LastNightSupportResult CompleteSupport(LastNightInputs inputs, LastNightPlan candidate,
        HashSet<long> front, HashSet<(long Character, int Slot)> fixedSlots, double seconds,
        Func<LastNightPlan, bool> sameFront, CancellationToken token)
    {
        var clock = System.Diagnostics.Stopwatch.StartNew();
        LastNightSlotDomain[] Domains(bool includeFront) => inputs.Characters
            .SelectMany(c => Enumerable.Range(0, LastNightInputs.EquipmentSlots)
                .Where(slot => !front.Contains(c.Id) || includeFront && !fixedSlots.Contains((c.Id, slot)))
                .Select(slot => new LastNightSlotDomain(c.Id, slot, new[] { 0L }.Concat(inputs.Equipment
                    .Where(e => e.Slot == slot && e.Allows(c.Id)).Select(e => e.Id)).ToArray()))).ToArray();
        // The expanded assignment is a concrete proposal, not a claim that
        // every item in an empty slot is harmless (HP/targets/buffs can change).
        var proposed = LastNightSupportOptimizer.Optimize(inputs, candidate, Domains(true), seconds, token);
        if (sameFront(proposed.Plan)) return proposed;
        var accepted = AdoptNeutralAllocation(inputs, candidate, proposed.Plan, front, fixedSlots, sameFront, token);
        var remaining = seconds - clock.Elapsed.TotalSeconds;
        if (remaining > 0)
            accepted = LastNightSupportOptimizer.Optimize(inputs, accepted, Domains(false), remaining, token).Plan;
        // With every frontline slot fixed, disagreement is a real model bug.
        // It is different from a rejected optional frontline gear proposal.
        if (!sameFront(accepted)) throw new InvalidDataException("lastnight.support_changed_frontline");
        return new(accepted, proposed.Before, LastNightSupportScoring.Evaluate(inputs, accepted), false, proposed.UpperBoundHundredths);
    }

    static LastNightPlan AdoptNeutralAllocation(LastNightInputs inputs, LastNightPlan current, LastNightPlan proposed,
        HashSet<long> front, HashSet<(long Character, int Slot)> fixedSlots,
        Func<LastNightPlan, bool> sameFront, CancellationToken token)
    {
        long Bonus(LastNightPlan p) => LastNightSupportScoring.Evaluate(inputs, p).BonusHundredths;
        bool Accept(LastNightPlan p) => Bonus(p) >= Bonus(current) && sameFront(p);
        token.ThrowIfCancellationRequested();
        if (Accept(proposed)) return proposed.Copy();
        // Preserve the structurally independent backstage part first. Then
        // try concrete character allocations in both orders; each accepted
        // combined plan is validated and settled again, so interacting neutral
        // trials cannot accidentally become a damaging simultaneous change.
        var backstage = proposed.Copy();
        var original = current.Loadouts.ToDictionary(l => l.Character);
        var used = current.Loadouts.Where(l => front.Contains(l.Character)).SelectMany(l => l.Equipment).Where(id => id != 0).ToHashSet();
        foreach (var load in backstage.Loadouts)
            for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
                load.Equipment[slot] = front.Contains(load.Character) ? original[load.Character].Equipment[slot]
                    : used.Contains(load.Equipment[slot]) ? 0 : load.Equipment[slot];
        inputs.Validate(backstage);
        if (!sameFront(backstage)) throw new InvalidDataException("lastnight.support_changed_frontline");
        if (Bonus(backstage) >= Bonus(current)) current = backstage;
        var targets = proposed.Loadouts.Where(l => front.Contains(l.Character)).ToArray();
        foreach (var target in targets.Concat(targets.Reverse()))
        {
            token.ThrowIfCancellationRequested();
            var trial = current.Copy(); var load = trial.Loadouts.Single(l => l.Character == target.Character);
            for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
            {
                if (fixedSlots.Contains((target.Character, slot))) continue;
                long id = target.Equipment[slot];
                if (id != 0) foreach (var donor in trial.Loadouts)
                    if (donor.Equipment[slot] == id) donor.Equipment[slot] = 0;
                load.Equipment[slot] = id;
            }
            inputs.Validate(trial);
            if (Accept(trial)) current = trial;
        }
        return current;
    }

    public static void Store(string path, LastNightOptimizationResult result)
    {
        DailyJson.Write(path, result);
        var stored = DailyJson.TryRead<LastNightOptimizationResult>(path);
        if (stored == null || stored.Id != result.Id || stored.Plan.Fingerprint != result.Plan.Fingerprint ||
            stored.Final.TotalDamage != result.Final.TotalDamage) throw new IOException("lastnight.result_unreadable");
    }

    public static Task<LastNightSaveRecord> SaveAsync(string journalPath, LastNightInputs captured,
        LastNightOptimizationResult result, ILastNightSaveSession session, CancellationToken token = default) =>
        SaveAsync(journalPath, captured, result, session, applyMainOptions: false, token);

    public static async Task<LastNightSaveRecord> SaveAsync(string journalPath, LastNightInputs captured,
        LastNightOptimizationResult result, ILastNightSaveSession session, bool applyMainOptions, CancellationToken token = default)
    {
        if (captured.Account != result.Account || captured.Player != result.Player || captured.Server != result.Server ||
            captured.RulesFingerprint != result.Rules || captured.InventoryFingerprint != result.Inventory)
            throw new InvalidDataException("lastnight.result_inputs_changed");
        var save = new LastNightSave(journalPath);
        bool wantMainOptions = applyMainOptions && result.Plan.MainOptions is { Length: > 0 };
        var expectedTarget = wantMainOptions ? result.Plan : result.Plan.WithoutMainOptions();
        if (!File.Exists(journalPath)) save.Prepare(captured, result.Before, result.Plan, wantMainOptions);
        var record = save.Read();
        if (record.Account != result.Account || record.Player != result.Player || record.Server != result.Server ||
            record.Before.WithoutMainOptions().Fingerprint != result.Before.WithoutMainOptions().Fingerprint ||
            record.Target.Fingerprint != expectedTarget.Fingerprint || record.ApplyMainOptions != wantMainOptions)
            throw new InvalidOperationException("lastnight.another_save_pending");
        return await save.ContinueAsync(session, token).ConfigureAwait(false);
    }
}
