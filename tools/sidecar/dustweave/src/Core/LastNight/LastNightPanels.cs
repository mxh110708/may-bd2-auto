using System.Globalization;
using System.Text.Json.Nodes;

namespace Dustweave.LastNight;

public readonly record struct LastNightPanel(double Health, double Attack, double Magic, double Defense,
    double MagicDefense, double CriticalChance, double CriticalDamage, double ElementDamage, double ElementResistance)
{
    public double this[int stat] => stat switch
    {
        0 => Health, 1 => Attack, 2 => Magic, 3 => Defense, 4 => MagicDefense,
        5 => CriticalChance, 6 => CriticalDamage, 7 => ElementDamage, 8 => ElementResistance,
        _ => throw new ArgumentOutOfRangeException(nameof(stat))
    };
    internal static LastNightPanel From(ReadOnlySpan<double> v) => new(v[0], v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8]);
    internal void CopyTo(Span<double> dest)
    {
        dest[0] = Health; dest[1] = Attack; dest[2] = Magic; dest[3] = Defense;
        dest[4] = MagicDefense; dest[5] = CriticalChance; dest[6] = CriticalDamage;
        dest[7] = ElementDamage; dest[8] = ElementResistance;
    }
}

public readonly record struct LastNightStatContribution(double Flat, double Percent);
public sealed record LastNightPanelDetail(int Stat, double Base, LastNightStatContribution Equipment,
    LastNightStatContribution Account, LastNightStatContribution Potential, LastNightStatContribution Awakening, double Value)
{
    public LastNightStatContribution World { get; init; }
}

/// <summary>Unbuffed battle panels for one captured account. Rules and item
/// options are compiled once; candidate evaluation does not parse JSON, fetch
/// the game, use combat power or invent a default collection bonus.</summary>
public sealed class LastNightPanels
{
    readonly record struct StatEntry(byte Slot, decimal Value);
    sealed record Character(long Id, int Element, int Potential, double[] Base,
        LastNightStatContribution[] PotentialStats, LastNightStatContribution[] Awake, LastNightStatContribution[] World,
        decimal[] FixedFlat, decimal[] FixedPercent, decimal[] BaseDec, double[] EmptyPanel);
    readonly Dictionary<long, Character> characters = [];
    readonly Dictionary<long, int> characterIndexById = [];
    readonly Character[] charactersByIndex;
    readonly Dictionary<long, LastNightEquipment> equipment;
    readonly Dictionary<long, int> equipmentIndexById = [];
    readonly LastNightEquipment[] equipmentByIndex;
    readonly Dictionary<(long Item, int Element), decimal[]> itemStats = [];
    readonly Dictionary<(long Item, int Element), decimal[]> altItemStats = [];
    readonly StatEntry[][][] sparseByElement = new StatEntry[5][][];
    readonly StatEntry[][][] altSparseByElement = new StatEntry[5][][];
    readonly LastNightSwitchableMainOption?[] switchableByIndex;
    readonly Dictionary<long, LastNightSwitchableMainOption> switchableById = [];
    readonly LastNightStatContribution[] account;
    readonly double attackMax;
    internal int CharacterCount => charactersByIndex.Length;
    internal int CharacterIndex(long id) => characterIndexById.TryGetValue(id, out int idx) ? idx : -1;
    internal IReadOnlyDictionary<long, LastNightSwitchableMainOption> SwitchableMainOptions => switchableById;
    internal bool TryGetSwitchable(long equipmentId, out LastNightSwitchableMainOption option) =>
        switchableById.TryGetValue(equipmentId, out option!);

    static readonly string[] BaseFields = ["healthValue", "physicalPowerValue", "magicPowerValue", "physicalDefenseValue",
        "magicDefenseValue", "criticalChanceValue", "criticalDamageRateValue", "elementPowerValue", "elementDefenseValue"];
    static readonly string[] GrowthFields = ["health", "physicalPower", "magicPower", "physicalDefense", "magicDefense",
        "criticalChance", "criticalDamageRate", "elementPowerValue", "elementDefenseValue"];

