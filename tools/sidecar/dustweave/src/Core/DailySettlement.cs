using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

public sealed record DailySettlementPlan(
    int Mask,
    long[] Items,
    string[] Routines,
    bool AllowMissionPass,
    bool NeedsDispatchFallback,
    string? RiceDestination,
    int RiceCount,
    string? StoneElement,
    int StoneCount,
    IReadOnlyList<string> Issues,
    int RiceDifficulty = -1,
    int StoneDifficulty = -1);

public static class DailySettlement
{
    public const string Ui = "DailySettlementUI";
    private static readonly string[] Prefixes = ["settlement", "daily.currency", "dispatch"];
    private static readonly string[] TapRoles =
    [
        "hunt.dispatch", "cafeteria.collect", "cafeteria.regular_all", "fishing.trap", "life.helpers",
        "gacha.free_all", "dispatch.reward", "dispatch.start", "dispatch.totalwar", "dispatch.evilcastle",
        "square.reward", "missions.clear", "missions.section"
    ];

    public static bool Enabled(DailyPreferences p) =>
        p.Hunt.Enabled
        || (p.Hunt.StonesEnabled && p.Hunt.TorchLimit > 0)
        || p.Stages.CafeteriaIncome
        || p.Stages.CafeteriaGuests
        || p.Stages.FreeDraws
        || p.Tasks.Dispatch
        || p.Tasks.Goddess
        || (p.Stages.DailyRewards && p.Stages.WeeklyRewards);

    private static JsonObject? BestHunt(IEnumerable<JsonObject> candidates) =>
        candidates
            .OrderByDescending(h => B(h["Able"]))
            .ThenByDescending(h => I(h["Difficulty"]))
            .ThenByDescending(h => I(h["Id"]))
            .FirstOrDefault();

