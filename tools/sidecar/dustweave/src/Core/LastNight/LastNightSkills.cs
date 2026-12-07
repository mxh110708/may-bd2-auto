using System.Collections.ObjectModel;
using System.Globalization;
using System.Text.Json.Nodes;

namespace Dustweave.LastNight;

internal readonly record struct LastNightEffectNumbers(double Value, double Magic, int Turns, int Count, int Reduce, int Maximum)
{
    internal static LastNightEffectNumbers Read(JsonNode row) => new(LastNightSkills.D(row["buffValue"]), LastNightSkills.D(row["magicValue"]),
        LastNightSkills.I(row["buffTurn"]), LastNightSkills.I(row["overLapCount"]), LastNightSkills.I(row["overLapRedeucePerTurn"]), LastNightSkills.I(row["overLapMax"]));
    internal LastNightEffectNumbers Add(LastNightEffectNumbers other) => new(Value + other.Value, Magic + other.Magic,
        checked(Turns + other.Turns), checked(Count + other.Count), checked(Reduce + other.Reduce), checked(Maximum + other.Maximum));
    internal LastNightEffectNumbers Modify(int field, double value) => field switch
    {
        0 => this with { Value = Value + value }, 1 => this with { Magic = Magic + value },
        2 => this with { Turns = checked(Turns + (int)value) }, 3 => this with { Count = checked(Count + (int)value) },
        4 => this with { Reduce = checked(Reduce + (int)value) }, 5 => this with { Maximum = checked(Maximum + (int)value) },
        _ => throw new InvalidDataException("lastnight.skill_modifier_unsupported")
    };
}

internal sealed record LastNightSkillEffect(int Id, string Class, LastNightEffectNumbers Numbers, JsonObject Rule);
internal sealed record LastNightCompiledSkill(long InventoryId, int CostumeId, int Level, int Burst, int Repeat,
    int AttackType, int SkillAttackType, int AttackMove, int Target, int MainTarget, int MainTargetValue,
    int Range, int RangeCount, int Sp, int Cooldown, IReadOnlyList<int> EffectOrder,
    IReadOnlyDictionary<int, LastNightSkillEffect> Effects, IReadOnlyList<int> MissingOptionalLinks);

/// <summary>Compiles captured skill/potential/burst data without game access.
/// This produces effect graphs, not scores. Runtime support is checked by the
/// mode evaluator; a successfully compiled graph is not proof of battle parity.</summary>
internal sealed class LastNightSkills
{
    readonly Dictionary<int, JsonNode> costumes, buffs, areas;
    readonly Dictionary<(int, int), JsonNode> skills, nodes, bursts;
    readonly Dictionary<long, JsonNode> instances;
    readonly Dictionary<long, long> owners;
    readonly Dictionary<long, Dictionary<int, LastNightEffectNumbers>> potential = [];

    internal LastNightSkills(LastNightCapturedAccount capture)
    {
        // Own rule data so later refresh/UI changes cannot alter a calculation.
        Dictionary<int, JsonNode> Index(string name) => Table(capture.Tables, name).ToDictionary(r => I(r["id"]), r => r.DeepClone());
        Dictionary<(int, int), JsonNode> Groups(string name) => Table(capture.Tables, name).ToDictionary(r => (I(r["groupId"]), I(r["id"])), r => r.DeepClone());
        costumes = Index("CostumeTable"); buffs = Index("BuffTable"); areas = Index("BattleFieldBuffTable");
        skills = Groups("SkillTable"); nodes = Groups("CostumeNodeTable"); bursts = Groups("CostumeBurstTable");
        owners = capture.State.Inputs.Costumes.ToDictionary(c => c.Id, c => c.Character);
        instances = Rows(capture.Inventory["components"]).Single(c => c["name"]?.ToString() == "costume")["rows"]!
            .AsArray().Where(c => c != null && owners.ContainsKey(N(c["invenIndex"])))
            .ToDictionary(c => N(c!["invenIndex"]), c => c!.DeepClone());
        if (instances.Count != owners.Count) throw Missing("costume_inventory");
        foreach (var group in instances.Values.GroupBy(c => owners[N(c["invenIndex"])]))
        {
            var values = new Dictionary<int, LastNightEffectNumbers>();
            foreach (var instance in group)
            {
                int costume = I(instance["id"]);
                var skill = Skill(instance);
                var active = Active(instance).Where(n => I(n["nodeType"]) == 4).ToArray();
                int order = 0;
                foreach (var raw in Rows(skill["buffId"]))
                {
                    var row = Buff(I(raw));
                    Add(row, "", order);
                    int added = I(row["AddBuffId"]), conditional = I(row["conditionAddBuffId"]);
                    if (added != 0 && buffs.TryGetValue(added, out var child)) Add(child, "addBuff", order);
                    if (conditional != 0 && buffs.TryGetValue(conditional, out child)) Add(child, "conditionAddBuff", order);
                    order++;
                }
                void Add(JsonNode row, string prefix, int order)
                {
                    var result = LastNightEffectNumbers.Read(row);
                    foreach (var node in active)
                    {
                        string orderKey = prefix.Length == 0 ? "modifyBuffOrder" : prefix + "ModifyBuffOrder";
                        if (I(node[orderKey]) != order) continue;
                        string stem = prefix.Length == 0 ? "modifyBuff" : prefix + "ModifyBuff";
                        result = result.Add(new(D(node[stem + "Value"]), D(node[stem + "MagicValue"]), I(node[stem + "Turn"]), 0, 0, 0));
                    }
                    // The client keeps an ordered list for all owned costumes
                    // of this character; runtime lookup takes the FIRST ID.
                    values.TryAdd(I(row["id"]), result);
                }
            }
            potential.Add(group.Key, values);
        }
    }