    public LastNightPanels(LastNightCapturedAccount capture)
    {
        var inputs = capture.State.Inputs; inputs.Validate();
        var tables = capture.Tables;
        Dictionary<int, JsonNode> Index(string name) => Table(tables, name).ToDictionary(r => I(r["id"]));
        Dictionary<(int, int), JsonNode> Groups(string name) => Table(tables, name).ToDictionary(r => (I(r["groupId"]), I(r["id"])));
        var charTable = Index("CharTable"); var growthTable = Index("CharGrowthTable"); var levels = Groups("CharLevelTable");
        var nodeGroups = Index("CostumeNodeGroupTable"); var nodes = Groups("CostumeNodeTable");
        var awakeRules = Index("CharAwakeTable"); var awakeGrowth = Index("CharAwakeGrowthTable"); var imprints = Index("CharImprintTable");
        var options = Groups("EquipmentOptionTable");
        var defaults = Table(tables, "BattleDefaultTable").Single(r => I(r["id"]) == 0);
        attackMax = D(defaults["AtkMax"] ?? defaults["atkMax"] ?? throw Missing("BattleDefaultTable.AtkMax"));
        if (attackMax <= 0) throw Missing("BattleDefaultTable.AtkMax");
        var components = Rows(capture.Inventory["components"]).ToDictionary(r => r["name"]!.ToString(), r => Rows(r["rows"]).ToArray());
        var rawCharacters = components["characters"].ToDictionary(r => N(r["invenIndex"]));
        var ownedCostumes = components["costume"];
        var ownedAwake = components["awake"].ToDictionary(r => I(r["uniqueCharId"]));
        account = AccountStats(capture.Inventory["accountStats"] ?? throw Missing("accountStats"));
        var worldContext = capture.Inventory["worldBuff"] ?? throw Missing("worldBuff; read the account again");
        int worldId = I(worldContext["eventId"] ?? throw Missing("worldBuff.eventId"));
        var worldRule = worldId == 0 ? null : Table(tables,"WorldBuffTable").Single(r => I(r["id"]) == worldId);
        equipment = inputs.Equipment.ToDictionary(e => e.Id);
        foreach (var profile in inputs.Characters)
        {
            var raw = rawCharacters[profile.Id]; var rule = charTable[I(raw["id"])];
            var growth = growthTable[I(rule["charGrowthId"])];
            var level = levels[(I(growth["charLevelGroupId"]), I(raw["level"]))];
            int unique = I(rule["uniqueCharId"]), element = I(rule["element"]);
            if (element is < 0 or > 4 || I(rule["type"]) != 0) throw Missing("CharTable.element/type");
            var basis = new double[9];
            for (int s = 0; s < 9; s++) basis[s] = BaseValue(s, rule, level);
            int connected = profile.ConnectPotentialCostume == 0 ? I(raw["connectPotentialCostume"]) : profile.ConnectPotentialCostume;
            var potential = new LastNightStatContribution[9];
            foreach (var costume in ownedCostumes)
            {
                int id = I(costume["id"]);
                if (nodeGroups.TryGetValue(id, out var group) && I(group["charUniqueId"]) != unique) continue;
                foreach (var nodeId in Rows(costume["potentialId"]))
                {
                    if (!nodes.TryGetValue((id, I(nodeId)), out var node)) throw Missing("CostumeNodeTable");
                    int type = I(node["nodeType"]);
                    // TotalWar uses purchased nodes even when their ordinary
                    // mode lock is set. Skill nodes belong to the skill compiler.
                    if (type == 2 || type == 1 && id == connected) Add(potential, I(node["statType"]), D(node["statValue"]));
                }
            }
            var awake = new LastNightStatContribution[9];
            if (ownedAwake.TryGetValue(unique, out var state) && awakeRules.TryGetValue(unique, out var awakeRule) && I(awakeRule["active"]) == 1)
            {
                // Native first groups identical option IDs, then reduces them
                // to panel stats. Preserve that double-addition order.
                var values = new Dictionary<int, double>();
                void Growth(int id)
                {
                    var row = awakeGrowth[id]; int option = I(row["statType"]);
                    values[option] = values.GetValueOrDefault(option) + D(row["statValue"]);
                }
                for (int slot = 1; slot <= 3; slot++)
                {
                    int current = I(state[$"imprintSlot{slot}Level"]);
                    if (current <= 0) continue;
                    var ids = Rows(imprints[I(awakeRule[$"imprintSlot{slot}"])]["growthId"]).Select(I).ToArray();
                    if (current > ids.Length) throw Missing("CharImprintTable.level");
                    Growth(ids[current - 1]); // A tier contains its cumulative value.
                }
                if (state["isAwake"]?.GetValue<bool>() == true)
                    foreach (var id in Rows(awakeRule["growthId"])) Growth(I(id));
                foreach (var (option, value) in values) Add(awake, option, value);
            }
            var world = new LastNightStatContribution[9];
            if (worldRule != null)
            {
                int option = I(worldRule["statType"]);
                if (Applies(option,element))
                    Add(world,option,IsPercent(option) ? Truncate(D(worldRule["buffValue"]),4) : D(worldRule["buffValue"]));
            }
            var fixedFlat = new decimal[9];
            var fixedPercent = new decimal[9];
            var baseDec = new decimal[9];
            var emptyPanel = new double[9];
            for (int s = 0; s < 9; s++)
            {
                baseDec[s] = (decimal)basis[s];
                fixedFlat[s] = baseDec[s] + (decimal)world[s].Flat + (decimal)account[s].Flat + (decimal)potential[s].Flat + (decimal)awake[s].Flat;
                fixedPercent[s] = 1m + (decimal)world[s].Percent + (decimal)account[s].Percent + (decimal)potential[s].Percent + (decimal)awake[s].Percent;
                emptyPanel[s] = Finish(s, basis[s], default, account[s], potential[s], awake[s], attackMax, world[s]);
            }
            var ch = new Character(profile.Id, element, profile.ConnectPotentialCostume, basis, potential, awake, world,
                fixedFlat, fixedPercent, baseDec, emptyPanel);
            characterIndexById.Add(profile.Id, characters.Count);
            characters.Add(profile.Id, ch);
        }
        charactersByIndex = new Character[characters.Count];
        foreach (var kv in characterIndexById) charactersByIndex[kv.Value] = characters[kv.Key];
        equipmentByIndex = new LastNightEquipment[equipment.Count];
        int eqCursor = 0;
        foreach (var item in equipment.Values)
        {
            equipmentIndexById.Add(item.Id, eqCursor);
            equipmentByIndex[eqCursor++] = item;
        }
        var activeElements = characters.Values.Select(c => c.Element).Distinct().ToArray();
        foreach (int element in activeElements)
        {
            sparseByElement[element] = new StatEntry[equipmentByIndex.Length][];
            altSparseByElement[element] = new StatEntry[equipmentByIndex.Length][];
        }
        switchableByIndex = new LastNightSwitchableMainOption?[equipmentByIndex.Length];
        var optionIdsByGroup = LastNightExclusiveOptions.BuildOptionIdsByGroup(tables);
        Dictionary<int, JsonNode>? equipTable = tables.TryGetPropertyValue("EquipmentTable", out var eqTableNode) && eqTableNode is JsonArray
            ? Index("EquipmentTable") : null;
        var rawGear = components["equipment"].ToDictionary(r => N(r["invenIndex"]));
        for (int eqIdx = 0; eqIdx < equipmentByIndex.Length; eqIdx++)
        {
            var item = equipmentByIndex[eqIdx];
            var basis = rawGear[item.Id]["baseInfo"] ?? throw Missing("equipment.baseInfo");
            var values = new List<(int Option, double Value)>();
            void AddOption(List<(int Option, double Value)> dest, JsonNode? option, bool scalable)
            {
                int id = I(option?["id"]); if (id == 0) return;
                if (!options.TryGetValue((I(option?["groupId"]), id), out var rule)) throw Missing("EquipmentOptionTable");
                dest.Add((id, EquipmentValue(rule, basis, scalable)));
            }
            AddOption(values, basis["privateOption"], true);
            var mainOptions = Rows(basis["mainOption"]).ToArray();
            foreach (var option in mainOptions) AddOption(values, option, true);
            var subOptions = Rows(basis["subOption"]).ToArray();
            foreach (var option in subOptions) AddOption(values, option, false);
            bool isExclusive = equipTable != null
                ? equipTable.TryGetValue(I(basis["id"]), out var eqRule) && I(eqRule["privateUniqueCharId"]) > 0 && item.AllowedCharacters.Length == 1
                : item.AllowedCharacters.Length == 1;
            var switchable = LastNightExclusiveOptions.TryFindSwitchable(basis, isExclusive, optionIdsByGroup);
            List<(int Option, double Value)>? altValues = null;
            if (switchable != null && options.TryGetValue((switchable.GroupId, switchable.AlternateOptionId), out var altRule))
            {
                switchableByIndex[eqIdx] = switchable;
                switchableById[item.Id] = switchable;
                altValues = new List<(int Option, double Value)>(values.Count);
                AddOption(altValues, basis["privateOption"], true);
                altValues.Add((switchable.AlternateOptionId, EquipmentValue(altRule, basis, true)));
                for (int m = 1; m < mainOptions.Length; m++) AddOption(altValues, mainOptions[m], true);
                foreach (var option in subOptions) AddOption(altValues, option, false);
            }
            foreach (int element in activeElements)
            {
                var stats = CompileElementStats(values, element, out var sparse);
                itemStats.Add((item.Id, element), stats);
                sparseByElement[element][eqIdx] = sparse;
                if (altValues != null)
                {
                    var altStats = CompileElementStats(altValues, element, out var altSparse);
                    altItemStats.Add((item.Id, element), altStats);
                    altSparseByElement[element][eqIdx] = altSparse;
                }
            }
        }
    }