    public static DailySettlementPlan Plan(DailyPreferences p, JsonObject native, long torchAlreadySpent = 0, bool dispatchAuto = true, int activeDispatches = 1)
    {
        int mask = 0;
        var routines = new List<string>();
        var issues = new List<string>();
        var hunts = (native["Hunts"] as JsonArray)?.OfType<JsonObject>().ToArray() ?? [];

        int riceRoutine = 0, riceGroupId = 0, riceId = 0, riceCount = 0, riceDifficulty = -1;
        string? riceDestination = null;
        if (p.Hunt.Enabled)
        {
            long freeRice = N(native["FreeHuntingAp"]);
            var bonuses = new Dictionary<string, bool>(StringComparer.Ordinal)
            {
                ["gold"] = B(native["GoblinBonus"]),
                ["slime"] = B(native["SlimeBonus"])
            };
            riceDestination = DailyHunting.Destination(p.Hunt, bonuses);
            int targetRoutine = riceDestination switch { "gold" => 2, "slime" => 3, _ => 1 };
            var candidate = riceDestination == "ordinary"
                ? BestHunt(hunts.Where(h => I(h["RoutineType"]) == 1 && I(h["PackId"]) == p.Hunt.OrdinaryChapter))
                : BestHunt(hunts.Where(h => I(h["RoutineType"]) == targetRoutine));
            if (candidate != null && B(candidate["Able"]))
            {
                int ap = I(candidate["ApPerTime"]);
                if (ap > 0 && freeRice >= ap)
                {
                    riceRoutine = targetRoutine;
                    riceGroupId = I(candidate["GroupId"]);
                    riceId = I(candidate["Id"]);
                    riceDifficulty = I(candidate["Difficulty"]);
                    riceCount = checked((int)Math.Min(1000, freeRice / ap));
                    mask |= 1 << (riceRoutine - 1);
                    routines.Add(riceDestination);
                }
            }
            else if (freeRice > 0)
            {
                issues.Add(riceDestination switch
                {
                    "ordinary" => "hunt.ordinary_not_unlocked:" + p.Hunt.OrdinaryChapter.ToString(CultureInfo.InvariantCulture),
                    "gold" => "hunt.gold_not_unlocked",
                    _ => "hunt.slime_not_unlocked"
                });
            }
        }

        int stoneGroupId = 0, stoneId = 0, stoneCount = 0, stoneDifficulty = -1;
        int torchCap = checked((int)Math.Clamp(p.Hunt.TorchLimit - torchAlreadySpent, 0, 60));
        string? stoneElement = null;
        if (p.Hunt.StonesEnabled && torchCap > 0)
        {
            long freeTorch = N(native["FreeTorchLightAp"]);
            long budget = Math.Min(freeTorch, torchCap);
            int elemIdx;
            if (p.Hunt.StoneElement == "least")
            {
                var stock = (native["StoneStock"] as JsonArray)?.Select(N).ToArray() ?? [];
                elemIdx = stock.Length == 5
                    ? Enumerable.Range(0, 5).OrderBy(i => stock[i]).ThenBy(i => i).First()
                    : 0;
            }
            else
            {
                elemIdx = System.Array.IndexOf(DailyHunting.Elements, p.Hunt.StoneElement);
                if (elemIdx < 0) elemIdx = 0;
            }
            stoneElement = DailyHunting.Elements[elemIdx];
            var candidate = BestHunt(hunts.Where(h => I(h["RoutineType"]) == 4 && I(h["TypeGroupId"]) == 3 + elemIdx));
            if (candidate != null && B(candidate["Able"]))
            {
                int ap = I(candidate["ApPerTime"]);
                if (ap > 0 && budget >= ap)
                {
                    stoneGroupId = I(candidate["GroupId"]);
                    stoneId = I(candidate["Id"]);
                    stoneDifficulty = I(candidate["Difficulty"]);
                    stoneCount = checked((int)Math.Min(1000, budget / ap));
                    mask |= 1 << 3;
                    routines.Add("stone:" + stoneElement);
                }
            }
            else if (budget > 0)
            {
                issues.Add("hunt.stone_not_unlocked:element." + stoneElement);
            }
        }

        if (p.Stages.CafeteriaIncome)
        {
            if (B(native["CafeteriaCanCollect"])) { mask |= 1 << 4; routines.Add("cafeteria"); }
            if (B(native["FishingCanCollect"])) { mask |= 1 << 6; routines.Add("fishing"); }
            if (B(native["LifeHelperCanCollect"])) { mask |= 1 << 7; routines.Add("life_helper"); }
        }
        if (p.Stages.CafeteriaGuests && B(native["CustomerClaimable"]))
        {
            mask |= 1 << 5;
            routines.Add("customer");
        }
        if (p.Stages.FreeDraws)
        {
            if (I(native["CostumeFreeDraws"]) > 0) { mask |= 1 << 8; routines.Add("gacha_costume"); }
            if (I(native["EquipmentFreeDraws"]) > 0) { mask |= 1 << 9; routines.Add("gacha_equipment"); }
        }

        bool talentAble = B(native["ContentTalentAble"]);
        bool evilAble = B(native["ContentEvilCastleAble"]);
        bool twAble = B(native["ContentTotalWarAble"]);
        bool sqAble = B(native["ContentSquareAble"]);
        bool hasDispatchContent = talentAble || evilAble || twAble;
        bool contentClaimable = hasDispatchContent || sqAble;
        bool contentAuthorized = (!sqAble || p.Tasks.Goddess) && (!hasDispatchContent || p.Tasks.Dispatch);
        if (contentClaimable && contentAuthorized)
        {
            mask |= 1 << 10;
            routines.Add("content");
        }
        bool needsDispatchFallback = p.Tasks.Dispatch && ((hasDispatchContent && !contentAuthorized) || !dispatchAuto || activeDispatches == 0);

        bool allowMissionPass = p.Stages.DailyRewards && p.Stages.WeeklyRewards;
        if (allowMissionPass && B(native["MissionAble"]))
        {
            mask |= 1 << 11;
            routines.Add("mission");
        }

        long[] items =
        [
            riceRoutine, riceGroupId, riceId, riceCount,
            stoneGroupId, stoneId, stoneCount,
            allowMissionPass ? 1 : 0, torchCap
        ];
        return new(mask, items, routines.ToArray(), allowMissionPass, needsDispatchFallback,
            riceDestination, riceCount, stoneElement, stoneCount, issues, riceDifficulty, stoneDifficulty);
    }

    private static (bool Auto, int Active, bool Busy) ReadDispatchState(JsonObject evidence)
    {
        try
        {
            var g = DailyDispatch.Global(evidence);
            var active = DailyDispatch.Dispatches(evidence).Count;
            return (B(g["auto"]), active, B(g["busy"]));
        }
        catch (InvalidDataException)
        {
            return (true, 1, false);
        }
    }

    private static long TorchAlreadySpent(DailyWorkflow w) =>
        w.Business.Records(w.Context, "hunt.dispatch")
            .Where(r => S(r["state"]) == "completed"
                && JsonNode.DeepEquals(r["cycle"], w.Context["cycle"])
                && S(r["result"]?["resource"]) == "FreeTorchLightAp")
            .Sum(r => N(r["result"]?["cost"]));

