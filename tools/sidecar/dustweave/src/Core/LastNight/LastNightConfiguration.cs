using System.Globalization;
using System.Text.Json.Nodes;

namespace Dustweave.LastNight;

// These names and IDs correspond to the native TotalWarDeckSaveRequest roles.
// Inventory IDs are Int64 instances, not table IDs or translated names. Only
// ConnectPotentialCostume is an Int32 table ID. Frontline order is list order.
public sealed record LastNightDeckRow(int PlayType, long InvenIndex, long CharInvenIndex);
public sealed record LastNightEquipmentRow(int EquipType, long EquipInvenIndex);
public sealed record LastNightCharacterRow(long CharInvenIndex, int ConnectPotentialCostume, LastNightEquipmentRow[] EquipInfo);
public sealed record LastNightConfiguration(LastNightDeckRow[] DeckInfo, LastNightCharacterRow[] ContentsItemInfo);

public static class LastNightConfigurationCodec
{
    public static string ToNativeJson(LastNightConfiguration configuration)
    {
        // Protobuf JSON represents inventory Int64 IDs as decimal strings.
        // Never pass through floating-point JSON numbers or table Int32 IDs.
        string Id(long value) => value.ToString(CultureInfo.InvariantCulture);
        return new JsonObject
        {
            ["deckInfo"] = new JsonArray(configuration.DeckInfo.Select(d => (JsonNode)new JsonObject
            { ["playType"] = d.PlayType, ["invenIndex"] = Id(d.InvenIndex), ["charInvenIndex"] = Id(d.CharInvenIndex) }).ToArray()),
            ["contentsItemInfo"] = new JsonArray(configuration.ContentsItemInfo.Select(c => (JsonNode)new JsonObject
            {
                ["charInvenIndex"] = Id(c.CharInvenIndex), ["connectPotentialCostume"] = c.ConnectPotentialCostume,
                ["equipInfo"] = new JsonArray(c.EquipInfo.Select(e => (JsonNode)new JsonObject
                { ["equipType"] = e.EquipType, ["equipInvenIndex"] = Id(e.EquipInvenIndex) }).ToArray())
            }).ToArray())
        }.ToJsonString();
    }

    public static LastNightConfiguration FromNativeJson(string json)
    {
        var root = JsonNode.Parse(json)?.AsObject() ?? throw new InvalidDataException("lastnight.native_deck_invalid");
        static IEnumerable<JsonNode> Rows(JsonNode? node) => node == null ? [] : node.AsArray().Select(n => n ?? throw new InvalidDataException("lastnight.native_deck_invalid"));
        static long Number(JsonNode? node) => node == null ? 0 : long.Parse(node.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture);
        return new(Rows(root["deckInfo"]).Select(d => new LastNightDeckRow(checked((int)Number(d["playType"])), Number(d["invenIndex"]), Number(d["charInvenIndex"]))).ToArray(),
            Rows(root["contentsItemInfo"]).Select(c => new LastNightCharacterRow(Number(c["charInvenIndex"]), checked((int)Number(c["connectPotentialCostume"])),
                Rows(c["equipInfo"]).Select(e => new LastNightEquipmentRow(checked((int)Number(e["equipType"])), Number(e["equipInvenIndex"]))).ToArray())).ToArray());
    }
    /// <summary>Materialize one combined native mode save. Never encode this as
    /// ordinary equip/unequip operations or one request per costume.</summary>
    public static LastNightConfiguration Encode(LastNightInputs inputs, LastNightPlan plan)
    {
        inputs.Validate(plan);
        var costumes = inputs.Costumes.ToDictionary(c => c.Id);
        var front = plan.Fighters.ToHashSet();
        var deck = plan.Fighters.Select(id => new LastNightDeckRow(0, id, costumes[id].Character))
            .Concat(inputs.Costumes.Where(c => !front.Contains(c.Id)).OrderBy(c => c.Id)
                .Select(c => new LastNightDeckRow(1, c.Id, c.Character))).ToArray();
        var equipment = plan.Loadouts.OrderBy(l => l.Character).Select(l => new LastNightCharacterRow(
            l.Character, l.ConnectPotentialCostume, l.Equipment.Select((id, slot) => new LastNightEquipmentRow(slot, id)).ToArray())).ToArray();
        return new(deck, equipment);
    }

    /// <summary>Decode a fully observed effective mode configuration. For a new
    /// account or newly owned character, the capture adapter must provide the
    /// client's read-only initial loadout projection explicitly. Missing data
    /// must not be invented as empty equipment or fetched using the native read
    /// callback that auto-saves a default deck on first use.</summary>
    public static LastNightPlan Decode(LastNightInputs inputs, LastNightConfiguration configuration, bool allowEmptyFrontline = false)
    {
        inputs.Validate();
        var costumes = inputs.Costumes.ToDictionary(c => c.Id);
        var rows = configuration.DeckInfo;
        if (rows.Any(r => r.PlayType is not (0 or 1) || !costumes.TryGetValue(r.InvenIndex, out var c) || c.Character != r.CharInvenIndex) ||
            rows.Select(r => r.InvenIndex).Distinct().Count() != rows.Length)
            throw new InvalidDataException("lastnight.native_deck_invalid");
        var loads = configuration.ContentsItemInfo.Select(row =>
        {
            if (row.EquipInfo.Any(e => e.EquipType is < 0 or >= LastNightInputs.EquipmentSlots) ||
                row.EquipInfo.Select(e => e.EquipType).Distinct().Count() != row.EquipInfo.Length)
                throw new InvalidDataException("lastnight.native_equipment_invalid");
            // A present character row can omit unequipped slots. The entire
            // character row itself is required and is validated below.
            var items = new long[LastNightInputs.EquipmentSlots];
            foreach (var item in row.EquipInfo) items[item.EquipType] = item.EquipInvenIndex;
            return new LastNightLoadout(row.CharInvenIndex, row.ConnectPotentialCostume, items);
        }).ToArray();
        var plan = new LastNightPlan(rows.Where(r => r.PlayType == 0).Select(r => r.InvenIndex).ToArray(), loads);
        inputs.Validate(plan, allowEmptyFrontline);
        return plan;
    }
}
