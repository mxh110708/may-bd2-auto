using System.Security.Cryptography;
using System.Text.Json;

namespace Dustweave.LastNight;

// The capture adapter supplies mode-specific growth points. These are not ATK,
// combat damage, ordinary equipment ownership or a translated display name.
// Character, costume and equipment Id values are native inventory Int64 IDs;
// ConnectPotentialCostume is the game's Int32 costume table ID.
public sealed record LastNightCharacter(long Id, long BaseGrowthPoints, int ConnectPotentialCostume);
public sealed record LastNightCostume(long Id, long Character);
public sealed record LastNightEquipment(long Id, int Slot, long GrowthPoints, long[] AllowedCharacters)
{
    public bool Allows(long character) => AllowedCharacters.Length == 0 || AllowedCharacters.Contains(character);
}
public sealed record LastNightLoadout(long Character, int ConnectPotentialCostume, long[] Equipment);
public sealed record LastNightPlan(long[] Fighters, LastNightLoadout[] Loadouts)
{
    public LastNightPlan Copy() => new(Fighters.ToArray(), Loadouts.Select(x => x with { Equipment = x.Equipment.ToArray() }).ToArray());
    public string Fingerprint => Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(new
    {
        Fighters,
        Loadouts = Loadouts.OrderBy(x => x.Character).ToArray()
    }))).ToLowerInvariant();
}

public sealed record LastNightInputs(string Account, string Player, string Server, string RulesFingerprint,
    string InventoryFingerprint, LastNightCharacter[] Characters, LastNightCostume[] Costumes,
    LastNightEquipment[] Equipment, int MaxFighters, int GrowthPointsPerBonusHundredth)
{
    public const int EquipmentSlots = 5;
    public void Validate()
    {
        if (new[] { Account, Player, Server, RulesFingerprint, InventoryFingerprint }.Any(string.IsNullOrWhiteSpace) ||
            MaxFighters < 1 || GrowthPointsPerBonusHundredth < 1 || Characters.Length == 0 || Costumes.Length == 0)
            throw new InvalidDataException("lastnight.inputs_incomplete");
        if (Characters.Any(x => x.Id <= 0 || x.BaseGrowthPoints < 0 || x.ConnectPotentialCostume < 0) ||
            Costumes.Any(x => x.Id <= 0) || Equipment.Any(x => x.Id <= 0 || x.Slot is < 0 or >= EquipmentSlots || x.GrowthPoints < 0 || x.AllowedCharacters.Any(c => c <= 0)) ||
            Characters.Select(x => x.Id).Distinct().Count() != Characters.Length ||
            Costumes.Select(x => x.Id).Distinct().Count() != Costumes.Length ||
            Equipment.Select(x => x.Id).Distinct().Count() != Equipment.Length)
            throw new InvalidDataException("lastnight.inputs_invalid");
        var characters = Characters.Select(x => x.Id).ToHashSet();
        if (Costumes.Any(x => !characters.Contains(x.Character)) || Characters.Any(x => !Costumes.Any(c => c.Character == x.Id)))
            throw new InvalidDataException("lastnight.costume_owner_missing");
    }

    public void Validate(LastNightPlan plan, bool allowEmptyFrontline = false)
    {
        new LastNightPlanValidator(this).Validate(plan, allowEmptyFrontline);
    }

    public bool SameActor(LastNightInputs other) => Account == other.Account && Player == other.Player && Server == other.Server;
    public bool SameResources(LastNightInputs other) => SameActor(other) && RulesFingerprint == other.RulesFingerprint && InventoryFingerprint == other.InventoryFingerprint;
}

// One validated inventory index per search slice. Rebuilding a several-thousand
// item dictionary for every candidate dominated the inexpensive battle cases.
// This does not weaken plan validation: every physical allocation is checked.
internal sealed class LastNightPlanValidator
{
    readonly int maxFighters;
    readonly Dictionary<long, int> profiles;
    readonly HashSet<long> costumes;
    readonly Dictionary<long, LastNightEquipment> gear;

    internal LastNightPlanValidator(LastNightInputs inputs)
    {
        inputs.Validate();
        maxFighters = inputs.MaxFighters;
        profiles = inputs.Characters.ToDictionary(c => c.Id, c => c.ConnectPotentialCostume);
        costumes = inputs.Costumes.Select(c => c.Id).ToHashSet();
        gear = inputs.Equipment.ToDictionary(e => e.Id);
    }

    internal void Validate(LastNightPlan plan, bool allowEmptyFrontline = false)
    {
        if ((!allowEmptyFrontline && plan.Fighters.Length < 1) || plan.Fighters.Length > maxFighters || plan.Fighters.Distinct().Count() != plan.Fighters.Length ||
            plan.Fighters.Any(id => !costumes.Contains(id)))
            throw new InvalidDataException("lastnight.frontline_invalid");
        if (plan.Loadouts.Length != profiles.Count || plan.Loadouts.Select(x => x.Character).Distinct().Count() != profiles.Count ||
            plan.Loadouts.Any(l => !profiles.ContainsKey(l.Character)))
            throw new InvalidDataException("lastnight.loadouts_incomplete");
        var used = new HashSet<long>();
        foreach (var loadout in plan.Loadouts)
        {
            // Growth profiles are specific to the chosen connected potential.
            // Changing it requires recapturing/rebuilding that profile first.
            if (loadout.Equipment.Length != LastNightInputs.EquipmentSlots || loadout.ConnectPotentialCostume != profiles[loadout.Character])
                throw new InvalidDataException("lastnight.loadout_profile_changed");
            for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
            {
                long id = loadout.Equipment[slot];
                if (id == 0) continue;
                if (!gear.TryGetValue(id, out var item) || item.Slot != slot || !item.Allows(loadout.Character) || !used.Add(id))
                    throw new InvalidDataException("lastnight.equipment_conflict");
            }
        }
    }

}

public sealed record LastNightSupportRow(long Character, int CheeringCostumes, long GrowthPoints, long BonusHundredths);
public sealed record LastNightSupportScore(LastNightSupportRow[] Rows)
{
    public long BonusHundredths => Rows.Aggregate(0L, (total, row) => checked(total + row.BonusHundredths));
    public decimal BonusPercent => BonusHundredths / 100m;
    public decimal Multiplier => 1m + BonusHundredths / 10000m;
}

public static class LastNightSupportScoring
{
    public static LastNightSupportScore Evaluate(LastNightInputs inputs, LastNightPlan plan)
    {
        inputs.Validate(plan);
        var front = plan.Fighters.ToHashSet();
        var counts = inputs.Costumes.Where(x => !front.Contains(x.Id)).GroupBy(x => x.Character).ToDictionary(g => g.Key, g => g.Count());
        var gear = inputs.Equipment.ToDictionary(x => x.Id);
        var loadouts = plan.Loadouts.ToDictionary(x => x.Character);
        return new(inputs.Characters.OrderBy(x => x.Id).Select(character =>
        {
            long points = character.BaseGrowthPoints;
            foreach (long id in loadouts[character.Id].Equipment.Where(id => id != 0)) points = checked(points + gear[id].GrowthPoints);
            int costumes = counts.GetValueOrDefault(character.Id);
            // Current client: truncate(growth * .001, 2) percent per costume.
            // Integer hundredths retain exactly the same boundary without a
            // different rounding convention in planning, preview or readback.
            long bonus = checked(points / inputs.GrowthPointsPerBonusHundredth * costumes);
            return new LastNightSupportRow(character.Id, costumes, points, bonus);
        }).ToArray());
    }
}