    private static async Task CloseSettlement(DailyWorkflow w)
    {
        for (int i = 0; i < 4; i++)
        {
            if (!await w.Has(Ui))
                return;
            await w.Step(Ui, back: true, absent: Ui, reason: "关闭每日结算界面");
            if (!await w.Has(Ui))
                return;
            await w.Delay(200);
        }
    }

    internal static string[] ExtractDrawnEquipmentIds(IEnumerable<JsonObject> gachaResponses)
    {
        var ids = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        void CollectBundle(JsonObject? bundle)
        {
            if (bundle == null) return;
            var gear = bundle["equipInfo"] as JsonArray ?? bundle["EquipInfo"] as JsonArray;
            if (gear == null) return;
            foreach (var item in gear.OfType<JsonObject>())
            {
                long index = N(item["invenIndex"] ?? item["InvenIndex"]);
                if (index <= 0) continue;
                string id = index.ToString(CultureInfo.InvariantCulture);
                if (seen.Add(id))
                    ids.Add(id);
            }
        }
        foreach (var reply in gachaResponses)
        {
            var results = reply["Results"] as JsonArray
                ?? reply["results"] as JsonArray
                ?? reply["RewardInfoBundle"] as JsonArray
                ?? reply["rewardInfoBundle"] as JsonArray
                ?? reply["GachaResult"] as JsonArray
                ?? reply["gachaResult"] as JsonArray;
            if (results != null)
            {
                foreach (var row in results.OfType<JsonObject>())
                    CollectBundle(row["rewardInfoBundle"] as JsonObject ?? row["RewardInfoBundle"] as JsonObject ?? row);
            }
            else
            {
                CollectBundle(reply["rewardInfoBundle"] as JsonObject ?? reply["RewardInfoBundle"] as JsonObject ?? reply);
            }
        }
        return ids.ToArray();
    }

    private static string? DrawnEquipmentPath(string root, JsonObject context)
    {
        string account = S(context["actor"]?[3]);
        return DailyProfiles.ValidKey(account)
            ? Path.Combine(root, "live", "settlement-draws", account + ".json")
            : null;
    }

    private static bool SameActorCycle(JsonObject record, JsonObject context) =>
        S(record["account"]) == S(context["actor"]?[3])
        && S(record["player"]) == S(context["actor"]?[4])
        && JsonNode.DeepEquals(record["server"], context["server"])
        && record["cycle"] != null
        && JsonNode.DeepEquals(record["cycle"], context["cycle"]);

    internal static void SaveDrawnEquipment(string root, JsonObject context, IEnumerable<string> instances)
    {
        if (context["cycle"] == null) return;
        string? path = DrawnEquipmentPath(root, context);
        if (path == null) return;
        var merged = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        if (DailyJson.TryRead<JsonObject>(path) is { } prior
            && N(prior["schema"]) == 1
            && SameActorCycle(prior, context)
            && prior["instances"] is JsonArray existing)
        {
            foreach (string id in existing.Select(S))
                if (long.TryParse(id, NumberStyles.None, CultureInfo.InvariantCulture, out long n) && n > 0 && seen.Add(id))
                    merged.Add(id);
        }
        foreach (string id in instances)
            if (long.TryParse(id, NumberStyles.None, CultureInfo.InvariantCulture, out long n) && n > 0 && seen.Add(id))
                merged.Add(id);
        DailyJson.Write(path, O(
            ("schema", 1),
            ("account", context["actor"]?[3]?.DeepClone()),
            ("player", context["actor"]?[4]?.DeepClone()),
            ("server", context["server"]?.DeepClone()),
            ("cycle", context["cycle"]?.DeepClone()),
            ("updated", DateTime.UtcNow.Ticks),
            ("instances", merged.ToArray())));
    }

    internal static string[]? ReadDrawnEquipment(string root, JsonObject context)
    {
        if (context["cycle"] == null) return null;
        string? path = DrawnEquipmentPath(root, context);
        if (path == null) return null;
        var record = DailyJson.TryRead<JsonObject>(path);
        if (record == null || N(record["schema"]) != 1 || !SameActorCycle(record, context) || record["instances"] is not JsonArray array)
            return null;
        var ids = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (string id in array.Select(S))
            if (long.TryParse(id, NumberStyles.None, CultureInfo.InvariantCulture, out long n) && n > 0 && seen.Add(id))
                ids.Add(id);
        return ids.ToArray();
    }

