using System.Runtime.InteropServices;
using System.Text.Json.Nodes;
using static Dustweave.LastNight.LastNightScenarioAbi;

namespace Dustweave.LastNight;

internal sealed record LastNightCombatActor(int Character, int Unique, int Type, int Element, int ImmuneGroup,
    LastNightPanel Panel, LastNightCompiledSkill Skill);
// The caller must supply the observed mode enemy. No generic guild boss or
// invented zero-defense target is used as an account's scoring target.
internal sealed record LastNightCombatEnemy(int Character, int Unique, int Type, int Element, int ImmuneGroup, LastNightPanel Panel,
    long? CurrentHealth = null);

/// <summary>Compiles owned skill graphs into the frozen shared native ABI.
/// This layer does not claim that every encoded effect has mode parity: native
/// evaluation can reject an unsupported execution, without producing a score.</summary>
internal sealed class LastNightScenario
{
    readonly Dictionary<int, JsonNode> conditions, areas, immunities;
    readonly JsonNode pressure;
    readonly double chain;
    readonly Dictionary<long,LastNightScenarioData> fragments=new();

    // Skill graphs, linked payloads, conditions and immunity rules are static
    // for the captured account. Reordering actors only relocates their ABI
    // indices; it must not parse the same JSON graph thousands of times.
    internal LastNightScenarioData BuildPrepared(IReadOnlyList<LastNightCombatActor> actors, LastNightCombatEnemy enemy)
    {
        if(actors.Count is <1 or >20||actors.Select(a=>a.Skill.InventoryId).Distinct().Count()!=actors.Count)throw Missing("frontline");
        var units=new List<Unit>();var costumes=new List<Costume>();var effects=new List<Effect>();
        var conditions=new List<Condition>();var predicateIds=new Dictionary<int,int>();
        var immunities=new List<Immunity>();var immuneKeys=new HashSet<(int,int,int,int)>();
        Unit target=default;
        for(int i=0;i<actors.Count;i++)
        {
            var actor=actors[i];
            if(!fragments.TryGetValue(actor.Skill.InventoryId,out var part))
                fragments.Add(actor.Skill.InventoryId,part=Build([actor],enemy));
            if(i==0)effects.Add(part.Effects[0]);
            int delta=effects.Count-1;
            var map=new int[part.Conditions.Length];
            for(int j=0;j<map.Length;j++)
            {
                var c=part.Conditions[j];
                if(!predicateIds.TryGetValue(c.Id,out int index)){index=conditions.Count;predicateIds.Add(c.Id,index);conditions.Add(c);}
                map[j]=index;
            }
            foreach(var source in part.Effects.Skip(1))
            {
                var effect=source;
                if(effect.Linked>=0)effect.Linked+=delta;
                if(effect.Condition>=0)effect.Condition=map[effect.Condition];
                effects.Add(effect);
            }
            var costume=part.Costumes[0];costume.Owner=i;costume.Action=i+1;costume.EffectOffset+=delta;costumes.Add(costume);
            var unit=part.Units[0];unit.Grid=i;unit.Sequence=i+1;unit.CostumeOffset=i;
            unit.Panel=Enumerable.Range(0,9).Select(s=>actor.Panel[s]).ToArray();unit.Health=checked((long)actor.Panel.Health);units.Add(unit);
            foreach(var row in part.Immunities)
                if(immuneKeys.Add((row.Group,row.Opcode,row.Subtype,row.BuffGroup)))immunities.Add(row);
            target=part.Units[^1];
        }
        target.CostumeOffset=costumes.Count;units.Add(target);
        return new(units.ToArray(),costumes.ToArray(),effects.ToArray(),conditions.ToArray(),immunities.ToArray(),
            actors.Select((a,i)=>new LastNightNativeKernel.ActionRow{Unit=i,Costume=a.Skill.CostumeId}).ToArray(),chain);
    }
    internal void ClearPrepared(){fragments.Clear();fragments.TrimExcess();}
    static readonly string[] Opcodes = ["", "DotDamage", "StatBuff", "BuffGroupCancel", "BuffParent", "WoundedAddBuff",
        "EnergyGuard", "Barrier", "Dodge", "SkillPointBuff", "Transformation", "ChainBuff", "Vulnerable", "ChainBonusBuff",
        "SpReduction", "BuffTurnChange", "BattleAreaBuff", "ChainAddBuff", "Revival", "Heal", "Pressure", "EnhancedDamage",
        "BuffGroupCheckAddBuff", "HitCountReactiveBuff", "BloodBlessing", "CoolTimeChange", "Summon", "SelfDestruction",
        "KnockBack", "InstantDeath", "Aura", "Immune", "ChainLimit", "AttackTypeChange", "ChainKeeperBuff", "InitialCoolTime"];

