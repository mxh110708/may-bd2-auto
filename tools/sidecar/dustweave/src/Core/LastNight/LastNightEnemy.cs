using System.Text.Json.Nodes;

namespace Dustweave.LastNight;

/// <summary>The mode's pack deck, rather than a generic test target. The current
/// client starts deck 1 and explicitly sets current HP to one million AFTER
/// constructing its ordinary maximum HP. Both quantities affect skills.</summary>
internal static class LastNightEnemy
{
    internal static LastNightCombatEnemy Read(JsonObject tables)
    {
        int I(JsonNode? n) => LastNightSkills.I(n);
        double D(JsonNode? n) => LastNightSkills.D(n);
        JsonNode Row(string name, int id) => Rows(tables, name).SingleOrDefault(r => I(r["id"]) == id)
            ?? throw Missing(name + ":" + id);
        var deck = Row("LastNightBattleDeckTable", 1);
        int Single(string key)
        {
            if (deck[key] is not JsonArray a || a.Count != 1) throw Missing("deck." + key);
            return I(a[0]);
        }
        int characterId = Single("charId"), costumeId = Single("costumeId"), levelId = Single("level");
        if (Single("costumeId2") != 0 || Single("position") != 0 || Single("sequence") != 1 ||
            deck["battleFieldBuff"] is not JsonArray { Count: 0 } ||
            D(deck["healthRate"]) != 1 || D(deck["damageRate"]) != 1)
            throw Missing("deck_semantics");
        var character = Row("CharTable", characterId);
        var costume = Row("CostumeTable", costumeId);
        var growth = Row("CharGrowthTable", I(character["charGrowthId"]));
        var level = Rows(tables, "CharLevelTable").SingleOrDefault(r =>
            I(r["groupId"]) == I(growth["charLevelGroupId"]) && I(r["id"]) == levelId)
            ?? throw Missing("enemy_level");
        int group = I(costume["skillGroupId"]);
        var skill = Rows(tables, "SkillTable").SingleOrDefault(r => I(r["groupId"]) == group && I(r["id"]) == 0)
            ?? throw Missing("enemy_skill");
        if (skill["buffId"] is not JsonArray { Count: 0 }) throw Missing("enemy_opening_effects");
        var limits = LastNightStatLimits.Read(Row("BattleDefaultTable", 0));
        var values = Enumerable.Range(0, 9).Select(stat => LastNightPanels.Finish(stat,
            LastNightPanels.BaseValue(stat, character, level), default, default, default, default, limits.AttackMax)).ToArray();
        if (values.Any(v => !double.IsFinite(v)) || values[0] < 1000000 ||
            I(character["type"]) != 2 || I(character["element"]) is < 0 or > 5)
            throw Missing("enemy_panel");
        return new(characterId, I(character["uniqueCharId"]), I(character["type"]), I(character["element"]),
            I(costume["buffImmuneGroupID"]), LastNightPanel.From(values), 1000000);
    }

    internal static IEnumerable<JsonNode> Rows(JsonObject tables, string name) =>
        (tables[name] as JsonArray ?? throw Missing(name)).Select(r => r ?? throw Missing(name + ".null"));
    static InvalidDataException Missing(string detail) => new("lastnight.enemy_inputs_incomplete:" + detail);
}