    static decimal[] CompileElementStats(List<(int Option, double Value)> values, int element, out StatEntry[] sparse)
    {
        var stats = new decimal[18];
        foreach (var (option, value) in values)
        {
            int stat = Stat(option);
            if (stat >= 0 && Applies(option, element)) stats[stat * 2 + (IsPercent(option) ? 1 : 0)] += (decimal)value;
        }
        int nonZero = 0;
        for (int i = 0; i < 18; i++) if (stats[i] != 0m) nonZero++;
        sparse = nonZero == 0 ? Array.Empty<StatEntry>() : new StatEntry[nonZero];
        int k = 0;
        for (int i = 0; i < 18; i++) if (stats[i] != 0m) sparse[k++] = new((byte)i, stats[i]);
        return stats;
    }

    public LastNightPanel Calculate(LastNightLoadout loadout) => Calculate(loadout, null);

    public LastNightPanel Calculate(LastNightLoadout loadout, IReadOnlyList<LastNightMainOptionOverride>? mainOptions)
    {
        if (!characterIndexById.TryGetValue(loadout.Character, out int charIdx))
            throw new InvalidDataException("lastnight.loadout_profile_changed");
        byte altMask = ResolveAltMask(loadout.Equipment, mainOptions);
        return CalculateByIndex(charIdx, loadout.ConnectPotentialCostume, loadout.Equipment, altMask);
    }