    internal LastNightScenario(JsonObject tables)
    {
        Dictionary<int, JsonNode> Index(string name) => Rows(tables[name] ?? throw Missing(name))
            .ToDictionary(r => I(r["id"]), r => r.DeepClone());
        conditions = Index("BuffConditionTable"); areas = Index("BattleFieldBuffTable"); immunities = Index("BuffImmuneGroupTable");
        var mode = Index("TotalWarDefaultTable").Values.Single();
        // Serialized protobuf table names retain their observed lower camel case.
        int pressureId = I(mode["totalWarStartBuffId"] ?? mode["TotalWarStartBuffId"]);
        var buffs = Index("BuffTable"); pressure = buffs.GetValueOrDefault(pressureId) ?? throw Missing("pressure");
        if (pressure["classType"]?.ToString() != "Pressure" || I(pressure["buffCountType"]) != 2) throw Missing("pressure_semantics");
        var battle = Index("BattleDefaultTable")[0];
        chain = LastNightSkills.D(battle["ChainDamageValue"] ?? battle["chainDamageValue"] ?? throw Missing("chain_damage"));
        if (chain < 0) throw Missing("chain_damage");
    }

    internal LastNightScenarioData Build(IReadOnlyList<LastNightCombatActor> actors, LastNightCombatEnemy enemy) =>
        BuildCore(actors, enemy, 20, catalogMode: false);

    internal LastNightScenarioData BuildCatalog(IReadOnlyList<LastNightCombatActor> actors, LastNightCombatEnemy enemy) =>
        BuildCore(actors, enemy, 2047, catalogMode: true);

