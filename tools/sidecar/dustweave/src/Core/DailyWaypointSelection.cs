using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

public sealed partial class DailyFieldRoute
{
    private sealed class WaypointPreparationPending(string reason) : Exception(reason);

    // WayPointUI.OnClickUI invokes UIBase's click cooldown before changing the
    // displayed map. FixedUpdate restores that flag later; map-id advancement
    // alone is therefore not a usable input acknowledgement. Refresh the page,
    // native icon binding and pointer together, without changing game flags.
    internal async Task<JsonObject> WaitWaypointSelection(long? map = null, long? waypoint = null)
    {
        using var window = DailyObservationWindow.Begin(8, () => W.Time);
        string last = "", reason = "page_missing";
        JsonObject detail = new();
        while (true)
        {
            JsonObject e;
            try { e = await W.Evidence("mainline"); }
            catch (StageHostException error) when (error.ObservationTimedOut)
            {
                detail["reason"] = reason; detail["observation_timeout"] = true;
                W.Driver.Diagnostics.Event("waypoint_selection_timeout", detail);
                throw new WaypointPreparationPending(reason);
            }
            var frame = e["Frame"]!.AsObject();
            var surfaces = DailyNavigationDecision.Rows(frame).Where(r => S(r["Type"]) == "WayPointUI").ToArray();
            var pages = FieldRows(e, "waypoint_ui");
            var blockers = DailyNavigationDecision.Blockers(frame, "WayPointUI", DailyNavigationPolicy.Load());
            reason = surfaces.Length == 0 ? "page_missing" : surfaces.Length != 1 ? "page_ambiguous"
                : !DailyNavigationDecision.ReadyInput(surfaces[0], false) ? "input_not_ready"
                : blockers.Length > 0 ? "page_blocked" : pages.Length != 1 ? "page_data_missing" : "";
            long current = pages.Length == 1 ? N(pages[0]["_fieldMiniMap.CurrentMap"]?["id"]) : 0;
            detail = O(("destination", map), ("current", current), ("surfaces", surfaces.Length),
                ("input_state", surfaces.FirstOrDefault()?["InputState"]), ("blockers", blockers));
            if (reason.Length == 0 && current <= 0) reason = "map_data_missing";
            if (reason.Length == 0 && map.HasValue && current != map) reason = "selected_map_changed";
            if (reason.Length == 0 && !map.HasValue) return e;
            if (reason.Length == 0)
            {
                var icons = FieldRows(e, "waypoint_icon");
                var matching = icons.Where(r => !waypoint.HasValue || N(r["ὦὠὣὧὥὯὤὮὧὫὬ"]) == waypoint).ToArray();
                var eligible = matching.Where(r => B(r["_objWayPointClickable.activeSelf"]) && B(r["_objWayPointEnable.activeSelf"]))
                    .OrderBy(r => N(r["ὦὠὣὧὥὯὤὮὧὫὬ"])).ToArray();
                bool noActivated = pages[0]["_textNoElseActivated.gameObject.activeSelf"] is JsonValue none
                    && none.TryGetValue<bool>(out bool inactive) && inactive;
                detail["icons"] = icons.Length; detail["eligible"] = eligible.Length; detail["no_activated"] = noActivated;
                // Explicit native disabled flags or the game's own "no activated
                // waypoint" banner prove an unavailable destination. An absent
                // icon projection without that banner only means observe again.
                if (eligible.Length == 0 && (noActivated && icons.Length == 0
                    || matching.Length > 0 && matching.All(r =>
                        r["_objWayPointClickable.activeSelf"] is JsonValue click && click.TryGetValue<bool>(out _)
                        && r["_objWayPointEnable.activeSelf"] is JsonValue enabled && enabled.TryGetValue<bool>(out _))))
                    throw new DailyTravelBlocked("No unlocked waypoint on selected map") { UnavailableWaypoint = map };
                if (eligible.Length == 0) reason = "icon_missing";
                else
                {
                    long id = N(eligible[0]["gameObject.GetInstanceID()"]);
                    var targets = Rows(surfaces[0]["Targets"]).Where(t => N(t["Id"]) == id && B(t["Enabled"])).ToArray();
                    detail["icon_id"] = id; detail["targets"] = targets.Length;
                    if (id != 0 && targets.Length == 1)
                    {
                        W.Driver.Diagnostics.Event("waypoint_selection_ready", detail);
                        return targets[0];
                    }
                    reason = targets.Length > 1 ? "target_ambiguous" : "target_missing";
                }
            }
            detail["reason"] = reason;
            if (reason != last) { W.Driver.Diagnostics.Event("waypoint_selection_wait", detail); last = reason; }
            if (window.Remaining <= 0)
            {
                W.Driver.Diagnostics.Event("waypoint_selection_timeout", detail);
                throw new WaypointPreparationPending(reason);
            }
            await W.Delay(150);
        }
    }
}