    internal LastNightCompiledSkill Compile(long inventoryId)
    {
        if (!instances.TryGetValue(inventoryId, out var instance)) throw Missing("owned_costume");
        int costumeId = I(instance["id"]), level = I(instance["level"]), burst = I(instance["burstLevel"]);
        if (burst is < 0 or > 100) throw Missing("burst_level");
        var costume = costumes[costumeId]; var skill = Skill(instance); var active = Active(instance);
        var burstRows = Enumerable.Range(1, burst).Select(i => bursts.TryGetValue((costumeId, i), out var row) ? row : throw Missing("CostumeBurstTable")).ToArray();
        var order = Rows(skill["buffId"]).Select(I).ToList();
        // Insertion is sequential in purchased-node order, not a sort of the
        // final effects and not an append followed by renumbering.
        foreach (var node in active.Where(n => I(n["nodeType"]) == 3))
        {
            int index = I(node["addBuffOrder"]), id = I(node["addBuffId"]);
            if (index < 0 || index > order.Count || id <= 0) throw Missing("potential_effect_insertion");
            order.Insert(index, id);
        }
        var forward = new List<int>(); var backward = new List<int>();
        foreach (var row in burstRows)
        {
            var ids = Rows(row["burstBuff"]).Select(I).ToArray();
            var text = Rows(row["burstBuffTextId"]).Select(I).ToArray();
            var priorities = Rows(row["buffPriority"]).Select(I).ToArray();
            for (int i = 0; i < ids.Length; i++)
            {
                // This gate is part of the client's runtime buff list builder,
                // even though the column is named as display text metadata.
                if (ids[i] <= 0 || text.Length == 0) continue;
                if (i >= text.Length) throw Missing("burst_text_columns");
                if (text[i] <= 0) continue;
                if (i >= priorities.Length) throw Missing("burst_priority_columns");
                (priorities[i] == 1 ? forward : backward).Add(ids[i]);
            }
        }
        order.InsertRange(0, forward); order.AddRange(backward);
        var delta = BurstModifiers(skill, burstRows);
        var graph = new Dictionary<int, LastNightSkillEffect>(); var missing = new HashSet<int>();
        var queue = new Queue<(int Id, bool Required)>(order.Select(id => (id, true)));
        while (queue.TryDequeue(out var next))
        {
            if (graph.ContainsKey(next.Id)) continue;
            if (!buffs.TryGetValue(next.Id, out var row))
            {
                if (next.Required) throw Missing("BuffTable:" + next.Id);
                missing.Add(next.Id); continue; // Native ApplyBuff ignores absent optional children.
            }
            var numbers = potential[owners[inventoryId]].GetValueOrDefault(next.Id, LastNightEffectNumbers.Read(row)).Add(delta.GetValueOrDefault(next.Id));
            graph.Add(next.Id, new(next.Id, row["classType"]?.ToString() ?? "", numbers, row.DeepClone().AsObject()));
            foreach (string key in new[] { "AddBuffId", "conditionAddBuffId" })
                if (I(row[key]) is var id && id > 0) queue.Enqueue((id, false));
            if (row["classType"]?.ToString() == "BattleAreaBuff")
                foreach (double value in new[] { numbers.Value, numbers.Magic })
                {
                    if (value <= 0) continue;
                    int areaId = checked((int)value);
                    if (value != areaId || !areas.TryGetValue(areaId, out var area)) throw Missing("BattleFieldBuffTable");
                    queue.Enqueue((I(area["buffID"]), true));
                }
        }
        int range = I(skill["attackRange"]), rangeCount = I(skill["attackRangeCount"]);
        var rangeNode = active.FirstOrDefault(n => I(n["nodeType"]) == 7);
        if (rangeNode != null) { range = I(rangeNode["attackRange"]); rangeCount = I(rangeNode["attackRangeCount"]); }
        var burstRange = burstRows.FirstOrDefault(n => I(n["modifyAttackRange"]) != 0);
        if (burstRange != null) { range = I(burstRange["modifyAttackRange"]); rangeCount = I(burstRange["modifyAttackRangeCount"]); }
        int repeat = checked(I(skill["repeatCount"]) + burstRows.Sum(r => I(r["modifyRepeatCount"])));
        if (repeat < 1) throw Missing("skill_repeat_count");
        return new(inventoryId, costumeId, level, burst, repeat, I(costume["attackType"]), I(skill["attackType"]),
            I(skill["attackMoveType"]), I(skill["targetType"]), I(skill["mainTargetType"]), I(skill["mainTargetValue"]), range, rangeCount,
            Math.Max(0, I(skill["spReqCount"]) + burstRows.Sum(r => I(r["spReqCount"])) - active.Where(n => I(n["nodeType"]) == 5).Sum(n => I(n["spDecreaseValue"]))),
            Math.Max(0, I(skill["cooldown"]) - burstRows.Sum(r => I(r["cooldownDecreaseValue"])) - active.Where(n => I(n["nodeType"]) == 6).Sum(n => I(n["cooldownDecreaseValue"]))),
            order.AsReadOnly(), new ReadOnlyDictionary<int, LastNightSkillEffect>(graph), missing.Order().ToList().AsReadOnly());
    }