    LastNightScenarioData BuildCore(IReadOnlyList<LastNightCombatActor> actors, LastNightCombatEnemy enemy, int maxActors, bool catalogMode)
    {
        if (actors.Count < 1 || actors.Count > maxActors || actors.Select(a => a.Skill.InventoryId).Distinct().Count() != actors.Count)
            throw Missing("frontline");
        var effects = new List<Effect>(); var predicates = new List<Condition>(); var predicateIds = new Dictionary<int, int>();
        var costumes = new List<Costume>(); var units = new List<Unit>(); var immuneRows = new List<Immunity>();
        effects.Add(Encode(new(I(pressure["id"]), "Pressure", LastNightEffectNumbers.Read(pressure), pressure.AsObject()), 0));
        for (int actorIndex = 0; actorIndex < actors.Count; actorIndex++)
        {
            var actor = actors[actorIndex]; var skill = actor.Skill;
            var roots = new List<(LastNightSkillEffect Effect, int Area, int Continuation)>();
            foreach (int id in skill.EffectOrder)
            {
                var effect = skill.Effects[id];
                if (effect.Class != "BattleAreaBuff") roots.Add((effect, 0, 0));
                else
                {
                    int components = 0;
                    foreach (double areaValue in new[] { effect.Numbers.Value, effect.Numbers.Magic })
                    {
                        if (areaValue == 0) continue;
                        int areaId = checked((int)areaValue);
                        if (areaId <= 0 || areaId != areaValue || !areas.ContainsKey(areaId)) throw Missing("battle_area");
                        roots.Add((effect, areaId, components++));
                    }
                    if (components == 0) throw Missing("battle_area_empty");
                }
            }
            // Native costumes address a contiguous root range; append linked
            // effects only after every root has its final position.
            int offset = effects.Count;
            for (int i = 0; i < roots.Count; i++) effects.Add(Encode(roots[i].Effect, i));
            for (int i = 0; i < roots.Count; i++)
                Complete(offset + i, roots[i].Effect, i, roots[i].Area, roots[i].Continuation, []);
            costumes.Add(new() { Owner = actorIndex, Action = actorIndex + 1, Id = skill.CostumeId,
                AttackType = skill.AttackType, AttackMove = skill.AttackMove, Target = skill.Target, MainTarget = skill.MainTarget,
                MainTargetValue = skill.MainTargetValue, Range = skill.Range, RangeCount = skill.RangeCount,
                Repeat = skill.Repeat, Sp = skill.Sp, Cooldown = skill.Cooldown, EffectOffset = offset, EffectCount = roots.Count });
            var unit = MakeUnit(actor.Character, actor.Unique, actor.Type, actor.Element, actor.ImmuneGroup, actor.Panel);
            unit.Grid = catalogMode ? -1 : actorIndex; unit.Sequence = actorIndex + 1; unit.CostumeOffset = actorIndex; unit.CostumeCount = 1;
            unit.CurrentCostume = skill.CostumeId; unit.AttackType = skill.AttackType;
            units.Add(unit);

            void Complete(int index, LastNightSkillEffect effect, int order, int area, int continuation, HashSet<int> ancestors)
            {
                if (effects.Count > 65536 || !ancestors.Add(effect.Id)) throw Missing("linked_effect_cycle_or_capacity");
                var row = effects[index]; int child;
                int conditionId = I(effect.Rule["buffConditionId"]);
                row.Condition = Predicate(conditionId);
                if (area != 0)
                {
                    var definition = areas[area]; child = I(definition["buffID"]);
                    row.Auxiliary = I(definition["teamType"]); row.Continuation = continuation;
                    if (conditionId != 0) throw Missing("conditional_area");
                }
                else
                {
                    int direct = I(effect.Rule["AddBuffId"]), conditional = I(effect.Rule["conditionAddBuffId"]);
                    if (direct != 0 && conditional != 0) throw Missing("two_linked_payloads");
                    child = direct != 0 ? direct : conditional;
                    if (effect.Class == "BattleAreaBuff") throw Missing("nested_area");
                }
                if (child != 0 && skill.Effects.TryGetValue(child, out var payload))
                {
                    row.Linked = effects.Count;
                    var linkedRow = Encode(payload, order);
                    if (area != 0) linkedRow.Maker = 5;
                    effects.Add(linkedRow);
                    Complete(row.Linked, payload, order, 0, 0, ancestors);
                }
                else if (conditionId != 0 || area != 0) throw Missing("required_linked_payload:" + child);
                effects[index] = row; ancestors.Remove(effect.Id);
            }
        }
        var target = MakeUnit(enemy.Character, enemy.Unique, enemy.Type, enemy.Element, enemy.ImmuneGroup, enemy.Panel);
        if (enemy.CurrentHealth is long health)
        {
            if (health <= 0 || health > enemy.Panel.Health) throw Missing("enemy_health");
            target.Health = health;
        }
        target.Side = 1; target.Grid = 0; target.Sequence = 1; target.CostumeOffset = costumes.Count;
        units.Add(target);
        var activeImmuneGroups = effects.Where(e => e.Opcode == 31).Select(e =>
        {
            int group = checked((int)e.Value);
            if (group <= 0 || group != e.Value) throw Missing("active_immune_group");
            return group;
        });
        foreach (int group in units.Select(u => u.ImmuneGroup).Where(g => g != 0).Concat(activeImmuneGroups).Distinct())
        {
            if (!immunities.TryGetValue(group, out var rule)) throw Missing("immune_group:" + group);
            var classes = Rows(rule["buffClassType"]).Select(r => r.ToString()).ToArray();
            var types = Rows(rule["buffSubType"]).Select(I).ToArray(); var groups = Rows(rule["buffGroupType"]).Select(I).ToArray();
            if (classes.Length != types.Length || classes.Length != groups.Length) throw Missing("immune_columns");
            for (int i = 0; i < classes.Length; i++) immuneRows.Add(new() { Group = group, Opcode = Opcode(classes[i]), Subtype = types[i], BuffGroup = groups[i] });
        }
        return new(units.ToArray(), costumes.ToArray(), effects.ToArray(), predicates.ToArray(), immuneRows.ToArray(),
            actors.Select((a, i) => new LastNightNativeKernel.ActionRow { Unit = i, Costume = a.Skill.CostumeId }).ToArray(), chain);

        int Predicate(int id)
        {
            if (id == 0) return -1;
            if (predicateIds.TryGetValue(id, out int existing)) return existing;
            if (!conditions.TryGetValue(id, out var p)) throw Missing("condition:" + id);
            var groups = Groups(p["buffGroup"]);
            var row = new Condition { Id = id, Logic = I(p["logicalType"]), BuffId = I(p["buffId"]), Overlap = I(p["buffOverLapCount"]),
                BuffMore = I(p["buffMore"]), BuffLess = I(p["buffless"]), DebuffMore = I(p["DebuffMore"]), DebuffLess = I(p["Debuffless"]),
                ChainMore = I(p["chainMore"]), ChainLess = I(p["chainLess"]), ChainMultiple = I(p["chainMultiple"]),
                MainTarget = I(p["mainTarget"]), SubTarget = I(p["subTarget"]), AttackMask = Mask(p["attackType"]),
                ElementMask = Mask(p["element"]), Groups = groups.Values, GroupCount = groups.Count };
            int index = predicates.Count; predicates.Add(row); predicateIds.Add(id, index); return index;
        }
    }