    private static DailyDrawSummary? BuildDrawSummary(DailyWorkflow w, JsonObject[] gachaResponses)
    {
        if (gachaResponses.Length == 0)
            return null;
        DailyDrawCatalog catalog = DailyDrawCatalog.Empty;
        try
        {
            string dir = Path.Combine(w.Directory, "data", "daily", "draw-report");
            if (Directory.Exists(dir))
            {
                JsonObject[] ReadTable(string name) => Rows(JsonNode.Parse(File.ReadAllText(Path.Combine(dir, name + ".json"))));
                catalog = new(ReadTable("CostumeTable"), ReadTable("EquipmentTable"), ReadTable("CharTable"), ReadTable("NameTextTable"));
            }
        }
        catch { catalog = DailyDrawCatalog.Empty; }

        int totalDraws = 0;
        var items = new List<DailyDrawItem>();
        foreach (var reply in gachaResponses)
        {
            var results = reply["Results"] as JsonArray ?? reply["RewardInfoBundle"] as JsonArray ?? reply["GachaResult"] as JsonArray;
            if (results == null) continue;
            var costumeResults = new JsonArray();
            var equipResults = new JsonArray();
            foreach (var row in results.OfType<JsonObject>())
            {
                var bundle = row["rewardInfoBundle"] as JsonObject ?? row;
                bool hasCostume = (bundle["viewItemInfo"] as JsonArray ?? []).OfType<JsonObject>().Any(x => N(x["type"]) == 11)
                    || (bundle["itemInfo"] as JsonArray ?? []).OfType<JsonObject>().Any(x => N(x["type"]) == 11)
                    || (bundle["itemAutoExchangeInfo"] as JsonArray ?? []).OfType<JsonObject>().Any(x => N(x["originalItemType"]) == 11);
                var wrapped = row["rewardInfoBundle"] != null ? row.DeepClone() : O(("rewardInfoBundle", bundle.DeepClone()));
                if (hasCostume) costumeResults.Add(wrapped);
                else equipResults.Add(wrapped);
            }
            if (costumeResults.Count > 0)
            {
                var s = catalog.Describe(O(("draws", costumeResults.Count), ("results", costumeResults)), "Costume");
                totalDraws += s.Draws;
                items.AddRange(s.Items);
            }
            if (equipResults.Count > 0)
            {
                var s = catalog.Describe(O(("draws", equipResults.Count), ("results", equipResults)), "Equipment");
                totalDraws += s.Draws;
                items.AddRange(s.Items);
            }
        }
        return totalDraws > 0 ? new(totalDraws, items) : null;
    }