    Dictionary<int, LastNightEffectNumbers> BurstModifiers(JsonNode skill, JsonNode[] burstRows)
    {
        var result = new Dictionary<int, LastNightEffectNumbers>(); int order = 0;
        foreach (var raw in Rows(skill["buffId"]))
        {
            var row = Buff(I(raw));
            Add(I(row["id"]), 1); Add(I(row["AddBuffId"]), 2); Add(I(row["conditionAddBuffId"]), 3); order++;
            void Add(int id, int group)
            {
                if (id == 0 || result.ContainsKey(id)) return;
                var value = new LastNightEffectNumbers();
                // Native builds cumulative burst deltas high level first, from
                // zero, then adds the sum ONCE to base+potential at runtime.
                foreach (var burst in burstRows.Reverse())
                {
                    var types = Rows(burst["valueType"]).Select(I).ToArray();
                    var orders = Rows(burst["buffOrder"]).Select(I).ToArray(); var values = Rows(burst["modifyValue"]).Select(D).ToArray();
                    if (types.Length != orders.Length || types.Length != values.Length) throw Missing("burst_modifier_columns");
                    for (int i = 0; i < types.Length; i++)
                    {
                        if (types[i] == 0) continue;
                        if (types[i] / 10 is < 1 or > 3 || types[i] % 10 > 5) throw Missing("burst_modifier_type");
                        if (types[i] / 10 == group && orders[i] == order) value = value.Modify(types[i] % 10, (double)(float)values[i]);
                    }
                }
                result.Add(id, value);
            }
        }
        return result;
    }

    JsonNode[] Active(JsonNode instance) => Rows(instance["potentialId"]).Select(I).Where(id => id != 0)
        .Select(id => nodes.TryGetValue((I(instance["id"]), id), out var row) ? row : throw Missing("CostumeNodeTable")).ToArray();
    JsonNode Skill(JsonNode instance) => costumes.TryGetValue(I(instance["id"]), out var costume) &&
        skills.TryGetValue((I(costume["skillGroupId"]), I(instance["level"])), out var skill) ? skill : throw Missing("SkillTable");
    JsonNode Buff(int id) => buffs.TryGetValue(id, out var value) ? value : throw Missing("BuffTable:" + id);
    static IEnumerable<JsonNode> Table(JsonObject tables, string name) => Rows(tables[name] ?? throw Missing(name));
    static IEnumerable<JsonNode> Rows(JsonNode? node) => node == null ? [] : node.AsArray().Select(n => n ?? throw Missing("null_row"));
    static long N(JsonNode? node) => node == null ? 0 : long.Parse(node.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture);
    internal static int I(JsonNode? node) => checked((int)N(node));
    internal static double D(JsonNode? node) => node == null ? 0 : double.Parse(node.ToString(), NumberStyles.Float, CultureInfo.InvariantCulture) is var v && double.IsFinite(v) ? v : throw Missing("nonfinite_value");
    static InvalidDataException Missing(string name) => new("lastnight.skill_inputs_incomplete:" + name);
}
