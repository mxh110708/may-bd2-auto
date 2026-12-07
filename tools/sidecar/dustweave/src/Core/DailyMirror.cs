using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

public static class DailyMirror
{
    public const string FollowupStage = "mirror_followup";
    public const string SettlementDaySkipReason = "mirror_settlement_day_reserved";
    private sealed class PeriodClosed : Exception { }
    internal static (bool IsSettlementDay, string Source, long FinishTicks) SettlementDay(JsonObject evidence, DateTimeOffset? utcNow = null)
    {
        var rows = Readings(evidence, "mirror.period").ToArray();
        if (rows.Length == 1 && rows[0]["$self"] is JsonObject p && B(p["Ready"]))
        {
            string state = S(p["State"]);
            long serverNow = N(p["ServerNowTicks"]);
            long dailyReset = N(p["DailyResetTicks"]);
            long seasonFinish = N(p["SeasonFinishTicks"]);
            if (state == "ScheduleCalculate")
                return (true, "server_schedule_calculate", seasonFinish);
            if (serverNow > 0 && dailyReset > serverNow && seasonFinish > 0)
                return (seasonFinish > serverNow && seasonFinish <= dailyReset, "server_schedule", seasonFinish);
            if (serverNow > 0 && dailyReset > serverNow)
                return (DailyGameClock.DayOfWeekFromResetTicks(dailyReset) == DayOfWeek.Sunday, "server_clock_sunday", 0);
        }
        return (DailyGameClock.GameDayOfWeek(utcNow ?? DateTimeOffset.UtcNow) == DayOfWeek.Sunday, "utc_kst_sunday", 0);
    }
    public static bool IsSettlementDay(JsonObject evidence, DateTimeOffset? utcNow = null) => SettlementDay(evidence, utcNow).IsSettlementDay;
    internal static JsonObject SettlementDaySkippedResult(int remainingFree, string source, long finishTicks)
    {
        var result = O(("state", "skipped"), ("reason", SettlementDaySkipReason), ("rounds", new JsonArray()),
            ("free_spent", 0), ("remaining_free", Math.Max(0, remainingFree)), ("settlement_source", source), ("engine", "dotnet-mirror-v1"));
        if (finishTicks > 0) result["settlement_finish_ticks"] = finishTicks;
        return result;
    }
    internal static JsonObject? BackgroundState(JsonObject evidence)
    {
        var rows = Readings(evidence, "mirror.background").ToArray();
        return rows.Length == 1 && rows[0]["$self"] is JsonObject bg && B(bg["Ready"]) ? bg : null;
    }
    internal static JsonObject? BackgroundModeState(JsonObject evidence, string mode)
    {
        var bg = BackgroundState(evidence);
        if (bg == null) return null;
        if (bg["Modes"] is JsonArray modes)
        {
            foreach (var row in Rows(modes))
                if (string.Equals(S(row["Mode"]), mode, StringComparison.OrdinalIgnoreCase))
                    return row;
        }
        return string.Equals(mode, "Pvp", StringComparison.OrdinalIgnoreCase) ? bg : null;
    }
    private static string? BackgroundModeForPack(int? packId, int? packType) =>
        packId == 3001 || packType == 2 ? "Pvp"
        : packId == 3008 || packType == 10 ? "Colosseum"
        : null;
    private static string? BackgroundModeForScene(string scene) =>
        scene == "Map3001_001" ? "Pvp"
        : scene == "Map3008_001" ? "Colosseum"
        : null;
    internal static bool BackgroundActive(JsonObject evidence) =>
        BackgroundState(evidence) is { } bg && (B(bg["IsRunning"]) || B(bg["HasUnconfirmedResult"]));
    internal static bool BackgroundRunningForPack(JsonObject evidence, int? packId, int? packType) =>
        BackgroundModeForPack(packId, packType) is { } mode && BackgroundModeState(evidence, mode) is { } state && B(state["IsRunning"]);
    internal static bool BackgroundHasUnconfirmedForPack(JsonObject evidence, int? packId, int? packType) =>
        BackgroundModeForPack(packId, packType) is { } mode && BackgroundModeState(evidence, mode) is { } state && !B(state["IsRunning"]) && B(state["HasUnconfirmedResult"]);
    internal static bool BackgroundBlocksCurrentPack(JsonObject evidence, string scene)
    {
        var bg = BackgroundState(evidence);
        if (bg == null) return false;
        if (B(bg["CurrentPackRunning"]) || B(bg["CurrentPackUnconfirmed"])) return true;
        if (BackgroundModeForScene(scene) is { } mode && BackgroundModeState(evidence, mode) is { } state)
            return B(state["IsRunning"]) || B(state["HasUnconfirmedResult"]);
        return false;
    }
    private static bool BackgroundResultReady(JsonObject evidence)
    {
        var bg = BackgroundState(evidence);
        if (bg == null) return false;
        if (!B(bg["IsRunning"]) && (B(bg["HasUnconfirmedResult"]) || N(bg["TotalBattleCount"]) > 0))
            return true;
        return bg["Modes"] is JsonArray modes && Rows(modes).Any(m => !B(m["IsRunning"]) && (B(m["HasUnconfirmedResult"]) || N(m["TotalBattleCount"]) > 0));
    }
    internal static string Period(JsonObject evidence)
    {
        var rows = Readings(evidence, "mirror.period").ToArray();
        if (rows.Length != 1 || rows[0]["$self"] is not JsonObject p || !B(p["Ready"])) return "unknown";
        return S(p["State"]) switch {
            "ScheduleSeason" => "open",
            "ScheduleOffSeason" or "ScheduleCalculate" or "ScheduleComingSoon" or "ScheduleTraining" => "closed",
            _ => "unknown"
        };
    }
    private static async Task RequireOpen(DailyWorkflow w)
    {
        double end = w.Time + 5;
        do {
            string period = Period(await w.Evidence("mirror"));
            if (period == "open") return;
            if (period == "closed") throw new PeriodClosed();
            await w.Delay(250);
        } while (w.Time < end);
        throw new StageHostException("adapter", "mirror_period_unavailable");
    }
    private const string Auto = "BattleAutoSettingPopupUI", Boost = "BattleAutoCurrencyAccelSettingPopupUI", BoostValue = "ὣὤὥὪὥὡὥὢὧὮὠ", Count = "ὯὠὭὣὮὠὯὬὤὯὠ", Slider = "_sliderCount.ὮὢὥὯὥὧὤὭὨὨὪ";
    private static readonly string[] RankWindows = ["PVPClassUpUI", "PVPHistoryUI", "PVPSeasonRewardPopupUI", "PVPSeasonEndPopupUI"];
    private static readonly string[] ReadyPaths = ["ὣὤὥὦὯὦὩὤὨὠὪ", "ὪὯὣὥὬὫὬὩὠὮὠ", "ὮὬὧὦὣὠὠὤὮὦὧ"];
    public static DailyBusinessProof Proof() => CreateProof(false);
    public static DailyBusinessProof ScheduledProof() => CreateProof(true);
    private static DailyBusinessProof CreateProof(bool scheduled) => new("mirror.end", "mirror", ["mirror"],
        (op, events, after) => Verify(op["before"]!.AsObject(), events, after, I(op["scope"]!["multiplier"]), BatchCount(op),
            scheduled && Guid.TryParseExact(S(op["scope"]?["scheduled_run"]), "N", out _) && B(op["scope"]?["allow_paid"])),
        ["mirror.matching", "mirror.end"], CanResume: (op, current) =>
            JsonNode.DeepEquals(op["cycle"], current.Context["cycle"]) &&
            DailyEvidence.SameActor(op["before"]!["Frame"]!.AsObject(), current.Frame) &&
            S(current.Frame["Scene"]) == "Map3001_001" &&
            (DailyNavigationDecision.Phase(current.Frame, "mirror") == "owned_battle" ||
             DailyNavigationDecision.Types(current.Frame).Overlaps(["BattleUI_PVP", "PVPMatchingUI", "PVPAutoHistoryPopupUI", "BattleResultUI"])));
    // Old journals represent a single battle and remain readable after upgrading.
    private static int BatchCount(JsonObject op) => op["scope"]?["repetitions"] == null ? 1 : I(op["scope"]!["repetitions"]);
    internal static bool CanRetireHistorical(JsonObject op, DailyStageFrame current)
    {
        if (S(op["role"]) != "mirror.end" || op["before"]?["Frame"] is not JsonObject prior ||
            op["cycle"] == null || current.Context["cycle"] == null) return false;
        if (current.Context["actor"] is not JsonArray actor || actor.Count != 5 ||
            new[] { "ProcessId", "ProcessStartTicks", "Instance", "AccountKey", "PlayerKey" }
                .Where((key, i) => actor[i] == null || !JsonNode.DeepEquals(current.Frame[key], actor[i])).Any()) return false;
        // Current idle UI plus fresh ticket data, not a day/process change, is
        // what permits replanning. An active match/result is never retired here.
        if (prior["ProcessId"] == null || prior["ProcessStartTicks"] == null || current.Frame["ProcessId"] == null || current.Frame["ProcessStartTicks"] == null) return false;
        bool sameProcess = JsonNode.DeepEquals(prior["ProcessId"], current.Frame["ProcessId"]) &&
            JsonNode.DeepEquals(prior["ProcessStartTicks"], current.Frame["ProcessStartTicks"]);
        // The auto button also appears BETWEEN native batch battles. In the same
        // process only leaving that battle surface proves the batch has ended.
        if (sameProcess && DailyNavigationDecision.Types(current.Frame).Contains("BattleUI_PVP")) return false;
        if (!new[] { "AccountKey", "PlayerKey" }.All(k => prior[k] != null && JsonNode.DeepEquals(prior[k], current.Frame[k]))) return false;
        if (!JsonNode.DeepEquals(op["account"], current.Context["actor"]?[3]) || !JsonNode.DeepEquals(op["player"], current.Context["actor"]?[4]) ||
            !JsonNode.DeepEquals(op["server"], current.Context["server"])) return false;
        var phase = DailyNavigationDecision.Phase(current.Frame, "mirror");
        if (phase is not ("page" or "owned_lobby") || DailyNavigationDecision.Types(current.Frame).Overlaps(
            ["PVPMatchingUI", "BattleResultUI", "PVPAutoHistoryPopupUI", "BattlePauseUI", "BattlePopupUI"])) return false;
        return DailyNavigationDecision.Rows(current.Frame).Any(r => S(r["Type"]) is "MenuUI" or "GameFieldDefaultUI" or "BattleUI_PVP" &&
            DailyNavigationDecision.ReadyInput(r, false) && DailyNavigationDecision.Blockers(current.Frame, S(r["Type"]), DailyNavigationPolicy.Load()).Length == 0);
    }
    // A slow but advancing batch has no fixed wall-clock cutoff. Only new,
    // accepted replies for this actor extend its bounded inactivity window.
    internal sealed class BatchWait(JsonObject operation, double started)
    {
        internal const double IdleSeconds = 300;
        private double lastProgress = started;
        private int matching, settled;
        internal int Total => BatchCount(operation);
        internal void Observe(JsonArray events, JsonObject after, double now)
        {
            var accepted = Array(Rows(events).Where(e => S(e["Error"]) == "" && N(e["ErrorCode"]) == 0));
            int matches = Math.Min(Total, DailyWorkProgress.Responses(operation, accepted, after, "mirror.matching"));
            int ends = Math.Min(Total, DailyWorkProgress.Responses(operation, accepted, after, "mirror.end"));
            if (matches > matching || ends > settled) lastProgress = now;
            matching = Math.Max(matching, matches); settled = Math.Max(settled, ends);
        }
        internal bool Expired(double now) => now - lastProgress >= IdleSeconds;
        internal double Remaining(double now) => Math.Max(0, lastProgress + IdleSeconds - now);
        internal StageHostException Timeout() => new("pending", $"mirror.batch_stalled: {settled}/{Total}") { HoldQueue = true };
    }
    public static JsonObject Tickets(JsonObject e) => O(("free", R(e, "mirror.currency", "PvpTicket")), ("paid", R(e, "mirror.currency", "PvpTicketStack")));
    public static int Allocation(int multiplier, int free)
    {
        Require(multiplier is >= 1 and <= 40 && free >= 0, "Invalid Mirror free budget");
        return Math.Min(multiplier, free);
    }
    public static void Debit(JsonObject before, JsonObject after, int cost)
    {
        Require(new[] { "free", "paid" }.All(k => before[k] != null && after[k] != null && N(before[k]) >= 0 && N(after[k]) >= 0), "Mirror tickets incomplete");
        Require(N(before["free"]) - N(after["free"]) == cost && N(before["paid"]) == N(after["paid"]), "Mirror ticket debit differs; paid tickets must not change");
    }
    public static void ValidateReady(JsonObject e, int cost) => ValidateReady(e, cost, 1);
    public static void ValidateReady(JsonObject e, int cost, int repetitions, bool allowPaid = false, bool background = false)
    {
        Require(cost is >= 1 and <= 40 && repetitions > 0 && (long)cost * repetitions <= int.MaxValue, "Invalid Mirror free budget");
        var tickets = Tickets(e);
        Debit(tickets, tickets, 0);
        var auto = Readings(e, "mirror.auto").Single();
        bool bgReady = !auto.ContainsKey("_buttonBackground.IsOn()") || B(auto["_buttonBackground.IsOn()"]) == background;
        bool skipReady = background || (auto.ContainsKey("_buttonSkip.IsOn()") ? B(auto["_buttonSkip.IsOn()"]) : !auto.ContainsKey("_buttonSkip.IsEnable") || B(auto["_buttonSkip.IsEnable"]));
        Require(N(R(e, "mirror.auto", BoostValue)) == cost && N(R(e, "mirror.auto", Count)) == repetitions &&
            R(e, "mirror.auto", "_buttonFreeOnly.IsEnable") is JsonValue toggle && toggle.TryGetValue<bool>(out var freeOnly) && freeOnly == !allowPaid &&
            bgReady && skipReady &&
            N(tickets["free"]) + (allowPaid ? N(tickets["paid"]) : 0) >= (long)cost * repetitions, "Mirror multiplier/repetitions/ticket permission changed");
    }
    public static JsonObject Verify(JsonObject before, JsonArray events, JsonObject after, int cost) => Verify(before, events, after, cost, 1);
    public static JsonObject Verify(JsonObject before, JsonArray events, JsonObject after, int cost, int repetitions, bool allowPaid = false)
    {
        ValidateReady(before, cost, repetitions, allowPaid);
        Responses("mirror.matching", events, before, after, repetitions, repetitions, alternating: true);
        var results = Responses("mirror.end", events, before, after, repetitions, repetitions, alternating: true);
        var order = Rows(events).Where(e => S(e["Role"]) is "mirror.matching" or "mirror.end").OrderBy(e => N(e["Sequence"]));
        Require(order.Select(e => S(e["Role"]) + ":" + S(e["Kind"])).SequenceEqual(Enumerable.Range(0, repetitions).SelectMany(_ =>
            new[] { "mirror.matching:request", "mirror.matching:response", "mirror.end:request", "mirror.end:response" })), "Mirror batch response order differs");
        int total = checked(cost * repetitions);
        if (!allowPaid) Debit(Tickets(before), Tickets(after), total);
        else
        {
            var from = Tickets(before); var to = Tickets(after);
            Debit(from, from, 0); Debit(to, to, 0);
            long free = N(from["free"]) - N(to["free"]), paid = N(from["paid"]) - N(to["paid"]);
            Require(free >= 0 && paid >= 0 && free + paid == total, "Mirror scheduled ticket debit differs");
        }
        return O(("cost", total), ("multiplier", cost), ("repetitions", repetitions), ("remaining", Tickets(after)),
            ("native_result", results[^1]), ("native_results", Array(results)));
    }
    public static string BoostButton(int delta) => delta == 0 ? throw new ArgumentException("Multiplier already selected") : delta >= 10 ? "_objPlus10Button" : delta <= -10 ? "_objMinus10Button" : delta > 0 ? "_objPlusButton" : "_objMinusButton";
    private static async Task<JsonObject> Target(DailyWorkflow w, string ui, string? field = null, string? suffix = null)
    {
        var rows = DailyNavigationDecision.Rows((await w.Observe()).Frame).Where(r => S(r["Type"]) == ui).ToArray();
        Require(rows.Length == 1, "Mirror surface unavailable: " + ui);
        var enabled = Rows(rows[0]["Targets"]).Where(t => B(t["Enabled"])).ToArray();
        JsonObject[] choices = field != null
            ? enabled.Where(t => S(t["Field"]) == field).ToArray()
            : [];
        if (choices.Length == 0 && suffix != null)
            choices = enabled.Where(t => S(t["Field"]).EndsWith(suffix, StringComparison.Ordinal)).ToArray();
        Require(choices.Length > 0 && choices.Select(t => S(t["Id"])).Distinct().Count() == 1, "Mirror target is ambiguous");
        return choices[0];
    }
    private static async Task Click(DailyWorkflow w, string ui, string? field = null, string? suffix = null, string? expect = null, string? absent = null)
    {
        var t = await Target(w, ui, field, suffix);
        var action = O(("ui", ui), ("field", t["Field"]), ("target_id", t["Id"]), ("reason", "推进原生镜中日常"));
        if (ui is Auto or Boost)
            action["native"] = true;
        if (expect != null)
            action["expect"] = expect;
        if (absent != null)
            action["absent"] = absent;
        await w.Step(action);
    }
    private static bool PresentationReady(JsonObject e, string ui) =>
        ReadyPaths.All(p => B(R(e, "mirror.presentation." + ui, p))) &&
        (!B(R(e, "mirror.presentation." + ui, "ὫὥὧὬὭὫὡὠὠὪὠ")) || !B(R(e, "mirror.presentation." + ui, "ὦὡὮὫὧὠὮὡὭὭὬ")));
    private static async Task Presented(DailyWorkflow w, string ui) =>
        await w.WaitEvidence(["mirror"], e => PresentationReady(e, ui), 20, "镜中结算动画尚未结束");

