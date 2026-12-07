namespace Dustweave.LastNight;

public sealed record LastNightReadProjection(LastNightConfiguration Raw, LastNightConfiguration Effective,
    long[] InitializedCharacters, long[] AddedCheeringCostumes)
{
    public long[] UnavailableEquipment { get; init; } = [];
}

public static class LastNightReadProjector
{
    /// <summary>Build the native first-use/new-character projection locally.
    /// Existing mode loadouts, including deliberately empty slots, win over
    /// ordinary equipment. No game setter, refresh wrapper or save is involved.
    /// Call only after a successful authoritative read, never for a missing reply.</summary>
    public static LastNightReadProjection Project(LastNightConfiguration raw,
        LastNightCostume[] ownedCostumes, LastNightLoadout[] ordinaryLoadouts, LastNightEquipment[] equipment,
        IReadOnlySet<long>? completeInventoryEquipment = null)
    {
        if (ownedCostumes.Length == 0 || ordinaryLoadouts.Length == 0 ||
            ownedCostumes.Any(c => c.Id <= 0 || c.Character <= 0) ||
            ownedCostumes.Select(c => c.Id).Distinct().Count() != ownedCostumes.Length ||
            ordinaryLoadouts.Select(c => c.Character).Distinct().Count() != ordinaryLoadouts.Length ||
            ordinaryLoadouts.Any(c => c.Character <= 0 || c.ConnectPotentialCostume < 0 || c.Equipment.Length != LastNightInputs.EquipmentSlots))
            throw new InvalidDataException("lastnight.inventory_incomplete");
        var costumes = ownedCostumes.ToDictionary(c => c.Id);
        var ordinary = ordinaryLoadouts.ToDictionary(c => c.Character);
        if (costumes.Values.Any(c => !ordinary.ContainsKey(c.Character)) || ordinary.Keys.Any(c => !costumes.Values.Any(v => v.Character == c)))
            throw new InvalidDataException("lastnight.inventory_incomplete");
        if (equipment.Any(e => e.Id <= 0 || e.Slot is < 0 or >= LastNightInputs.EquipmentSlots) ||
            equipment.Select(e => e.Id).Distinct().Count() != equipment.Length)
            throw new InvalidDataException("lastnight.inventory_incomplete");
        var gear = equipment.ToDictionary(e => e.Id);
        if (completeInventoryEquipment != null && gear.Keys.Any(id => !completeInventoryEquipment.Contains(id)))
            throw new InvalidDataException("lastnight.inventory_incomplete");
        void Item(long id, long character, int slot, HashSet<long> allocated)
        {
            if (id == 0) return;
            if (!gear.TryGetValue(id, out var e) || e.Slot != slot || !e.Allows(character) || !allocated.Add(id))
                throw new InvalidDataException("lastnight.equipment_conflict");
        }
        // Validate ordinary ownership separately. Sharing an item between an
        // ordinary loadout and a mode loadout is legitimate; within either
        // configuration, using a physical item twice is not.
        var ordinaryUsed = new HashSet<long>();
        foreach (var loadout in ordinaryLoadouts)
            for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++) Item(loadout.Equipment[slot], loadout.Character, slot, ordinaryUsed);

        if (raw.DeckInfo.Select(c => c.InvenIndex).Distinct().Count() != raw.DeckInfo.Length ||
            raw.DeckInfo.Any(c => c.PlayType is not (0 or 1) || !costumes.TryGetValue(c.InvenIndex, out var owned) || owned.Character != c.CharInvenIndex) ||
            raw.ContentsItemInfo.Select(c => c.CharInvenIndex).Distinct().Count() != raw.ContentsItemInfo.Length ||
            raw.ContentsItemInfo.Any(c => !ordinary.ContainsKey(c.CharInvenIndex) || c.ConnectPotentialCostume < 0))
            throw new InvalidDataException("lastnight.native_deck_invalid");
        var modeUsed = new HashSet<long>();
        var unavailable = new HashSet<long>();
        var rows = raw.ContentsItemInfo.Select(Clone).ToList();
        foreach (var row in rows)
        {
            if (row.EquipInfo.Select(e => e.EquipType).Distinct().Count() != row.EquipInfo.Length ||
                row.EquipInfo.Any(e => e.EquipType is < 0 or >= LastNightInputs.EquipmentSlots))
                throw new InvalidDataException("lastnight.native_equipment_invalid");
            for (int slot = 0; slot < row.EquipInfo.Length; slot++)
            {
                var item = row.EquipInfo[slot];
                // Native mode equipment lookup returns null for a deleted
                // physical item. Only a complete accepted inventory can prove
                // this; a filtered candidate list or missing reply cannot.
                if (item.EquipInvenIndex > 0 && completeInventoryEquipment != null &&
                    !completeInventoryEquipment.Contains(item.EquipInvenIndex))
                {
                    unavailable.Add(item.EquipInvenIndex);
                    row.EquipInfo[slot] = item with { EquipInvenIndex = 0 };
                }
                else Item(item.EquipInvenIndex, row.CharInvenIndex, item.EquipType, modeUsed);
            }
        }
        var nativeCharacters = raw.ContentsItemInfo.Select(c => c.CharInvenIndex).ToHashSet();
        var initialized = ordinaryLoadouts.Where(c => !nativeCharacters.Contains(c.Character)).OrderBy(c => c.Character).ToArray();
        foreach (var loadout in initialized)
        {
            var projected = new LastNightEquipmentRow[LastNightInputs.EquipmentSlots];
            for (int slot = 0; slot < projected.Length; slot++)
            {
                long id = loadout.Equipment[slot];
                // This is the native new-character rule. An ordinary item
                // already used in the mode stays with its current mode owner.
                if (id != 0 && !modeUsed.Add(id)) id = 0;
                projected[slot] = new(slot, id);
            }
            rows.Add(new(loadout.Character, loadout.ConnectPotentialCostume, projected));
        }
        var presentCostumes = raw.DeckInfo.Select(c => c.InvenIndex).ToHashSet();
        var added = ownedCostumes.Where(c => !presentCostumes.Contains(c.Id)).OrderBy(c => c.Id).ToArray();
        var effective = new LastNightConfiguration(raw.DeckInfo.Select(c => c with { }).Concat(
            added.Select(c => new LastNightDeckRow(1, c.Id, c.Character))).ToArray(), rows.ToArray());
        var rawCopy = new LastNightConfiguration(raw.DeckInfo.Select(c => c with { }).ToArray(), raw.ContentsItemInfo.Select(Clone).ToArray());
        return new(rawCopy, effective, initialized.Select(c => c.Character).ToArray(), added.Select(c => c.Id).ToArray())
            { UnavailableEquipment = unavailable.Order().ToArray() };
    }

    static LastNightCharacterRow Clone(LastNightCharacterRow row) => row with { EquipInfo = row.EquipInfo.Select(e => e with { }).ToArray() };
}
