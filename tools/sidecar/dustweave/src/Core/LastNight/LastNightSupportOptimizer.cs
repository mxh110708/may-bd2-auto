namespace Dustweave.LastNight;

// A missing domain locks the slot. Frontline domains can describe a proposed
// allocation, but the coordinator must settle the WHOLE resulting frontline
// before accepting it; this growth optimizer cannot prove combat independence.
public sealed record LastNightSlotDomain(long Character, int Slot, long[] Equipment);
public sealed record LastNightSupportResult(LastNightPlan Plan, LastNightSupportScore Before,
    LastNightSupportScore After, bool ProvenOptimal, long? UpperBoundHundredths);

public static class LastNightSupportOptimizer
{
    private sealed record Bucket(int Id, int Slot, long Points, long[] Equipment, long[] Characters);
    private sealed record Choice(long Character, int Slot, int Bucket, long Points);

    public static LastNightSupportResult Optimize(LastNightInputs inputs, LastNightPlan frontline,
        IReadOnlyList<LastNightSlotDomain> domains, double seconds = 10, CancellationToken token = default)
    {
        inputs.Validate(frontline);
        if (!double.IsFinite(seconds) || seconds <= 0 || seconds > 300) throw new ArgumentOutOfRangeException(nameof(seconds));
        token.ThrowIfCancellationRequested();
        var before = LastNightSupportScoring.Evaluate(inputs, frontline);
        var characters = inputs.Characters.ToDictionary(x => x.Id);
        var gear = inputs.Equipment.ToDictionary(x => x.Id);
        var loadouts = frontline.Loadouts.ToDictionary(x => x.Character);
        var free = new Dictionary<(long, int), LastNightSlotDomain>();
        foreach (var domain in domains)
        {
            if (!characters.ContainsKey(domain.Character) || domain.Slot is < 0 or >= LastNightInputs.EquipmentSlots ||
                !free.TryAdd((domain.Character, domain.Slot), domain) || domain.Equipment.Distinct().Count() != domain.Equipment.Length ||
                domain.Equipment.Any(id => id != 0 && (!gear.TryGetValue(id, out var e) || e.Slot != domain.Slot || !e.Allows(domain.Character))) ||
                !domain.Equipment.Contains(loadouts[domain.Character].Equipment[domain.Slot]))
                throw new InvalidDataException("lastnight.slot_domain_invalid");
        }
        var fixedGear = loadouts.Values.SelectMany(l => l.Equipment.Select((id, slot) => (l.Character, id, slot)))
            .Where(x => x.id != 0 && !free.ContainsKey((x.Character, x.slot))).Select(x => x.id).ToHashSet();
        var rowsByCharacter = before.Rows.ToDictionary(x => x.Character);
        // Equal growth alone is insufficient: exclusives and certified frontline
        // domains can differ. Group only items with identical feasible recipients.
        // This removes interchangeable-item symmetry without relaxing ownership.
        var recipients = free.Values.SelectMany(d => d.Equipment.Where(id => id != 0 && !fixedGear.Contains(id))
            .Select(id => (id, d.Character))).GroupBy(x => x.id)
            .Select(g => new { Item = gear[g.Key], Characters = g.Select(x => x.Character).Order().ToArray() });
        var buckets = recipients.GroupBy(x => (x.Item.Slot, x.Item.GrowthPoints, Recipients: string.Join(",", x.Characters)))
            .OrderBy(g => g.Key.Slot).ThenBy(g => g.Key.GrowthPoints).ThenBy(g => g.Key.Recipients, StringComparer.Ordinal)
            .Select((g, i) => new Bucket(i, g.Key.Slot, g.Key.GrowthPoints, g.Select(x => x.Item.Id).Order().ToArray(), g.First().Characters)).ToArray();
        var choices = buckets.SelectMany(b => b.Characters.Select(c => new Choice(c, b.Slot, b.Id, b.Points))).ToArray();
        // Include zero-support characters when explicitly given a domain: moving
        // their unlocked equipment can make it available to cheering characters.
        var subjects = inputs.Characters.Where(c => rowsByCharacter[c.Id].CheeringCostumes > 0).OrderBy(c => c.Id).ToArray();
        if (choices.Length == 0 || subjects.Length == 0)
            return new(frontline.Copy(), before, before, true, before.BonusHundredths);
        int variables = choices.Length + subjects.Length;
        var objective = new double[variables]; var upper = Enumerable.Repeat(1d, variables).ToArray(); var initial = new double[variables];
        var rows = new List<IReadOnlyDictionary<int, double>>(); var lower = new List<double>(); var caps = new List<double>();
        void Constraint(Dictionary<int, double> coefficients, double min, double max) { rows.Add(coefficients); lower.Add(min); caps.Add(max); }
        foreach (var group in choices.Select((x, i) => (x, i)).GroupBy(x => (x.x.Character, x.x.Slot)))
        {
            bool emptyAllowed = free[group.Key].Equipment.Contains(0);
            Constraint(group.ToDictionary(x => x.i, _ => 1d), emptyAllowed ? 0 : 1, 1);
        }
        foreach (var group in choices.Select((x, i) => (x, i)).GroupBy(x => x.x.Bucket))
            Constraint(group.ToDictionary(x => x.i, _ => 1d), 0, buckets[group.Key].Equipment.Length);
        for (int i = 0; i < choices.Length; i++)
            initial[i] = buckets[choices[i].Bucket].Equipment.Contains(loadouts[choices[i].Character].Equipment[choices[i].Slot]) ? 1 : 0;
        for (int i = 0; i < subjects.Length; i++)
        {
            var subject = subjects[i]; int q = choices.Length + i;
            long fixedPoints = subject.BaseGrowthPoints;
            for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
            {
                long id = loadouts[subject.Id].Equipment[slot];
                if (id != 0 && !free.ContainsKey((subject.Id, slot))) fixedPoints = checked(fixedPoints + gear[id].GrowthPoints);
            }
            var candidates = choices.Select((x, j) => (x, j)).Where(x => x.x.Character == subject.Id).ToArray();
            long maxPoints = fixedPoints;
            foreach (var slot in candidates.GroupBy(x => x.x.Slot)) maxPoints = checked(maxPoints + slot.Max(x => x.x.Points));
            // Keep every coefficient an exactly representable integer. Current
            // client growth totals are Int32; accepting unbounded synthetic
            // doubles would hide a broken capture/model rather than fix it.
            if (maxPoints > int.MaxValue) throw new InvalidDataException("lastnight.growth_out_of_range");
            upper[q] = maxPoints / inputs.GrowthPointsPerBonusHundredth;
            objective[q] = -rowsByCharacter[subject.Id].CheeringCostumes;
            initial[q] = rowsByCharacter[subject.Id].GrowthPoints / inputs.GrowthPointsPerBonusHundredth;
            var coefficients = candidates.ToDictionary(x => x.j, x => (double)x.x.Points);
            coefficients[q] = -inputs.GrowthPointsPerBonusHundredth;
            // q = floor((fixed + chosen points) / divisor), exactly, including
            // remainders carried across all five slots of the same character.
            Constraint(coefficients, -fixedPoints, inputs.GrowthPointsPerBonusHundredth - 1d - fixedPoints);
        }
        var result = DailyLinearOptimizer.SolveSparse(objective, upper, rows, lower, caps, true, seconds,
            () => token.ThrowIfCancellationRequested(), initial: initial)
            ?? throw new InvalidDataException("lastnight.support_no_solution");
        var plan = frontline.Copy(); var selected = plan.Loadouts.ToDictionary(x => x.Character);
        foreach (var d in free.Values) selected[d.Character].Equipment[d.Slot] = 0;
        foreach (var group in choices.Select((x, i) => (x, i)).Where(p => result.Values[p.i] == 1).GroupBy(p => p.x.Bucket))
        {
            var available = new SortedSet<long>(buckets[group.Key].Equipment);
            // Preserve the incumbent physical item where it remains in the
            // selected equivalence class, then assign unused items stably.
            var pending = new List<Choice>();
            foreach (var (choice, _) in group.OrderBy(p => p.x.Character))
            {
                long original = loadouts[choice.Character].Equipment[choice.Slot];
                if (original != 0 && available.Remove(original)) selected[choice.Character].Equipment[choice.Slot] = original;
                else pending.Add(choice);
            }
            foreach (var choice in pending)
            {
                if (available.Count == 0) throw new InvalidDataException("lastnight.equipment_conflict");
                long id = available.Min; available.Remove(id); selected[choice.Character].Equipment[choice.Slot] = id;
            }
        }
        inputs.Validate(plan);
        foreach (var d in free.Values)
            if (!d.Equipment.Contains(selected[d.Character].Equipment[d.Slot])) throw new InvalidDataException("lastnight.slot_domain_invalid");
        var after = LastNightSupportScoring.Evaluate(inputs, plan);
        long fromVariables = 0;
        for (int i = 0; i < subjects.Length; i++)
            fromVariables = checked(fromVariables + (long)result.Values[choices.Length + i] * rowsByCharacter[subjects[i].Id].CheeringCostumes);
        if (fromVariables != after.BonusHundredths || after.BonusHundredths < before.BonusHundredths)
            throw new InvalidDataException("lastnight.support_score_mismatch");
        // A feasible time-limited search is labelled as such, not as a proof of
        // global optimality. The same exact scorer is used for every candidate.
        long? bound = result.Optimal ? after.BonusHundredths : result.Bound is { } b && -b < long.MaxValue ? (long)Math.Ceiling(-b) : null;
        return new(plan, before, after, result.Optimal, bound);
    }
}