    static Unit MakeUnit(int id, int unique, int type, int element, int immune, LastNightPanel panel)
    {
        var values = Enumerable.Range(0, 9).Select(s => panel[s]).ToArray();
        if (id <= 0 || unique <= 0 || type < 0 || element < 0 || values.Any(v => !double.IsFinite(v)) || panel.Health < 1 || panel.Health > long.MaxValue)
            throw Missing("unit_panel");
        return new() { Size = (uint)Marshal.SizeOf<Unit>(), Panel = values, Health = checked((long)panel.Health), Character = id,
            Unique = unique, Type = type, Element = element, ImmuneGroup = immune, SummonCaster = -1, RangeCount = 1 };
    }
    static Effect Encode(LastNightSkillEffect effect, int order)
    {
        var r = effect.Rule; var n = effect.Numbers; var groups = Groups(r["buffGroup"]);
        return new() { Id = effect.Id, Opcode = Opcode(effect.Class), Value = n.Value, Magic = n.Magic,
            Subtype = I(r["subType"]), Stat = I(r["statType"]), Owner = I(r["ownerType"]), Apply = I(r["buffApplyType"]),
            CountType = I(r["buffCountType"]), BuffType = I(r["buffType"]), Maker = I(r["buffMakerType"]),
            Turns = n.Turns, Overlap = n.Count, Maximum = n.Maximum, Reduce = n.Reduce, Order = order,
            Condition = -1, Linked = -1, Groups = groups.Values, GroupCount = groups.Count };
    }
    static (int[] Values, int Count) Groups(JsonNode? node)
    {
        int[] source = Rows(node).Select(I).ToArray();
        if (source.Length > 16) throw Missing("group_capacity");
        var values = new int[16]; source.CopyTo(values, 0); return (values, source.Length);
    }
    static uint Mask(JsonNode? node)
    {
        uint mask = 0;
        foreach (var raw in Rows(node)) { int bit = I(raw); if (bit is < 0 or > 31) throw Missing("condition_mask"); mask |= 1U << bit; }
        return mask;
    }
    internal static int Opcode(string name) => Array.IndexOf(Opcodes, name) is var op && op > 0 ? op : throw Missing("effect_class:" + name);
    static IEnumerable<JsonNode> Rows(JsonNode? n) => n == null ? [] : n.AsArray().Select(r => r ?? throw Missing("null_row"));
    static int I(JsonNode? n) => LastNightSkills.I(n);
    static InvalidDataException Missing(string detail) => new("lastnight.scenario_inputs_incomplete:" + detail);
}