    internal byte ResolveAltMask(ReadOnlySpan<long> equip, IReadOnlyList<LastNightMainOptionOverride>? mainOptions)
    {
        if (mainOptions == null || mainOptions.Count == 0) return 0;
        byte mask = 0;
        for (int slot = 0; slot < equip.Length; slot++)
        {
            long id = equip[slot];
            if (id == 0) continue;
            for (int i = 0; i < mainOptions.Count; i++)
            {
                var choice = mainOptions[i];
                if (choice.Equipment != id) continue;
                if (!switchableById.TryGetValue(id, out var sw) || choice.GroupId != sw.GroupId || choice.OptionId != sw.AlternateOptionId)
                    throw new InvalidDataException("lastnight.main_option_invalid");
                mask |= (byte)(1 << slot);
                break;
            }
        }
        return mask;
    }

    internal LastNightPanel CalculateByIndex(int charIdx, int potential, ReadOnlySpan<long> equip, byte altSlotMask = 0)
    {
        var c = charactersByIndex[charIdx];
        if (potential != c.Potential || equip.Length != 5)
            throw new InvalidDataException("lastnight.loadout_profile_changed");
        Span<decimal> gear = stackalloc decimal[18];
        gear.Clear();
        uint touched = 0;
        var elementSparse = sparseByElement[c.Element];
        var elementAltSparse = altSlotMask == 0 ? null : altSparseByElement[c.Element];
        for (int slot = 0; slot < 5; slot++)
        {
            long id = equip[slot];
            if (id == 0) continue;
            if (!equipmentIndexById.TryGetValue(id, out int eqIdx))
                throw new InvalidDataException("lastnight.equipment_conflict");
            var item = equipmentByIndex[eqIdx];
            if (item.Slot != slot || !item.Allows(c.Id))
                throw new InvalidDataException("lastnight.equipment_conflict");
            bool useAlt = ((altSlotMask >> slot) & 1) != 0;
            var entries = useAlt
                ? (elementAltSparse![eqIdx] ?? throw new InvalidDataException("lastnight.main_option_invalid"))
                : elementSparse[eqIdx];
            for (int i = 0; i < entries.Length; i++)
            {
                int idx = entries[i].Slot;
                gear[idx] += entries[i].Value;
                touched |= 1u << (idx >> 1);
            }
        }
        Span<double> result = stackalloc double[9];
        for (int s = 0; s < 9; s++)
        {
            if (((touched >> s) & 1u) == 0)
            {
                result[s] = c.EmptyPanel[s];
                continue;
            }
            decimal gFlat = (decimal)(double)gear[s * 2];
            decimal gPct = (decimal)(double)gear[s * 2 + 1];
            double bonus = (double)((c.FixedFlat[s] + gFlat) * (c.FixedPercent[s] + gPct) - c.BaseDec[s]);
            if (s is 1 or 2) bonus = Math.Min(bonus, attackMax);
            bonus = Truncate(bonus, s < 3 ? 0 : 4);
            double value = c.Base[s] + (s < 3 ? Truncate(bonus, 0) : Truncate(bonus, 4) * 100);
            result[s] = s < 3 ? value : Math.Round(value * (double)0.01f, 4);
        }
        return LastNightPanel.From(result);
    }

