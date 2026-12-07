using System.Globalization;
using System.Runtime.ExceptionServices;
using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

public static class DailyHunting
{
    public const string Ui = "HuntOrAirwayUI", TablePath = "ὫὠὡὥὣὠὪὥὧὮὣ", CountPath = "ὡὤὪὧὣὠὥὢὬὯὫ", SelectField = "$pointer/SelectParent/Layout - Select/Object - LevelParent/Button - Hunt";
    public const string PrevDifficultyField = "_difficultyParent._buttonPrevDifficulty._button", NextDifficultyField = "_difficultyParent._buttonNextDifficulty._button";
    public static readonly string[] Elements = ["fire", "water", "wind", "light", "dark"];
    public static readonly string[] Currencies = ["FreeHuntingAp", "BonusHuntingAp", "FreeTorchLightAp", "TorchLightAp"];
    public static DailyBusinessProof Proof() => new("hunt.dispatch", "hunting", ["hunt", "daily.currency", "missions.cache"], (op, events, after) => Verify(op["before"]!.AsObject(), events, after, op["scope"]!.AsObject()), AffectedStages: ["hunting", "daily_hunt", "stones", "daily_hunt_minimal"]);
    public static string Destination(HuntPreferences h, IReadOnlyDictionary<string, bool> bonuses) =>
        h.Priority.First(k => k == "ordinary" || (k == "gold" ? h.FarmGold : h.FarmSlime) && bonuses.GetValueOrDefault(k));
    public static int DifficultyStep(int currentDifficulty, string nativeState, int lowestKnownDisable = 3)
    {
        if (currentDifficulty is < 0 or > 2) return 0;
        if (nativeState == "ABLE")
            return currentDifficulty + 1 < Math.Min(3, lowestKnownDisable) ? 1 : 0;
        if (nativeState == "DISABLE")
            return currentDifficulty > 0 ? -1 : 0;
        return 0;
    }
    public static (string Field, int Target) CountStep(int current, int target, int middle = 10)
    {
        int next = current == 1 && middle > 1 ? middle : current + middle;
        return current < next && next <= target ? ("_objPlus10Button", next) : ("_objPlusButton", current + 1);
    }
    public static JsonObject Verify(JsonObject before, JsonArray events, JsonObject after, JsonObject plan)
    {
        var table = State(before, "hunt.popup", TablePath);
        Require(new[] { "groupId", "id", "packId", "typeGroupId", "apPerTime" }.All(k => N(table[k]) == N(plan["table"]![k])) && N(R(before, "hunt.popup", CountPath)) == N(plan["count"]), "Hunt route/count changed");
        Require(B(R(before, "hunt.popup", "_buttonFreeOnly.IsEnable")), "Hunt free-only flag changed");
        long count = N(plan["count"]), cost = checked(count * N(table["apPerTime"]));
        string resource = S(plan["resource"]);
        Require(Currencies.Contains(resource) && cost > 0 && cost <= N(plan["budget"]) && N(R(before, "daily.currency", resource)) >= cost, "Hunt free budget exceeded");
        int packets = checked((int)((count + 19) / 20));
        var replies = Responses("hunt.dispatch", events, before, after, packets, packets, true);
        Require(replies.All(r => r["RewardInfoBundle"] is JsonObject or JsonArray), "Missing hunt reward");
        foreach (string key in Currencies)
            Require(N(R(before, "daily.currency", key)) - N(R(after, "daily.currency", key)) == (key == resource ? cost : 0), "Hunt debit differs: " + key);
        return O(("count", count), ("cost", cost), ("resource", resource), ("table", table), ("rewards", replies.Select(r => r["RewardInfoBundle"]).ToArray()));
    }
    private static JsonObject Selected(JsonObject e) => State(e, "hunt.selection", TablePath);
    public static IReadOnlyDictionary<int, long> StoneStock(JsonObject evidence)
    {
        const string owned = "ὬὩὨὮὥὫὧὪὥὥὨ";
        var stock = new Dictionary<int, long>();
        foreach (var reading in Rows(evidence["Readings"]).Where(r => S(r["Id"]) == "hunt.owned"))
        {
            Require(S(reading["Error"]) == "", "Stone inventory incomplete");
            var row = DailyEvidence.Values(reading);
            long id = DailyEvidence.Integer(row[owned + ".ὯὫὪὡὭὤὪὮὫὬὣ"]);
            if (id is < 111 or > 115) continue;
            long count = DailyEvidence.Integer(row[owned + ".ὮὢὥὯὥὧὤὭὨὨὪ"]);
            Require(count >= 0 && stock.TryAdd((int)id, count), "Stone inventory incomplete");
        }
        Require(stock.Count == Elements.Length, "Stone inventory incomplete");
        return stock;
    }
    public static async Task<string> StoneElement(DailyWorkflow w, string preference)
    {
        // A fixed destination needs no inventory comparison, including when the
        // player has hidden the owned-currency panel in the game.
        if (Elements.Contains(preference)) return preference;
        Require(preference == "least", "Unknown hunt category");
        await w.Step(Ui, "$pointer/Layout - Button/Button - 4 - Crystal", reason: "读取五种圣石库存");
        var evidence = await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], x => N(Selected(x)["typeGroupId"]) is >= 3 and <= 7);
        bool expanded = false;
        string readError = "";
        IReadOnlyDictionary<int, long>? stock = null;
        bool Ready(JsonObject e)
        {
            evidence = e;
            try
            {
                if (N(Selected(e)["typeGroupId"]) is < 3 or > 7) return false;
                stock = StoneStock(e);
                return true;
            }
            catch (InvalidDataException ex) { readError = ex.Message; return false; }
        }
        if (!Ready(evidence))
        {
            // RefreshOwnedCurrency returns without creating any owned-item rows
            // while folded. Waiting for rows alone can never recover this state.
            var frame = (await w.Observe()).Frame;
            var targets = DailyNavigationDecision.Rows(frame).Where(r => S(r["Type"]) == Ui && DailyNavigationDecision.ReadyInput(r))
                .SelectMany(r => Rows(r["Targets"])).Where(t => B(t["Enabled"])).ToArray();
            if (targets.Any(t => S(t["Field"]) == "_expandButtonCurrency") && !targets.Any(t => S(t["Field"]) == "_foldButtonCurrency"))
            {
                await w.Step(Ui, "_buttonFoldAndExpand", reason: "展开圣石库存");
                expanded = true;
            }
            try { await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], Ready, seconds: 5, error: "Stone inventory incomplete"); }
            catch (StageHostException ex) when (ex.Kind == "adapter")
            {
                // Retain the failed inventory readings, not just the last UI tree.
                w.Driver.Diagnostics.Failure("hunting_inventory", O(("message", "Stone inventory incomplete"), ("expanded", expanded),
                    ("read_error", readError), ("readings", Array(Rows(evidence["Readings"]).Where(r => S(r["Id"]) is "hunt.owned" or "hunt.selection")))));
                throw;
            }
        }
        return Elements[Enumerable.Range(0, Elements.Length).OrderBy(i => stock![111 + i]).ThenBy(i => i).First()];
    }
    private static async Task<JsonObject> EnsureHighestDifficulty(DailyWorkflow w, Func<JsonObject, bool> matches)
    {
        var evidence = await w.Evidence("hunt", "daily.currency", "missions.cache");
        var selected = Selected(evidence);
        if (selected["difficulty"] == null)
            return selected;
        int lowestKnownDisable = 3;
        for (int step = 0; step < 4; step++)
        {
            int current = I(selected["difficulty"]);
            string state = S(R(evidence, "hunt.native", "ὤὫὣὡὫὤὦὯὢὡὬ"));
            if (state == "DISABLE" && current < lowestKnownDisable)
                lowestKnownDisable = current;
            int delta = DifficultyStep(current, state, lowestKnownDisable);
            if (delta == 0)
                return selected;
            var frame = (await w.Observe()).Frame;
            var targets = DailyNavigationDecision.Rows(frame)
                .Where(r => S(r["Type"]) == Ui && DailyNavigationDecision.ReadyInput(r))
                .SelectMany(r => Rows(r["Targets"]))
                .Where(t => B(t["Enabled"]))
                .ToArray();
            string preferred = delta > 0 ? NextDifficultyField : PrevDifficultyField;
            string pointerSuffix = delta > 0 ? "/Button - Next" : "/Button - Prev";
            var target = targets.FirstOrDefault(t => S(t["Field"]) == preferred)
                ?? targets.FirstOrDefault(t => S(t["Route"]) == "pointer" && S(t["Field"]).EndsWith(pointerSuffix, StringComparison.Ordinal));
            if (target == null)
                return selected;
            int expectedDifficulty = current + delta;
            await w.Step(O(
                ("ui", Ui),
                ("field", target["Field"]),
                ("target_id", target["Id"]),
                ("reason", delta > 0 ? "切换至更高狩猎难度" : "回退至当前可扫荡最高难度")));
            evidence = await w.WaitEvidence(
                ["hunt", "daily.currency", "missions.cache"],
                e => matches(Selected(e)) && I(Selected(e)["difficulty"]) == expectedDifficulty,
                seconds: 5,
                error: "Hunt difficulty selection did not update");
            selected = Selected(evidence);
        }
        return selected;
    }
    private static async Task<JsonObject> Select(DailyWorkflow w, string kind, int chapter = 9, string? element = null)
    {
        int expected = kind switch
        {
            "ordinary" => 0,
            "gold" => 1,
            "slime" => 2,
            "stone" => 3 + System.Array.IndexOf(Elements, element ?? "fire"),
            _ => throw new ArgumentException("Unknown hunt category")
        };
        bool Matches(JsonObject t) => N(t["typeGroupId"]) == expected && (kind != "ordinary" || N(t["packId"]) == chapter);
        var evidence = await w.Evidence("hunt", "daily.currency", "missions.cache");
        var selected = Selected(evidence);
        if (Matches(selected))
            return await EnsureHighestDifficulty(w, Matches);
        if (kind == "ordinary")
        {
            const string pin = "ὯὯὬὥὭὫὯὭὩὫὦ";
            var rows = Readings(evidence, "hunt.pins").Where(r => N(r[pin + ".HuntPackId"]) == chapter && N(r[pin + ".HuntTypeGroupId"]) == 0).ToArray();
            if (rows.Length == 0)
            {
                string chapterText = chapter.ToString(CultureInfo.InvariantCulture);
                throw HuntAdapterError("hunt.ordinary_pin_missing:" + chapterText, "notice.hunt.ordinary_pin_missing", chapterText);
            }
            Require(rows.Length == 1, "Configured ordinary chapter pin unavailable");
            string path = "/" + S(rows[0]["transform.parent.gameObject.name"]) + "/" + S(rows[0]["gameObject.name"]);
            var target = await w.Pointer("WorldMapUI", t => S(t["Route"]) == "pointer" && S(t["Field"]).EndsWith(path, StringComparison.Ordinal));
            await w.Step(O(("ui", "WorldMapUI"), ("field", target["Field"]), ("target_id", target["Id"]), ("reason", "选择设置中的章节狩猎")));
        }
        else
        {
            string tab = kind switch
            {
                "gold" => "2 - Goblin",
                "slime" => "3 - Slime",
                _ => "4 - Crystal"
            };
            if (kind != "stone" || N(selected["typeGroupId"]) is < 3 or > 7)
            {
                await w.Step(Ui, "$pointer/Layout - Button/Button - " + tab, reason: "选择狩猎分类");
                await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], e => kind == "stone" ? N(Selected(e)["typeGroupId"]) is >= 3 and <= 7 : N(Selected(e)["typeGroupId"]) == expected);
            }
            if (kind == "stone" && element != null)
            {
                // Attribute selection is non-consuming. Reobserve before each
                // bounded attempt; a dispatched pointer alone is not selection.
                const string error = "hunt.selection_not_applied";
                string field = "$pointer/SelectParent/Layout - Select/Tab - Element/UIScrollView - Element/UIViewport/UIContent/Item - Element - " + char.ToUpperInvariant(element[0]) + element[1..] + "/Button - Element";
                for (int attempt = 0; attempt < 3; attempt++)
                {
                    var current = Selected(await w.Evidence("hunt", "daily.currency", "missions.cache"));
                    if (Matches(current)) return await EnsureHighestDifficulty(w, Matches);
                    await w.Step(Ui, field, reason: "选择圣石属性");
                    try
                    {
                        await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], e => Matches(Selected(e)), seconds: 2, error: error);
                        return await EnsureHighestDifficulty(w, Matches);
                    }
                    catch (StageHostException ex) when (ex.Kind == "adapter" && ex.Message == error && attempt < 2)
                    {
                        w.Driver.Diagnostics.Event("hunt_selection_retry", O(("element", element), ("attempt", attempt + 1)));
                    }
                }
            }
        }
        await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], e => Matches(Selected(e)));
        return await EnsureHighestDifficulty(w, Matches);
    }
    private static async Task SetCount(DailyWorkflow w, int count)
    {
        Require(count > 0, "Positive hunt count required");
        var e = await w.Evidence("hunt", "daily.currency", "missions.cache");
        if (!B(R(e, "hunt.popup", "_buttonFreeOnly.IsEnable")))
        {
            await w.Step("HuntDispatchPopupUI", "_buttonFreeOnly._objectRoot", reason: "仅使用免费次数");
            e = await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], x => B(R(x, "hunt.popup", "_buttonFreeOnly.IsEnable")));
        }
        int max = I(R(e, "hunt.popup", "_sliderAutoCount.ὩὧὩὦὫὮὨὢὦὠὯ")), middle = I(R(e, "hunt.popup", "_sliderAutoCount.ὧὬὩὬὢὦὩὥὥὩὢ"));
        Require(count <= max, "Requested hunt exceeds native free maximum");
        if (N(R(e, "hunt.popup", CountPath)) == count)
            return;
        if (count == max)
        {
            await w.Step("HuntDispatchPopupUI", "_sliderAutoCount._objPlusMaxButton", reason: "一次用完当前免费次数");
            await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], x => N(R(x, "hunt.popup", CountPath)) == count);
            return;
        }
        await w.Step("HuntDispatchPopupUI", "_sliderAutoCount._objMinusMaxButton", reason: "设置免费狩猎数量");
        await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], x => N(R(x, "hunt.popup", CountPath)) == 1);
        int current = 1;
        while (current < count)
        {
            var (field, target) = CountStep(current, count, middle);
            await w.Step("HuntDispatchPopupUI", "_sliderAutoCount." + field, reason: "设置已核对的批量次数");
            await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], x => N(R(x, "hunt.popup", CountPath)) == target);
            current = target;
        }
    }
    private static StageHostException HuntAdapterError(string code, string displayKey, params string[] arguments) =>
        new("adapter", code) { Display = DailyText.Of(displayKey, DailyUserText.Describe(code), arguments) };
    internal static Exception UnavailableException(string state, string kind, int chapter = 9, string? element = null)
    {
        if (state == "DISABLE")
        {
            return kind switch
            {
                "ordinary" => HuntAdapterError("hunt.ordinary_not_unlocked:" + chapter.ToString(CultureInfo.InvariantCulture),
                    "notice.hunt.ordinary_not_unlocked", chapter.ToString(CultureInfo.InvariantCulture)),
                "gold" => HuntAdapterError("hunt.gold_not_unlocked", "message.hunt.gold_not_unlocked"),
                "slime" => HuntAdapterError("hunt.slime_not_unlocked", "message.hunt.slime_not_unlocked"),
                "stone" => HuntAdapterError("hunt.stone_not_unlocked:element." + (element ?? "fire"),
                    "notice.hunt.stone_not_unlocked", "element." + (element ?? "fire")),
                _ => new InvalidDataException("Native hunt route unavailable")
            };
        }
        return state switch
        {
            "REWARD" => HuntAdapterError("hunt.reward_pending", "message.hunt.reward_pending"),
            "SAMEDISABLE" or "PLAYDISABLE" => HuntAdapterError("hunt.dispatch_busy", "message.hunt.dispatch_busy"),
            _ => new InvalidDataException("Native hunt route unavailable")
        };
    }
    private static bool CanIsolateSubtaskError(Exception error) =>
        error is StageHostException { Kind: "adapter", HoldQueue: false }
            or InvalidDataException
            or DailyStepException { Kind: "rejected", MayHaveDispatched: false };
    private static async Task EnsureHuntUi(DailyWorkflow w)
    {
        if (await w.Has("HuntDispatchPopupUI"))
            await w.Step("HuntDispatchPopupUI", back: true, absent: "HuntDispatchPopupUI", reason: "关闭尚未提交的狩猎预览");
        if (!await w.Has(Ui))
            await w.Step("MenuUI", "_goQuickHuntDispatchButton", expect: Ui, reason: "打开狩猎与圣石环节");
        await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], e => Selected(e) != null);
    }
    private static async Task<JsonObject> Batch(DailyWorkflow w, JsonObject table, int count, long budget, string resource, string kind, int chapter = 9, string? element = null)
    {
        var e = await w.Evidence("hunt", "daily.currency", "missions.cache");
        string state = S(R(e, "hunt.native", "ὤὫὣὡὫὤὦὯὢὡὬ"));
        if (state != "ABLE")
            throw UnavailableException(state, kind, chapter, element);
        await w.Step(Ui, SelectField, expect: "HuntDispatchPopupUI", reason: "预览免费狩猎");
        await w.WaitEvidence(["hunt", "daily.currency", "missions.cache"], x => N(State(x, "hunt.popup", TablePath)["id"]) == N(table["id"]) && N(State(x, "hunt.popup", TablePath)["groupId"]) == N(table["groupId"]));
        await SetCount(w, count);
        var plan = O(("table", table), ("count", count), ("budget", budget), ("resource", resource));
        var op = await w.Transact("hunt.dispatch", plan, O(("ui", "HuntDispatchPopupUI"), ("field", "_buttonHuntDispatch._button"), ("expect", "RewardReceivePopupUI")));
        await w.Dismiss(Ui, true);
        return O(("id", op["id"]), ("result", op["result"]));
    }
    public static async Task<JsonObject> Run(DailyWorkflow w, string stage)
    {
        var h = w.Settings.Hunt;
        bool rice = stage != "stones" && h.Enabled, stones = stage is "hunting" or "stones" && h.StonesEnabled && h.TorchLimit > 0, minimal = stage == "daily_hunt_minimal";
        if (!rice && !stones)
            return DailyWorkflow.Skipped("disabled");
        await EnsureHuntUi(w);
        var operations = new JsonArray();
        var pending = new JsonArray();
        var stages = new JsonObject();
        Exception? riceError = null, stonesError = null;
        bool riceExecuted = false, stonesExecuted = false;
        if (rice)
        {
            try
            {
                await w.Refresh(Ui);
                var e = await w.Evidence("hunt", "daily.currency", "missions.cache");
                long freeBefore = N(R(e, "daily.currency", "FreeHuntingAp"));
                if (freeBefore > 0)
                {
                    var bonuses = new Dictionary<string, bool>();
                    foreach (var pair in new[] { ("gold", "_tabButtonGoblin._goBonus.activeInHierarchy"), ("slime", "_tabButtonSlime._goBonus.activeInHierarchy") })
                    {
                        var value = R(e, "hunt.native", pair.Item2);
                        Require(value is JsonValue v && v.TryGetValue<bool>(out _), "Hunt bonus unobserved");
                        bonuses[pair.Item1] = B(value);
                    }
                    string chosen = minimal ? "ordinary" : Destination(h, bonuses);
                    var table = await Select(w, chosen, h.OrdinaryChapter);
                    long free = N(R(await w.Evidence("hunt", "daily.currency", "missions.cache"), "daily.currency", "FreeHuntingAp"));
                    int cost = I(table["apPerTime"]);
                    Require(cost > 0, "Invalid hunt AP cost");
                    int count = checked((int)(free / cost));
                    if (minimal)
                        count = Math.Min(count, 1); // Explicit legacy single-hunt command only; never a prerequisite.
                    if (count > 0)
                    {
                        operations.Add(await Batch(w, table, count, free, "FreeHuntingAp", chosen, h.OrdinaryChapter));
                        riceExecuted = true;
                    }
                }
                stages["rice"] = O(("state", riceExecuted ? "completed" : "skipped"));
            }
            catch (Exception ex) when (stones && CanIsolateSubtaskError(ex))
            {
                riceError = ex;
                stages["rice"] = O(("state", "blocked"), ("error", ex.Message));
                w.Driver.Diagnostics.Event("hunting_subtask_isolated", O(("part", "rice"), ("error", ex.Message)));
                await EnsureHuntUi(w);
            }
        }
        if (stones)
        {
            try
            {
                var evidence = await w.Evidence("hunt", "daily.currency", "missions.cache");
                long spent = w.Business.Records(w.Context, "hunt.dispatch").Where(r => S(r["state"]) == "completed" && JsonNode.DeepEquals(r["cycle"], w.Context["cycle"]) && S(r["result"]?["resource"]) == "FreeTorchLightAp").Sum(r => N(r["result"]?["cost"]));
                long budget = Math.Min(N(R(evidence, "daily.currency", "FreeTorchLightAp")), Math.Max(0, h.TorchLimit - spent));
                if (budget > 0)
                {
                    string element = await StoneElement(w, h.StoneElement);
                    var table = await Select(w, "stone", element: element);
                    int cost = I(table["apPerTime"]);
                    Require(cost > 0, "Invalid torch cost");
                    int count = checked((int)(budget / cost));
                    if (count > 0)
                    {
                        operations.Add(await Batch(w, table, count, budget, "FreeTorchLightAp", "stone", element: element));
                        stonesExecuted = true;
                    }
                }
                stages["stones"] = O(("state", stonesExecuted ? "completed" : "skipped"));
            }
            catch (Exception ex) when ((riceError != null || riceExecuted) && CanIsolateSubtaskError(ex))
            {
                stonesError = ex;
                stages["stones"] = O(("state", "blocked"), ("error", ex.Message));
                w.Driver.Diagnostics.Event("hunting_subtask_isolated", O(("part", "stones"), ("error", ex.Message)));
            }
        }
        if (riceError != null || stonesError != null)
        {
            if (operations.Count == 0)
            {
                if (riceError != null && stonesError != null)
                    throw new StageHostException("adapter", $"米饭狩猎：{riceError.Message}\n圣石洞穴：{stonesError.Message}");
                ExceptionDispatchInfo.Capture((riceError ?? stonesError)!).Throw();
            }
            if (riceExecuted && stages["rice"] is JsonObject r) r["reason"] = "hunt.subtask_completed";
            if (stonesExecuted && stages["stones"] is JsonObject s) s["reason"] = "hunt.subtask_completed";
            var partial = O(("state", "partial"), ("engine", "dotnet-hunting-v2"), ("operations", operations), ("pending", pending), ("stages", stages));
            try
            {
                if (await w.Has("HuntDispatchPopupUI"))
                    await w.Step("HuntDispatchPopupUI", back: true, absent: "HuntDispatchPopupUI", reason: "关闭尚未提交的狩猎预览");
                if (await w.Has(Ui))
                    await w.Step(Ui, "_objBackButton", expect: "MenuUI", reason: "免费狩猎已核账");
            }
            catch (Exception exitError)
            {
                exitError.Data["stage_result"] = partial;
                throw;
            }
            w.Save("hunt-latest.json", partial);
            return partial;
        }
        await w.Step(Ui, "_objBackButton", expect: "MenuUI", reason: "免费狩猎已核账");
        var result = O(("state", "completed"), ("engine", "dotnet-hunting-v2"), ("operations", operations), ("pending", pending), ("stages", stages));
        w.Save("hunt-latest.json", result);
        return result;
    }
}