    private static bool ConfirmedSettlement(DailyWorkflow w, JsonObject evidence)
    {
        // A completed batch can survive a connector reload in the same game.
        // Game/process/account/cycle and current ticket totals must still agree.
        var frame = evidence["Frame"]!.AsObject();
        var prior = w.Business.Records(w.Context, "mirror.end").Where(r => JsonNode.DeepEquals(r["cycle"], w.Context["cycle"]) &&
            DailyHomeProof.SameGameAccount(r["before"]!["Frame"]!.AsObject(), frame)).OrderByDescending(r => N(r["at"])).FirstOrDefault();
        return prior != null && S(prior["state"]) == "completed" && JsonNode.DeepEquals(prior["result"]?["remaining"], Tickets(evidence));
    }

    // Seasonal/rank presentation belongs to cartridge arrival as well as battle cleanup.
    // Handle one observed page per iteration so a delayed follow-up cannot deadlock the
    // outer wait for the field UI. This never selects a match or changes a ticket budget.
    public static async Task<bool> RecoverRankPresentation(DailyWorkflow w, JsonObject frame)
    {
        if (S(frame["Scene"]) != "Map3001_001") return false;
        // A batch summary may arrive after BattleResultUI closes and cover the
        // class-up page. Drain the visible owned summary before the rank below it.
        const string summary = "PVPAutoHistoryPopupUI";
        var row = DailyNavigationDecision.Rows(frame).Where(r => RankWindows.Contains(S(r["Type"])) || S(r["Type"]) == summary).OrderByDescending(r => N(r["Order"])).FirstOrDefault();
        if (row == null) return false;
        string ui = S(row["Type"]);
        var e = await w.Evidence("mirror");
        var current = e["Frame"]!.AsObject();
        var same = DailyNavigationDecision.Rows(current).SingleOrDefault(r => S(r["Type"]) == ui && N(r["Id"]) == N(row["Id"]));
        if (S(current["Scene"]) != S(frame["Scene"]) || same == null) return true;
        if (ui == summary && !ConfirmedSettlement(w, e) && !BackgroundResultReady(e) && S(same["NativeContext"]) is not ("colosseum_auto_history" or "pvp_background_history")) return false;
        var blockers = DailyNavigationDecision.Blockers(current, ui, DailyNavigationPolicy.Load());
        if (blockers.Length != 0)
        {
            // Higher-order known stage result popups (e.g. EquipmentBatchUpgradeResultPopupUI
            // at order 1000 above PVPClassUpUI at order 800) must close before the rank page.
            if (blockers.All(DailyResults.CleanupPopups.Contains))
                return false;
            throw new StageHostException("adapter", "镜中段位展示被其他窗口遮挡，保留现场。");
        }
        if (!DailyNavigationDecision.ReadyInput(same) || !PresentationReady(e, ui))
        {
            await w.Delay(150);
            return true;
        }
        try
        {
            await w.Step(ui, ui == "PVPClassUpUI" ? "_objCancelButton" : null, back: ui != "PVPClassUpUI", absent: ui,
                reason: ui == summary ? "关闭已核账的自动战斗汇总" : "结束原生段位与赛季奖励展示");
        }
        catch (DailyStepException error) when (IsCleanupPreemption(error))
        {
            // The page closed or a known Mirror overlay arrived before input; re-observe, never repeat an uncertain click.
            if (!await CanRetryCleanup(w, ui))
                throw;
        }
        return true;
    }
    private static async Task Rank(DailyWorkflow w)
    {
        double end = w.Time + 45;
        while (w.Time < end)
        {
            var frame = (await w.Observe()).Frame;
            var types = DailyNavigationDecision.Types(frame);
            if (!types.Overlaps(RankWindows) && !types.Contains("PVPAutoHistoryPopupUI")) return;
            if (!await RecoverRankPresentation(w, frame))
            {
                if (!types.Overlaps(RankWindows)) return;
                throw new StageHostException("adapter", "镜中段位窗口不在镜中场景，保留现场。");
            }
        }
        throw new StageHostException("adapter", "镜中段位窗口未结束，未重发战斗。");
    }
    private static async Task Ready(DailyWorkflow w)
    {
        double end = w.Time + 60;
        while (w.Time < end)
        {
            await Rank(w);
            await RequireOpen(w);
            await DailyTravel.Ready(w, "BattleUI_PVP");
            var e = await w.Evidence("mirror");
            var v = Readings(e, "mirror.input").Single();
            bool ready = B(v["ὨὬὬὯὫὨὦὧὨὩὭ"]) && B(v["ὤὬὮὠὨὮὣὯὩὩὡ"]) && !new[] { "ὣὩὫὪὫὨὣὣὦὯὭ", "ὯὩὮὪὦὡὠὤὬὯὭ", "ὨὠὪὠὪὠὠὬὨὪὩ", "ὧὡὭὫὯὫὨὮὡὬὨ", "ὢὩὫὪὪὦὤὨὠὬὢ", "ὡὥὩὮὢὧὢὫὡὯὢ" }.Any(p => B(v[p])) && ReadyPaths.Take(2).All(p => B(R(e, "mirror.ready", p)));
            if (ready)
            {
                await Target(w, "BattleUI_PVP", suffix: "/Button - AutoSetting");
                return;
            }
            await w.Delay(150);
        }
        throw new StageHostException("adapter", "镜中备战尚未就绪。");
    }
    private static async Task Enter(DailyWorkflow w)
    {
        await RequireOpen(w);
        await Rank(w);
        if (await w.Has("BattleUI_PVP"))
        {
            if (!await w.Has(Auto) && !await w.Has(Boost))
                await Ready(w);
            return;
        }
        if (!await DailyTravel.Enter(w, 1, "mirror.pack", packId: 3001))
            throw new StageHostException("adapter", "当前账号没有镜中卡带入口。");
        await Rank(w);
        await DailyTravel.Ready(w, "GameFieldDefaultUI");
        await w.Step(O(("ui", "GameFieldDefaultUI"), ("mirror_entry", true), ("expect", "BattleUI_PVP"), ("timeout", 60), ("reason", "进入原生镜中备战")));
        await Ready(w);
    }
    private static async Task Prepare(DailyWorkflow w, int cost, int repetitions, bool allowPaid = false, bool bounded = false, bool background = false)
    {
        await RequireOpen(w);
        await Rank(w);
        if (await w.Has(Boost))
            await w.Step(Boost, back: true, absent: Boost, expect: Auto);
        if (!await w.Has(Auto))
            await Click(w, "BattleUI_PVP", suffix: "/Button - AutoSetting", expect: Auto);
        if (N(R(await w.Evidence("mirror"), "mirror.auto", BoostValue)) != cost)
        {
            await Click(w, Auto, field: "_btnSettingBoost", expect: Boost);
            bool done = false;
            for (int i = 0; i < 45; i++)
            {
                var e = await w.Evidence("mirror");
                int current = I(R(e, "mirror.boost", Slider));
                if (current == cost)
                {
                    done = true;
                    break;
                }
                string button = BoostButton(cost - current), name = S(R(e, "mirror.boost", "_sliderCount." + button + ".name"));
                await Click(w, Boost, field: "_sliderCount." + button, suffix: name.Length > 0 ? "/" + name : null);
                await w.WaitEvidence(["mirror"], x => N(R(x, "mirror.boost", Slider)) != current, 5, "镜中倍率选择未推进");
            }
            Require(done, "Mirror multiplier did not converge");
            await Click(w, Boost, field: "_btnOk", absent: Boost, expect: Auto);
            await w.WaitEvidence(["mirror"], e => N(R(e, "mirror.auto", BoostValue)) == cost);
        }
        if (B(R(await w.Evidence("mirror"), "mirror.auto", "_buttonFreeOnly.IsEnable")) == allowPaid)
        {
            await Click(w, Auto, field: "_buttonFreeOnly._objectRoot", suffix: "/FreeOnly/Button - Toggle");
            await w.WaitEvidence(["mirror"], e => B(R(e, "mirror.auto", "_buttonFreeOnly.IsEnable")) == !allowPaid, 5, "镜中免费开关状态未更新");
        }
        var toggleState = Readings(await w.Evidence("mirror"), "mirror.auto").Single();
        bool bgOn = toggleState.ContainsKey("_buttonBackground.IsOn()") && B(toggleState["_buttonBackground.IsOn()"]);
        bool skipOn = toggleState.ContainsKey("_buttonSkip.IsOn()") ? B(toggleState["_buttonSkip.IsOn()"]) : B(toggleState["_buttonSkip.IsEnable"]);
        if (bgOn != background || (!background && !skipOn))
        {
            await w.Step(O(("ui", Auto), ("operation", "mirror_toggle"), ("value", background ? 1 : 0),
                ("items", new JsonArray(background ? 0 : 1)),
                ("reason", background ? "开启镜中后台战斗" : "开启镜中跳过战斗")));
            await w.WaitEvidence(["mirror"], e =>
            {
                var row = Readings(e, "mirror.auto").Single();
                bool curBg = row.ContainsKey("_buttonBackground.IsOn()") && B(row["_buttonBackground.IsOn()"]);
                bool curSkip = row.ContainsKey("_buttonSkip.IsOn()") ? B(row["_buttonSkip.IsOn()"]) : B(row["_buttonSkip.IsEnable"]);
                return curBg == background && (background || curSkip);
            }, 10, "镜中后台或跳过开关状态未更新");
        }
        var configured = await w.Evidence("mirror");
        if (bounded && N(R(configured, "mirror.auto", Count)) != repetitions)
        {
            Require(repetitions is >= 1 and <= 10, "Invalid scheduled batch size");
            // This popup does not instantiate every optional +/- button. Use the
            // game's own slider setter, which also refreshes its count and price.
            await w.Step(O(("ui", Auto), ("operation", "mirror_count"), ("value", repetitions),
                ("items", new JsonArray(allowPaid ? 1 : 0))));
            await w.WaitEvidence(["mirror"], e => N(R(e, "mirror.auto", Count)) == repetitions);
        }
        else if (N(R(configured, "mirror.auto", Count)) != repetitions)
        {
            // The game's maximum is floor(free tickets / multiplier) after FreeOnly is enabled.
            string name = S(R(configured, "mirror.auto", "_sliderAutoCount._objPlusMaxButton.name"));
            Require(name.Length > 0, "Mirror continuous battle selector unavailable");
            await Click(w, Auto, field: "_sliderAutoCount._objPlusMaxButton", suffix: "/" + name);
        }
        await w.WaitEvidence(["mirror"], e => { ValidateReady(e, cost, repetitions, allowPaid, background); return true; });
    }
    public static async Task<DailyMirrorScheduledBatch> ScheduledBatch(DailyWorkflow w, string runId, int maximum, bool allowPaid, Action<int> submitted)
    {
        Require(Guid.TryParseExact(runId, "N", out _) && maximum is >= 1 and <= 10, "Invalid scheduled run");
        // Standalone schedules may follow another tool's page. Normalize known
        // non-battle pages before reconciling old journals; active battles are
        // preserved by the shared navigator and still require owned evidence.
        await w.Enter("mirror");
        await Recover(w);
        if (DailyNavigationDecision.Types((await w.Observe()).Frame).Overlaps(["PVPAutoHistoryPopupUI", "BattleResultUI"]))
        {
            Require(ConfirmedSettlement(w, await w.Evidence("mirror")), "Mirror result lacks a confirmed settlement");
            await Cleanup(w, false);
        }
        try
        {
            await RequireOpen(w);
            var before = Tickets(await w.Evidence("mirror")); Debit(before, before, 0);
            int count = (int)Math.Min(maximum, N(before["free"]) + (allowPaid ? N(before["paid"]) : 0));
            if (count == 0) return new(0, 0, "no_tickets");
            await Enter(w);
            await Prepare(w, 1, count, allowPaid, bounded: true);
            var target = await Target(w, Auto, field: "_currencyButtonOK");
            // This callback must persist the count reservation before native dispatch.
            submitted(count);
            var operation = await w.Transact("mirror.end", O(("multiplier", 1), ("repetitions", count), ("scheduled_run", runId), ("allow_paid", allowPaid), ("free_only", !allowPaid)),
                O(("ui", Auto), ("field", target["Field"]), ("target_id", target["Id"]), ("native", true)), seconds: 300);
            var after = Tickets(operation["after"]!.AsObject());
            long paid = N(before["paid"]) - N(after["paid"]);
            // Return the receipt before presentation cleanup. A later network failure
            // must not make a fully settled batch uncertain or replay it.
            return new(count, paid);
        }
        catch (Exception error) when (error is PeriodClosed || error is DailyStepException step && step.DefinitelyNotDispatched && step.RejectionCode == "mirror_period_closed")
        { return new(0, 0, "season_closed"); }
    }
    private static async Task Cleanup(DailyWorkflow w, bool reenter)
    {
        double end = w.Time + 45;
        while (w.Time < end)
        {
            var f = (await w.Observe()).Frame;
            if (await DailyTravel.RecoverPresentation(w, f))
                continue;
            var types = DailyNavigationDecision.Types(f);
            if (types.Overlaps(RankWindows))
            {
                await Rank(w);
                continue;
            }
            if (types.Contains("PVPAutoHistoryPopupUI"))
            {
                await Presented(w, "PVPAutoHistoryPopupUI");
                try
                {
                    await w.Step("PVPAutoHistoryPopupUI", back: true, absent: "PVPAutoHistoryPopupUI", reason: "关闭已核账的自动战斗汇总");
                }
                catch (DailyStepException e) when (IsCleanupPreemption(e))
                {
                    if (await CanRetryCleanup(w, "PVPAutoHistoryPopupUI"))
                        continue;
                    throw;
                }
                continue;
            }
            if (types.Contains("BattleResultUI"))
            {
                await Presented(w, "BattleResultUI");
                f = (await w.Observe()).Frame;
                if (await DailyTravel.RecoverPresentation(w, f))
                    continue;
                types = DailyNavigationDecision.Types(f);
                if (types.Overlaps(RankWindows) || types.Contains("PVPAutoHistoryPopupUI"))
                    continue;
                var row = DailyNavigationDecision.Rows(f).FirstOrDefault(r => S(r["Type"]) == "BattleResultUI");
                if (row == null)
                    continue;
                var exits = Rows(row["Targets"]).Where(t => B(t["Enabled"]) && S(t["Field"]) is "_objectWinExitButton" or "_objectLoseExitButton").ToArray();
                if (exits.Length == 1)
                {
                    var pointer = Rows(row["Targets"]).Single(t => JsonNode.DeepEquals(t["Id"], exits[0]["Id"]) && S(t["Route"]) == "pointer");
                    try
                    {
                        await w.Step(O(("ui", "BattleResultUI"), ("field", pointer["Field"]), ("target_id", pointer["Id"]), ("reason", "退出已核账的镜中战斗")));
                    }
                    catch (DailyStepException e) when (IsCleanupPreemption(e))
                    {
                        if (await CanRetryCleanup(w, "BattleResultUI"))
                            continue;
                        throw;
                    }
                    await DailyTravel.Ready(w, "GameFieldDefaultUI", absent: ["BattleUI_PVP", "BattleResultUI"]);
                    if (reenter)
                        await Enter(w);
                    return;
                }
            }
            else if (types.Contains("BattleUI_PVP"))
            {
                try
                {
                    await Target(w, "BattleUI_PVP", suffix: "/Button - AutoSetting");
                    return;
                }
                catch (InvalidDataException) { }
            }
            else if (types.Contains("GameFieldDefaultUI"))
            {
                if (reenter)
                    await Enter(w);
                return;
            }
            await w.Delay(200);
        }
        throw new StageHostException("adapter", "镜中结算尚未结束；已确认的战斗不会重复执行。");
    }
    private static bool IsCleanupPreemption(DailyStepException e) =>
        e.Kind == "rejected" && e.DefinitelyNotDispatched &&
        (e.PresentationChanged || e.RejectionCode == "foreground_popup" ||
         e.Message == "rejected: foreground_popup" ||
         e.Message.StartsWith("Foreground popup needs handling:", StringComparison.Ordinal));
    private static async Task<bool> CanRetryCleanup(DailyWorkflow w, string targetUi)
    {
        var next = (await w.Observe()).Frame;
        if (await DailyTravel.RecoverPresentation(w, next))
            return true;
        var types = DailyNavigationDecision.Types(next);
        if (types.Overlaps(RankWindows) || types.Contains("PVPAutoHistoryPopupUI") || !types.Contains(targetUi))
            return true;
        return DailyNavigationDecision.Blockers(next, targetUi, DailyNavigationPolicy.Load()).Length == 0;
    }
    private static async Task Recover(DailyWorkflow w)
    {
        var waits = new Dictionary<string, BatchWait>();
        double idleSince = w.Time;
        while (true)
        {
            var frame = await w.Observe();
            string phase = DailyNavigationDecision.Phase(frame.Frame, "mirror");
            var pending = w.Business.Records(w.Context, "mirror.end").Where(DailyManagedBusiness.Pending).ToArray();
            if (pending.Length > 0)
            {
                idleSince = w.Time;
                await w.Business.ReconcileAsync(w.Context);
                pending = w.Business.Records(w.Context, "mirror.end").Where(DailyManagedBusiness.Pending).ToArray();
                foreach (var op in pending)
                {
                    string id = S(op["id"]);
                    if (!waits.TryGetValue(id, out var wait)) waits[id] = wait = new BatchWait(op, w.Time);
                    if (op["events"] is JsonArray events)
                        wait.Observe(events, O(("Frame", frame.Frame)), w.Time);
                    if (wait.Expired(w.Time)) throw wait.Timeout();
                }
            }
            if (phase != "owned_battle" && pending.Length == 0)
            {
                return;
            }
            Require(w.Business.Records(w.Context, "mirror.end").Any(r => S(r["state"]) is "dispatching" or "unknown" or "completed" && DailyEvidence.SameActor(r["before"]!["Frame"]!.AsObject(), frame.Frame)), "Active Mirror battle has no owned journal");
            if (pending.Length == 0 && w.Time - idleSince >= BatchWait.IdleSeconds)
                throw new StageHostException("pending", "原镜中战斗仍在结算，保留现场。") { HoldQueue = true };
            await w.Delay(500);
        }
    }
    private static async Task LeaveUnusedLobby(DailyWorkflow w)
    {
        try
        {
            var frame = (await w.Observe()).Frame;
            var types = DailyNavigationDecision.Types(frame);
            if (types.Overlaps(["PVPMatchingUI", "BattleResultUI", "PVPAutoHistoryPopupUI"])) return;
            if (DailyNavigationDecision.Phase(frame, "mirror") != "owned_lobby" && !types.Overlaps([Auto, Boost])) return;
            if (w.Business.Records(w.Context, "mirror.end").Any(DailyManagedBusiness.Pending)) return;
            if (await w.Has(Boost)) await w.Step(Boost, back: true, absent: Boost);
            if (await w.Has(Auto)) await w.Step(Auto, back: true, absent: Auto);
            if (DailyNavigationDecision.Phase((await w.Observe()).Frame, "mirror") == "owned_lobby" && await w.Has("BattleUI_PVP"))
            {
                await w.Step("BattleUI_PVP", back: true);
                await DailyTravel.Ready(w, "GameFieldDefaultUI", absent: ["BattleUI_PVP"]);
            }
        }
        catch { }
    }
    public static async Task<JsonObject> RunFollowup(DailyWorkflow w)
    {
        if (!w.Settings.Mirror.Enabled) return DailyWorkflow.Skipped("disabled");
        await Recover(w);
        var initialEvidence = await w.Evidence("mirror");
        int free = I(Tickets(initialEvidence)["free"]);
        if (free <= 0)
            return O(("state", "skipped"), ("reason", "no_new_free_tickets"), ("rounds", new JsonArray()), ("free_spent", 0), ("remaining_free", 0), ("engine", "dotnet-mirror-v1"));
        if (BackgroundState(initialEvidence) is { } runningBg && B(runningBg["IsRunning"]))
            return O(("state", "skipped"), ("mode", "background_already_running"), ("reason", "mirror_followup_background_running"), ("rounds", new JsonArray()), ("free_spent", 0), ("remaining_free", free), ("background", runningBg.DeepClone()), ("engine", "dotnet-mirror-v1"));
        if (w.Settings.Mirror.SkipSettlementDay)
        {
            var (isSettlement, source, finishTicks) = SettlementDay(initialEvidence);
            if (isSettlement) return SettlementDaySkippedResult(free, source, finishTicks);
        }
        if (Period(initialEvidence) == "closed")
            return DailyWorkflow.Skipped("outside_mirror_play_period");
        return await Run(w);
    }
    public static async Task<JsonObject> Run(DailyWorkflow w)
    {
        if (!w.Settings.Mirror.Enabled) return DailyWorkflow.Skipped("disabled");
        // Settle previously submitted batches before treating a closed season or settlement day as a skip.
        await Recover(w);
        var initialEvidence = await w.Evidence("mirror");
        int initial = I(Tickets(initialEvidence)["free"]);
        if (w.Settings.Mirror.SkipSettlementDay && !(BackgroundState(initialEvidence) is { } bg && B(bg["IsRunning"])))
        {
            var (isSettlement, source, finishTicks) = SettlementDay(initialEvidence);
            if (isSettlement)
            {
                var skipped = SettlementDaySkippedResult(initial, source, finishTicks);
                w.Save("mirror-latest.json", skipped);
                return skipped;
            }
        }
        try { return await RunAvailable(w); }
        catch (Exception e) when (e is PeriodClosed || e is DailyStepException step && step.DefinitelyNotDispatched && step.RejectionCode == "mirror_period_closed")
        {
            await Recover(w);
            await Rank(w);
            if (await w.Has(Boost)) await w.Step(Boost, back: true, absent: Boost);
            if (await w.Has(Auto)) await w.Step(Auto, back: true, absent: Auto);
            if (await w.Has("BattleUI_PVP")) {
                await w.Step("BattleUI_PVP", back: true);
                await DailyTravel.Ready(w, "GameFieldDefaultUI", absent: ["BattleUI_PVP"]);
            }
            var result = DailyWorkflow.Skipped("outside_mirror_play_period");
            int remaining = I(Tickets(await w.Evidence("mirror"))["free"]);
            result["remaining_free"] = remaining;
            result["free_spent"] = Math.Max(0, initial - remaining);
            if (initial > remaining) result["state"] = "partial";
            w.Save("mirror-latest.json", result);
            return result;
        }
    }
    private static async Task<JsonObject> RunAvailable(DailyWorkflow w)
    {
        if (!w.Settings.Mirror.Enabled)
            return DailyWorkflow.Skipped("disabled");
        bool useBackground = w.Settings.Mirror.BackgroundBattle;
        w.Driver.Diagnostics.Event("mirror_settings", O(("configured_multiplier", w.Settings.Mirror.Multiplier), ("background_battle", useBackground), ("account", w.Context["actor"]![3])));
        await Recover(w);
        var initialEvidence = await w.Evidence("mirror");
        if (BackgroundState(initialEvidence) is { } runningBg && B(runningBg["IsRunning"]))
        {
            var runningResult = O(("state", "completed"), ("mode", "background_already_running"), ("reason", "mirror_background_running"), ("rounds", new JsonArray()), ("free_spent", 0), ("remaining_free", I(Tickets(initialEvidence)["free"])), ("background", runningBg.DeepClone()), ("engine", "dotnet-mirror-v1"));
            w.Save("mirror-latest.json", runningResult);
            return runningResult;
        }
        var frame = await w.Observe();
        if (DailyNavigationDecision.Types(frame.Frame).Overlaps(["PVPAutoHistoryPopupUI", "BattleResultUI"]))
        {
            var settlementEvidence = await w.Evidence("mirror");
            Require(ConfirmedSettlement(w, settlementEvidence) || BackgroundResultReady(settlementEvidence), "Mirror result lacks a confirmed settlement");
            await Cleanup(w, false);
        }
        var rounds = new JsonArray();
        int initial = I(Tickets(await w.Evidence("mirror"))["free"]);
        if (useBackground)
        {
            if (initial == 0)
            {
                var emptyResult = O(("state", "completed"), ("mode", "background"), ("reason", "no_free_tickets"), ("rounds", rounds), ("free_spent", 0), ("remaining_free", 0), ("engine", "dotnet-mirror-v1"));
                w.Save("mirror-latest.json", emptyResult);
                return emptyResult;
            }
            w.WorkUnits("battle", 0, initial, "tickets");
            await Enter(w);
            var before = Tickets(await w.Evidence("mirror"));
            int cost = Allocation(w.Settings.Mirror.Multiplier, I(before["free"]));
            Debit(before, before, 0);
            if (cost > 0)
            {
                int repetitions = I(before["free"]) / cost;
                int total = checked(cost * repetitions);
                w.Driver.Diagnostics.Event("mirror_batch_plan", O(("configured_multiplier", w.Settings.Mirror.Multiplier), ("background", true), ("free", before["free"]), ("multiplier", cost), ("repetitions", repetitions)));
                JsonObject t;
                try
                {
                    await Prepare(w, cost, repetitions, allowPaid: false, bounded: false, background: true);
                    await RequireOpen(w);
                    t = await Target(w, Auto, field: "_currencyButtonOK");
                }
                catch (Exception ex) when (ex is not PeriodClosed && ex is not StageHostException { Kind: "stopped" } && ex is not OperationCanceledException)
                {
                    await LeaveUnusedLobby(w);
                    throw;
                }
                await w.Step(O(("ui", Auto), ("field", t["Field"]), ("target_id", t["Id"]), ("native", true), ("reason", "开启镜中后台战斗（使用已核对的免费次数）")));
                var started = await w.WaitEvidence(["mirror"], e =>
                {
                    var bg = BackgroundState(e);
                    bool launched = bg != null && (B(bg["IsRunning"]) || B(bg["HasUnconfirmedResult"]) || N(bg["CompletedBattleCount"]) > 0);
                    var types = DailyNavigationDecision.Types(e["Frame"]!.AsObject());
                    return launched && types.Contains("MenuUI") && !types.Contains("BattleUI_PVP");
                }, 35, "镜中后台战斗启动后未返回主菜单");
                int remaining = Math.Max(0, I(before["free"]) - total);
                rounds.Add(O(("cost", total), ("multiplier", cost), ("repetitions", repetitions), ("mode", "background"), ("remaining_free", remaining)));
                w.WorkUnits("verify", total, initial, "tickets");
                var bgResult = O(("state", "completed"), ("mode", "background"), ("reason", "mirror_background_started"), ("rounds", rounds), ("free_spent", total), ("remaining_free", remaining), ("background", BackgroundState(started)?.DeepClone()), ("engine", "dotnet-mirror-v1"));
                w.Save("mirror-latest.json", bgResult);
                return bgResult;
            }
            if (await w.Has("BattleUI_PVP"))
            {
                await w.Step("BattleUI_PVP", back: true, reason: "免费镜中次数已用完");
                await DailyTravel.Ready(w, "GameFieldDefaultUI", absent: ["BattleUI_PVP"]);
            }
            if (!await w.Has("MenuUI"))
            {
                await DailyTravel.Ready(w, "GameFieldDefaultUI", absent: ["BattleUI_PVP", "BattleResultUI"]);
                await w.Step("GameFieldDefaultUI", "_buttonMenu", expect: "MenuUI");
            }
            var zeroResult = O(("state", "completed"), ("mode", "background"), ("reason", "no_free_tickets"), ("rounds", rounds), ("free_spent", 0), ("remaining_free", 0), ("engine", "dotnet-mirror-v1"));
            w.Save("mirror-latest.json", zeroResult);
            return zeroResult;
        }
        int settledUses = 0;
        w.WorkUnits("battle", 0, initial, "tickets");
        // Reuse the transaction's existing observations, including each battle
        // inside a native batch. No extra polling and no change to settlement.
        using var progress = DailyWorkProgress.Observe(w.Business, (op, events, after) =>
        {
            if (S(op["role"]) != "mirror.end") return;
            int count = Math.Min(BatchCount(op), DailyWorkProgress.Responses(op, events, after, "mirror.end"));
            w.WorkUnits("battle", settledUses + count * I(op["scope"]!["multiplier"]), initial, "tickets");
        });
        if (initial > 0)
            await Enter(w);
        while (true)
        {
            var before = Tickets(await w.Evidence("mirror"));
            int cost = Allocation(w.Settings.Mirror.Multiplier, I(before["free"]));
            Debit(before, before, 0);
            if (cost == 0)
                break;
            int repetitions = I(before["free"]) / cost;
            int total = checked(cost * repetitions);
            w.Driver.Diagnostics.Event("mirror_batch_plan", O(("configured_multiplier", w.Settings.Mirror.Multiplier), ("background", false), ("free", before["free"]), ("multiplier", cost), ("repetitions", repetitions)));
            JsonObject t;
            try
            {
                await Prepare(w, cost, repetitions, allowPaid: false, bounded: false, background: false);
                await RequireOpen(w);
                t = await Target(w, Auto, field: "_currencyButtonOK");
            }
            catch (Exception ex) when (ex is not PeriodClosed && ex is not StageHostException { Kind: "stopped" } && ex is not OperationCanceledException)
            {
                await LeaveUnusedLobby(w);
                throw;
            }
            var op = await w.Transact("mirror.end", O(("multiplier", cost), ("repetitions", repetitions), ("free_only", true)), O(("ui", Auto), ("field", t["Field"]), ("target_id", t["Id"]), ("native", true), ("reason", "使用已核对的免费镜中次数")), BatchWait.IdleSeconds);
            var after = Tickets(await w.Evidence("mirror"));
            Debit(before, after, total);
            rounds.Add(O(("cost", total), ("multiplier", cost), ("repetitions", repetitions), ("remaining_free", after["free"]), ("receipt", op["id"])));
            settledUses += total;
            w.WorkUnits("verify", settledUses, initial, "tickets");
            Require(rounds.Count <= initial, "Mirror free budget unexpectedly increased");
            await Cleanup(w, N(after["free"]) > 0);
        }
        await Rank(w);
        if (await w.Has("BattleUI_PVP"))
        {
            await w.Step("BattleUI_PVP", back: true, reason: "免费镜中次数已用完");
            await DailyTravel.Ready(w, "GameFieldDefaultUI", absent: ["BattleUI_PVP"]);
        }
        if (!await w.Has("MenuUI"))
        {
            await DailyTravel.Ready(w, "GameFieldDefaultUI", absent: ["BattleUI_PVP", "BattleResultUI"]);
            await w.Step("GameFieldDefaultUI", "_buttonMenu", expect: "MenuUI");
        }
        var result = O(("state", "completed"), ("rounds", rounds), ("free_spent", Rows(rounds).Sum(r => N(r["cost"]))), ("remaining_free", 0), ("engine", "dotnet-mirror-v1"));
        w.Save("mirror-latest.json", result);
        return result;
    }
}
