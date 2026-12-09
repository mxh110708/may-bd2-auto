using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;

namespace Dustweave.LastNight;

internal readonly record struct LastNightCostumeRole(bool IsDamageDealer, bool ScalesPhysical, bool ScalesMagic);

/// <summary>Authoritative exclusive-gear 1st main option eligibility derived
/// from captured tables and compiled skills. Enables legacy captures without
/// serialized equipment/costume hints to use identical rules.</summary>
internal interface ILastNightExclusiveOptionCatalog
{
    IReadOnlyDictionary<long, LastNightSwitchableMainOption> SwitchableMainOptions { get; }
    bool TryGetCostumeRole(long costumeId, out LastNightCostumeRole role);
}

internal static class LastNightExclusiveOptions
{
    internal static bool IsOffensiveOption(int optionId) => optionId is 3 or 4 or 5 or 6 or 9 or 10;

    internal static bool IsOffensivePair(int a, int b) =>
        (a == 3 && b == 4) || (a == 4 && b == 3) ||
        (a == 5 && b == 6) || (a == 6 && b == 5) ||
        (a == 9 && b == 10) || (a == 10 && b == 9);

    internal static bool IsDamageEffectClass(string className) =>
        className is "DotDamage" or "SelfDestruction" or "Summon" or "BloodBlessing";

    internal static LastNightCostumeRole ClassifyCostume(LastNightCompiledSkill skill)
    {
        bool dealsDamage = false, changesType = false;
        foreach (var effect in skill.Effects.Values)
        {
            if (IsDamageEffectClass(effect.Class)) dealsDamage = true;
            if (effect.Class == "AttackTypeChange") changesType = true;
        }
        if (!dealsDamage) return default;
        return new LastNightCostumeRole(
            IsDamageDealer: true,
            ScalesPhysical: skill.AttackType == 0 || changesType,
            ScalesMagic: skill.AttackType == 1 || changesType);
    }

    internal static LastNightCostumeRole RoleFromCostume(LastNightCostume costume) =>
        !costume.IsDamageDealer ? default : new LastNightCostumeRole(
            IsDamageDealer: true,
            ScalesPhysical: costume.AttackType == 0 || costume.CanChangeAttackType,
            ScalesMagic: costume.AttackType == 1 || costume.CanChangeAttackType);

    internal static bool MatchesRole(int optionId, LastNightCostumeRole role)
    {
        if (!role.IsDamageDealer) return false;
        return optionId switch
        {
            3 or 4 => role.ScalesPhysical,
            5 or 6 => role.ScalesMagic,
            9 or 10 => true,
            _ => false
        };
    }

    internal static bool MatchesAnyFrontlineRole(int optionId, long characterId, ReadOnlySpan<long> fighters,
        IReadOnlyDictionary<long, long> ownerByCostume, Func<long, LastNightCostumeRole> roleLookup)
    {
        for (int i = 0; i < fighters.Length; i++)
        {
            long cid = fighters[i];
            if (ownerByCostume.TryGetValue(cid, out long owner) && owner == characterId && MatchesRole(optionId, roleLookup(cid)))
                return true;
        }
        return false;
    }

    internal static Dictionary<int, int[]> BuildOptionIdsByGroup(JsonObject tables)
    {
        var result = new Dictionary<int, List<int>>();
        if (!tables.TryGetPropertyValue("EquipmentOptionTable", out var raw) || raw is not JsonArray rows)
            return new Dictionary<int, int[]>();
        foreach (var row in rows)
        {
            if (row == null) continue;
            int groupId = I(row["groupId"]), id = I(row["id"]);
            if (groupId <= 0 || id <= 0) continue;
            if (!result.TryGetValue(groupId, out var list))
                result.Add(groupId, list = []);
            if (!list.Contains(id)) list.Add(id);
        }
        var output = new Dictionary<int, int[]>(result.Count);
        foreach (var kv in result)
        {
            kv.Value.Sort();
            output.Add(kv.Key, kv.Value.ToArray());
        }
        return output;
    }

    internal static LastNightSwitchableMainOption? TryFindSwitchable(JsonNode basis, bool isExclusive,
        IReadOnlyDictionary<int, int[]> optionIdsByGroup)
    {
        if (!isExclusive) return null;
        if (basis["mainOption"] is not JsonArray mains || mains.Count == 0 || mains[0] is not JsonNode first)
            return null;
        int groupId = I(first["groupId"]), currentId = I(first["id"]);
        if (groupId <= 0 || currentId <= 0) return null;
        if (!optionIdsByGroup.TryGetValue(groupId, out var groupIds) || groupIds.Length != 2)
            return null;
        int altId;
        if (groupIds[0] == currentId) altId = groupIds[1];
        else if (groupIds[1] == currentId) altId = groupIds[0];
        else return null;
        if (!IsOffensivePair(currentId, altId)) return null;
        return new LastNightSwitchableMainOption(groupId, currentId, altId);
    }

    /// <summary>Computes a canonical inventory fingerprint that is invariant to
    /// switching mainOption[0].id on exclusive gear while hashing every other
    /// character, costume, awakening, account stat, world buff and gear field.</summary>
    internal static string ComputeBaseInventoryFingerprint(JsonObject inventory, IReadOnlyDictionary<int, JsonNode> equipTables)
    {
        var normalized = inventory.DeepClone().AsObject();
        if (normalized["components"] is JsonArray components)
        {
            foreach (var component in components.OfType<JsonObject>())
            {
                string name = component["name"]?.ToString() ?? "";
                if (component["rows"] is not JsonArray rows) continue;
                if (name == "equipment")
                {
                    var items = new List<(long InvenIndex, JsonNode Node)>(rows.Count);
                    foreach (var row in rows)
                    {
                        if (row == null) continue;
                        var clone = row.DeepClone();
                        if (clone["baseInfo"] is JsonObject basis)
                        {
                            int tableId = I(basis["id"]);
                            bool exclusive = equipTables.TryGetValue(tableId, out var rule) && I(rule["privateUniqueCharId"]) > 0;
                            if (exclusive && basis["mainOption"] is JsonArray mains && mains.Count > 0 && mains[0] is JsonObject first)
                                first["id"] = 0;
                        }
                        items.Add((N(clone["invenIndex"]), clone));
                    }
                    items.Sort((a, b) => a.InvenIndex.CompareTo(b.InvenIndex));
                    var sorted = new JsonArray();
                    foreach (var item in items) sorted.Add(item.Node);
                    component["rows"] = sorted;
                }
                else if (name is "characters" or "awake")
                {
                    var items = new List<(long Key, JsonNode Node)>(rows.Count);
                    string keyField = name == "awake" ? "uniqueCharId" : "invenIndex";
                    foreach (var row in rows)
                    {
                        if (row == null) continue;
                        items.Add((N(row[keyField]), row.DeepClone()));
                    }
                    items.Sort((a, b) => a.Key.CompareTo(b.Key));
                    var sorted = new JsonArray();
                    foreach (var item in items) sorted.Add(item.Node);
                    component["rows"] = sorted;
                }
            }
        }
        return Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(normalized.ToJsonString()))).ToLowerInvariant();
    }

    static long N(JsonNode? node) => node == null ? 0 : long.Parse(node.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture);
    static int I(JsonNode? node) => checked((int)N(node));
}