    public LastNightPanelDetail[] Explain(LastNightLoadout loadout) => Explain(loadout, null);

    public LastNightPanelDetail[] Explain(LastNightLoadout loadout, IReadOnlyList<LastNightMainOptionOverride>? mainOptions)
    {
        Span<decimal> gear = stackalloc decimal[18]; var c = Accumulate(loadout, gear, ResolveAltMask(loadout.Equipment, mainOptions));
        var result = new LastNightPanelDetail[9];
        for (int s = 0; s < 9; s++)
        {
            var e = new LastNightStatContribution((double)gear[s * 2], (double)gear[s * 2 + 1]);
            result[s] = new(s, c.Base[s], e, account[s], c.PotentialStats[s], c.Awake[s], Finish(s, c.Base[s], e, account[s], c.PotentialStats[s], c.Awake[s], attackMax, c.World[s])) { World = c.World[s] };
        }
        return result;
    }

    Character Accumulate(LastNightLoadout loadout, Span<decimal> totals, byte altSlotMask = 0)
    {
        totals.Clear();
        if (!characters.TryGetValue(loadout.Character, out var c) || loadout.ConnectPotentialCostume != c.Potential || loadout.Equipment.Length != 5)
            throw new InvalidDataException("lastnight.loadout_profile_changed");
        for (int slot = 0; slot < 5; slot++)
        {
            long id = loadout.Equipment[slot]; if (id == 0) continue;
            if (!equipment.TryGetValue(id, out var item) || item.Slot != slot || !item.Allows(loadout.Character))
                throw new InvalidDataException("lastnight.equipment_conflict");
            bool useAlt = ((altSlotMask >> slot) & 1) != 0;
            var values = useAlt
                ? (altItemStats.TryGetValue((id, c.Element), out var alt) ? alt : throw new InvalidDataException("lastnight.main_option_invalid"))
                : itemStats[(id, c.Element)];
            for (int i = 0; i < totals.Length; i++) totals[i] += values[i];
        }
        return c;
    }

    internal static double Finish(int stat, double basis, LastNightStatContribution gear, LastNightStatContribution account,
        LastNightStatContribution potential, LastNightStatContribution awake, double attackMax, LastNightStatContribution world = default)
    {
        // The client casts EACH component to decimal before the formula, then
        // casts back to double before truncating the bonus. Percentage panels
        // have a base in percentage points, but a bonus expressed as a ratio.
        double bonus = (double)(((decimal)basis + (decimal)gear.Flat + (decimal)world.Flat + (decimal)account.Flat + (decimal)potential.Flat + (decimal)awake.Flat) *
            (1m + (decimal)gear.Percent + (decimal)world.Percent + (decimal)account.Percent + (decimal)potential.Percent + (decimal)awake.Percent) - (decimal)basis);
        if (stat is 1 or 2) bonus = Math.Min(bonus, attackMax);
        bonus = Truncate(bonus, stat < 3 ? 0 : 4);
        double value = basis + (stat < 3 ? Truncate(bonus, 0) : Truncate(bonus, 4) * 100);
        return stat < 3 ? value : Math.Round(value * (double)0.01f, 4);
    }

