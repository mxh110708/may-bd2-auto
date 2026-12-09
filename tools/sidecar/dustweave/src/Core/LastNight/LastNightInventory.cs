using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using Dustweave.LastNight.Native;

namespace Dustweave.LastNight;

public sealed record LastNightCapturedAccount(LastNightGameState State, LastNightReadProjection Projection,
    JsonObject Inventory, JsonObject Tables)
{
    public Dictionary<string, DailyDisplayName> Names { get; init; } = new();
    public string ReferencePanelsJson { get; init; } = "";
    public string ReferencePanelsError { get; init; } = "";
}

/// <summary>Convert one accepted, content-checked native snapshot. Display
/// combat power is never used as either growth points or simulated damage.</summary>
public static class LastNightInventory
{
    public static LastNightCapturedAccount Build(LastNightNativeView view, string server)
    {
        if (view.Status is not ("ready" or "saved") || string.IsNullOrEmpty(view.Account) || string.IsNullOrEmpty(view.Player) || string.IsNullOrEmpty(server))
            throw new InvalidDataException("lastnight.read_again");
        string rules = LastNightTransfer.UnpackCatalog(view.RulesGzip);
        if (Hash(rules) != view.RulesKey || Hash(view.InventoryJson) != view.InventoryKey)
            throw new InvalidDataException("lastnight.capture_changed");
        var tables = JsonNode.Parse(rules)?.AsObject() ?? throw new InvalidDataException("lastnight.tables_unavailable");
        var inventory = JsonNode.Parse(view.InventoryJson)?.AsObject() ?? throw new InvalidDataException("lastnight.inventory_incomplete");
        var components = Rows(inventory["components"]).ToDictionary(c => c["name"]!.GetValue<string>(), c => Rows(c["rows"]).ToArray());
        var charTables = Table(tables, "CharTable").ToDictionary(r => I(r["id"]));
        var costumeTables = Table(tables, "CostumeTable").ToDictionary(r => I(r["id"]));
        var equipTables = Table(tables, "EquipmentTable").ToDictionary(r => I(r["id"]));
        var growth = Table(tables, "EquipmentGrowthTable").ToDictionary(r => (I(r["groupId"]), I(r["id"])));
        var ranks = Table(tables, "EquipmentRankTable").ToDictionary(r => (I(r["groupId"]), I(r["id"])));
        var nodes = Table(tables, "CostumeNodeTable").ToDictionary(r => (I(r["groupId"]), I(r["id"])));
        var power = Table(tables, "BattlePowerTable").Single();
        long Weight(string name) => N(power[name] ?? throw new InvalidDataException("lastnight.growth_rule_missing:" + name));
        var characters = components["characters"].Where(c => N(c["invenIndex"]) > 0 && I(charTables[I(c["id"])]["type"]) == 0).ToArray();
        var byUnique = characters.ToDictionary(c => I(charTables[I(c["id"])]["uniqueCharId"]));
        var ownedCostumes = components["costume"].Where(c => N(c["invenIndex"]) > 0 && byUnique.ContainsKey(I(costumeTables[I(c["id"])]["useUniqueCharId"]))).ToArray();
        var optionIdsByGroup = LastNightExclusiveOptions.BuildOptionIdsByGroup(tables);
        var costumes = ownedCostumes.Select(c => new LastNightCostume(N(c["invenIndex"]), N(byUnique[I(costumeTables[I(c["id"])]["useUniqueCharId"])]["invenIndex"]))).ToArray();
        var owners = costumes.Select(c => c.Character).ToHashSet();
        characters = characters.Where(c => owners.Contains(N(c["invenIndex"]))).ToArray();
        var equipment = new List<LastNightEquipment>();
        foreach (var item in components["equipment"].Where(e => N(e["invenIndex"]) > 0))
        {
            var basis = item["baseInfo"] ?? throw new InvalidDataException("lastnight.inventory_incomplete");
            var rule = equipTables[I(basis["id"])]; int exclusive = I(rule["privateUniqueCharId"]);
            if (exclusive != 0 && (!byUnique.TryGetValue(exclusive, out var allowed) || !owners.Contains(N(allowed["invenIndex"])))) continue;
            long points = N(growth[(I(rule["growthGroupId"]), I(basis["level"]))]["growthPoint"]);
            var rank = Rows(basis["rank"]).Select(I).ToArray();
            for (int i = 0; i < rank.Length; i++)
            {
                // The native indexed visitor stops at the first unrefined or
                // out-of-range tier; subsequent ranks do not contribute.
                if (rank[i] == 0) break;
                var values = Rows(ranks[(I(rule["rankGroupId"]), i + 1)]["growthPoint"]).Select(N).ToArray();
                if (rank[i] < 0) throw new InvalidDataException("lastnight.equipment_rank_invalid");
                if (rank[i] > values.Length) break;
                points = checked(points + values[rank[i] - 1]);
            }
            var switchable = LastNightExclusiveOptions.TryFindSwitchable(basis, exclusive > 0, optionIdsByGroup);
            equipment.Add(new LastNightEquipment(N(item["invenIndex"]), I(rule["slotType"]), points,
                exclusive == 0 ? [] : [N(byUnique[exclusive]["invenIndex"])])
            {
                SwitchableMainOption = switchable
            });
        }
        var gear = equipment.ToDictionary(e => e.Id);
        var ordinary = characters.Select(c =>
        {
            long id = N(c["invenIndex"]); var slots = new long[5];
            foreach (var item in components["equipment"].Where(e => N(e["useChar"]) == id))
            {
                long equipId = N(item["invenIndex"]);
                if (!gear.TryGetValue(equipId, out var e) || slots[e.Slot] != 0) throw new InvalidDataException("lastnight.equipment_conflict");
                slots[e.Slot] = equipId;
            }
            return new LastNightLoadout(id, I(c["connectPotentialCostume"]), slots);
        }).ToArray();
        var projection = LastNightReadProjector.Project(LastNightConfigurationCodec.FromNativeJson(view.ModeJson), costumes, ordinary, equipment.ToArray(),
            components["equipment"].Select(e => N(e["invenIndex"])).Where(id => id > 0).ToHashSet());
        var potentials = projection.Effective.ContentsItemInfo.ToDictionary(c => c.CharInvenIndex, c => c.ConnectPotentialCostume);
        var awakening = components["awake"].ToDictionary(a => I(a["uniqueCharId"]));
        var profiles = characters.Select(c =>
        {
            long id = N(c["invenIndex"]); int unique = I(charTables[I(c["id"])]["uniqueCharId"]);
            var all = ownedCostumes.Where(k => I(costumeTables[I(k["id"])]["useUniqueCharId"]) == unique).ToArray();
            long points = checked(N(c["level"]) * Weight("levelValuePower") + all.Length * Weight("costumePower") +
                all.Sum(k => N(k["level"])) * Weight("costumeGradePower"));
            foreach (var costume in all)
            foreach (int nodeId in Rows(costume["potentialId"]).Select(I))
            {
                var node = nodes[(I(costume["id"]), nodeId)];
                int type = I(node["nodeType"]);
                long amount = type switch
                {
                    1 => I(costume["id"]) == potentials[id] ? Weight("potentialConnectionNodePower") : 0,
                    2 => Weight("potentialPublicNodePower"),
                    >= 3 and <= 7 => Weight("potentialSkillNodePower"),
                    _ => throw new InvalidDataException("lastnight.potential_type_unsupported:" + type)
                };
                points = checked(points + amount);
            }
            if (awakening.TryGetValue(unique, out var awake))
                points = checked(points + (awake["isAwake"]?.GetValue<bool>() == true ? Weight("awakePower") : 0) +
                    (N(awake["imprintSlot1Level"]) + N(awake["imprintSlot2Level"]) + N(awake["imprintSlot3Level"])) * Weight("imprintGradePower"));
            return new LastNightCharacter(id, points, potentials[id]);
        }).ToArray();
        var baseInventoryKey = LastNightExclusiveOptions.ComputeBaseInventoryFingerprint(inventory, equipTables);
        var inputs = new LastNightInputs(view.Account, view.Player, server, view.RulesKey, view.InventoryKey, profiles, costumes, equipment.ToArray(), 20, 10)
        {
            BaseInventoryFingerprint = baseInventoryKey
        };
        var plan = LastNightConfigurationCodec.Decode(inputs, projection.Effective, allowEmptyFrontline: true);
        var names = new Dictionary<string,DailyDisplayName>();
        foreach (var name in view.Names ?? [])
            if (name != null && name.Id > 0 && name.Kind is "costume" or "character" or "equipment")
                names[name.Kind + ":" + name.Id.ToString(CultureInfo.InvariantCulture)] = new(name.Cn ?? "",name.Tw ?? "",name.En ?? "");
        var captured = new LastNightCapturedAccount(new(inputs, plan, true, view.SaveInFlight), projection, inventory, tables)
            { Names = names, ReferencePanelsJson = view.ReferencePanelsJson, ReferencePanelsError = view.ReferencePanelsError };
        // Populate costume damage-dealer role metadata when skill tables are present
        // (full captures always include them; minimal synthetic inventory fixtures may omit them).
        if (tables.ContainsKey("SkillTable") && tables.ContainsKey("BuffTable") &&
            tables.ContainsKey("BattleFieldBuffTable") && tables.ContainsKey("CostumeBurstTable"))
        {
            var skills = new LastNightSkills(captured);
            var typedCostumes = new LastNightCostume[costumes.Length];
            for (int i = 0; i < costumes.Length; i++)
            {
                var compiled = skills.Compile(costumes[i].Id);
                var role = LastNightExclusiveOptions.ClassifyCostume(compiled);
                typedCostumes[i] = costumes[i] with
                {
                    IsDamageDealer = role.IsDamageDealer,
                    AttackType = compiled.AttackType,
                    CanChangeAttackType = role.ScalesPhysical && role.ScalesMagic
                };
            }
            captured = captured with { State = captured.State with { Inputs = inputs with { Costumes = typedCostumes } } };
        }
        return captured;
    }
    internal static string Hash(string value) => Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(value))).ToLowerInvariant();
    static IEnumerable<JsonNode> Table(JsonObject tables, string name) => Rows(tables[name] ?? throw new InvalidDataException("lastnight.table_missing:" + name));
    static IEnumerable<JsonNode> Rows(JsonNode? node) => node == null ? [] : node.AsArray().Select(n => n ?? throw new InvalidDataException("lastnight.inventory_incomplete"));
    static long N(JsonNode? node) => node == null ? 0 : long.Parse(node.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture);
    static int I(JsonNode? node) => checked((int)N(node));
}