    public static async Task<JsonObject> Run(DailyWorkflow w)
    {
        if (!Enabled(w.Settings))
            return DailyWorkflow.Skipped("disabled");
        var frame = (await w.Observe()).Frame;
        Require(N(frame["BridgeVersion"]) >= 157, "每日结算需要新版连接组件（BridgeVersion >= 157）。");

        if (!await w.Has(Ui))
        {
            if (!await w.Has("MenuUI"))
                await w.Home("daily_settlement");
            await w.Step("MenuUI", "_buttonDailySettlement", expect: Ui, reason: "打开每日结算");
        }

        var before = await w.WaitEvidence(Prefixes, e =>
        {
            var n = State(e, "settlement.native", "$self");
            return S(n["Error"]) == "" && B(n["Open"]) && B(n["Ready"]) && !B(n["Loading"]) && !B(n["Busy"]);
        }, seconds: 25, error: "每日结算界面尚未就绪");

        var native = State(before, "settlement.native", "$self");
        var (dispatchAuto, activeDispatches, _) = ReadDispatchState(before);
        var plan = Plan(w.Settings, native, TorchAlreadySpent(w), dispatchAuto, activeDispatches);

        if (plan.Mask == 0)
        {
            await CloseSettlement(w);
            JsonObject? fallback = null;
            if (plan.NeedsDispatchFallback)
                fallback = await DailyDispatch.Run(w);
            if (plan.Issues.Count > 0)
            {
                var partial = O(
                    ("state", "partial"),
                    ("reason", plan.Issues[0]),
                    ("issues", Array(plan.Issues.Select(x => (JsonNode?)x))),
                    ("dispatch_fallback", fallback),
                    ("engine", "dotnet-settlement-v1"));
                w.Save("daily-settlement-latest.json", partial);
                return partial;
            }
            if (fallback != null && S(fallback["state"]) == "completed")
            {
                var completedFallback = O(("state", "completed"), ("reason", "dispatch_fallback_only"), ("dispatch_fallback", fallback), ("engine", "dotnet-settlement-v1"));
                w.Save("daily-settlement-latest.json", completedFallback);
                return completedFallback;
            }
            return DailyWorkflow.Skipped("settlement_nothing_to_claim");
        }

        long started = w.Driver.UtcTicks;
        w.Report("执行：每日结算（" + string.Join("、", plan.Routines) + "）");
        w.StepProgress("settlement");
        await w.Step(O(
            ("ui", Ui),
            ("operation", "settlement_execute"),
            ("value", plan.Mask),
            ("items", plan.Items),
            ("reason", "执行每日结算")));

        await w.WaitEvidence(Prefixes, e =>
        {
            var n = State(e, "settlement.native", "$self");
            var f = e["Frame"]!.AsObject();
            bool rewardUi = B(n["RewardPopupOpen"]) || DailyNavigationDecision.Types(f).Contains("RewardReceivePopupUI");
            return !B(n["Loading"]) && (rewardUi || !B(n["Busy"]));
        }, seconds: 90, error: "每日结算尚未完成");

        await w.Dismiss(Ui, wait: false);
        await w.WaitEvidence(Prefixes, e =>
        {
            var n = State(e, "settlement.native", "$self");
            return !B(n["Loading"]) && !B(n["Busy"]) && !B(n["RewardPopupOpen"]);
        }, seconds: 30, error: "每日结算弹窗尚未完全关闭");

        if ((plan.Mask & (1 << 10)) != 0)
        {
            await w.WaitEvidence(Prefixes, e => !ReadDispatchState(e).Busy, seconds: 15, error: "每日结算自动续派尚未结束");
        }

        var after = await w.Evidence(Prefixes);
        Require(N(R(after, "daily.currency", "BonusHuntingAp")) >= N(R(before, "daily.currency", "BonusHuntingAp")), "Settlement debited paid hunting AP");
        Require(N(R(after, "daily.currency", "TorchLightAp")) >= N(R(before, "daily.currency", "TorchLightAp")), "Settlement debited paid torch AP");

        var tapSummary = new JsonObject();
        var gachaResponses = new List<JsonObject>();
        foreach (string role in TapRoles)
        {
            var replies = w.Driver.CollectEvents(role, started)
                .OfType<JsonObject>()
                .Where(e => S(e["Kind"]) == "response")
                .ToArray();
            if (replies.Length == 0) continue;
            foreach (var reply in replies)
            {
                Require(S(reply["Error"]) == "" && N(reply["ErrorCode"]) == 0 && B(reply["Accepted"]), "Native request rejected: " + role);
                if (role == "gacha.free_all")
                    gachaResponses.Add(DailyEvidence.Values(reply));
            }
            tapSummary[role] = replies.Length;
        }

        string[]? drawnEquipmentIds = null;
        if (gachaResponses.Count > 0)
        {
            drawnEquipmentIds = ExtractDrawnEquipmentIds(gachaResponses);
            SaveDrawnEquipment(w.Root, w.Context, drawnEquipmentIds);
        }

        await CloseSettlement(w);

        JsonObject? dispatchFallbackResult = null;
        if (plan.NeedsDispatchFallback)
        {
            var afterDispatch = ReadDispatchState(after);
            if (!afterDispatch.Auto || afterDispatch.Active == 0 || (plan.Mask & (1 << 10)) == 0)
                dispatchFallbackResult = await DailyDispatch.Run(w);
        }

        var drawSummary = BuildDrawSummary(w, gachaResponses.ToArray());
        var result = O(
            ("state", plan.Issues.Count > 0 ? "partial" : "completed"),
            ("reason", plan.Issues.Count > 0 ? plan.Issues[0] : "daily_settlement_completed"),
            ("mask", plan.Mask),
            ("routines", plan.Routines),
            ("rice_destination", plan.RiceDestination),
            ("rice_group_id", plan.Items[1]),
            ("rice_id", plan.Items[2]),
            ("rice_difficulty", plan.RiceDifficulty),
            ("rice_count", plan.RiceCount),
            ("stone_element", plan.StoneElement),
            ("stone_group_id", plan.Items[4]),
            ("stone_id", plan.Items[5]),
            ("stone_difficulty", plan.StoneDifficulty),
            ("stone_count", plan.StoneCount),
            ("allow_mission_pass", plan.AllowMissionPass),
            ("taps", tapSummary),
            ("issues", Array(plan.Issues.Select(x => (JsonNode?)x))),
            ("dispatch_fallback", dispatchFallbackResult),
            ("engine", "dotnet-settlement-v1"));
        if (drawnEquipmentIds != null)
            result["drawn_equipment_instances"] = Array(drawnEquipmentIds.Select(x => (JsonNode?)x));
        if (drawSummary != null)
            result["draw_summary"] = JsonSerializer.SerializeToNode(drawSummary);
        w.Save("daily-settlement-latest.json", result);
        return result;
    }
}