    internal static double BaseValue(int stat, JsonNode character, JsonNode level) => stat < 3
        ? Truncate(D(character[BaseFields[stat]]) * (1 + D(level[GrowthFields[stat]])), 0)
        : Truncate(D(character[BaseFields[stat]]) + D(level[GrowthFields[stat]]), 4) * 100;

    internal static double EquipmentValue(JsonNode rule, JsonNode basis, bool scalable)
    {
        double value = D(rule["defaultValue"]);
        if (scalable)
        {
            var levels = Rows(rule["levelValue"]).Select(n => (float)D(n)).ToArray();
            int level = I(basis["level"]);
            if (level < 0 || levels.Length != 0 && level >= levels.Length) throw Missing("EquipmentOptionTable.level");
            double levelValue = levels.Length == 0 ? 0 : levels[level];
            var ranks = Rows(basis["rank"]).Select(I).ToArray();
            if (ranks.Length != 3) throw Missing("equipment.rank");
            float Rank(int index)
            {
                if (ranks[index] == 0) return 0;
                var values = Rows(rule[$"rankValue{index + 1}"]).Select(n => (float)D(n)).ToArray();
                if (values.Length == 0) return 0;
                if (ranks[index] < 1 || ranks[index] > values.Length) throw Missing("EquipmentOptionTable.rank");
                return values[ranks[index] - 1];
            }
            // Rank coefficients are singles, including their additions. They
            // are promoted to double only after adding all three ranks.
            double rankValue = Rank(0) + Rank(1) + Rank(2);
            value = D(rule["growthValue"]) * (levelValue + rankValue) + value;
        }
        return Truncate(value, I(rule["id"]) is 1 or 3 or 5 ? 0 : 4);
    }

    internal static LastNightStatContribution[] AccountStats(JsonNode rows)
    {
        var result = new LastNightStatContribution[9];
        // The battle processor consumes the raw ordered BuffStatInfo list.
        // Its reducer ASSIGNS the last matching row; the lobby dictionary's
        // category summation is a different path and must not be substituted.
        foreach (var row in Rows(rows))
        {
            int option = I(row["stat"]), stat = Stat(option); if (stat < 0) continue;
            double value = D(row["value"]);
            result[stat] = IsPercent(option) ? result[stat] with { Percent = value } : result[stat] with { Flat = value };
        }
        return result;
    }

    static void Add(LastNightStatContribution[] stats, int option, double value)
    {
        int stat = Stat(option); if (stat < 0) return;
        stats[stat] = IsPercent(option) ? stats[stat] with { Percent = stats[stat].Percent + value } : stats[stat] with { Flat = stats[stat].Flat + value };
    }
    internal static int Stat(int option) => option switch
    {
        0 => -1, 1 or 2 => 0, 3 or 4 => 1, 5 or 6 => 2, 7 => 3, 8 => 4, 9 => 5, 10 => 6,
        >= 11 and <= 15 or 19 => 7, >= 16 and <= 18 or 20 => 8,
        _ => throw new InvalidDataException("lastnight.stat_option_unsupported:" + option)
    };
    static bool IsPercent(int option) => option is 2 or 4 or 6;
    internal static bool Applies(int option, int element) => option switch
    {
        11 or 17 => element == 0, 12 or 18 => element == 1, 13 or 16 => element == 2,
        14 => element == 3, 15 => element == 4, 20 => element is 0 or 1 or 2, _ => true
    };
    internal static double Truncate(double value, int digits) => (double)(decimal.Truncate((decimal)value * (digits == 0 ? 1m : 10000m)) * (digits == 0 ? 1m : .0001m));
    static IEnumerable<JsonNode> Table(JsonObject tables, string name) => Rows(tables[name] ?? throw Missing(name));
    static IEnumerable<JsonNode> Rows(JsonNode? node) => node == null ? [] : node.AsArray().Select(n => n ?? throw Missing("null_row"));
    static long N(JsonNode? node) => node == null ? 0 : long.Parse(node.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture);
    static int I(JsonNode? node) => checked((int)N(node));
    static double D(JsonNode? node)
    {
        double value = node == null ? 0 : double.Parse(node.ToString(), NumberStyles.Float, CultureInfo.InvariantCulture);
        if (!double.IsFinite(value)) throw Missing("nonfinite_stat");
        return value;
    }
    static InvalidDataException Missing(string source) => new("lastnight.panel_inputs_incomplete:" + source);
}
