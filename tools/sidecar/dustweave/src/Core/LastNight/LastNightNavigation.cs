using System.Text.Json.Nodes;

namespace Dustweave.LastNight;

/// <summary>Use the shared observed-button route before capture or save. This
/// route opens no battles and performs no Last Night configuration writes.</summary>
public static class LastNightNavigation
{
    // Returning to MenuUI does not load the Book cartridge database. Use the
    // existing non-battle cartridge shortcut and wait for its actual arrival;
    // do not open the lobby, whose first-use reader can save a default deck.
    public static async Task<string> PrepareAsync(DailyWorkflow workflow, CancellationToken token)
    {
        Task<string> Surface() => PrepareAsync(workflow.Navigation, workflow.Context,
            workflow.Observe, workflow.Relay, token);
        await Surface().ConfigureAwait(false);
        if (!await DailyTravel.Reuse(workflow, packId: 3005,
            surfaces: ["MenuUI", "GameFieldDefaultUI", "TotalWarUI"]).ConfigureAwait(false))
        {
            await workflow.Home("weekly_book").ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
            string? departingScene = DailyTravel.DepartingScene((await workflow.Observe().ConfigureAwait(false)).Frame);
            await workflow.Step("MenuUI", operation: "weekly_book_open").ConfigureAwait(false);
            await DailyTravel.Reuse(workflow, packId: 3005,
                surfaces: ["GameFieldDefaultUI", "TotalWarUI"], waitForTarget: true, departingScene: departingScene).ConfigureAwait(false);
        }
        token.ThrowIfCancellationRequested();
        return await Surface().ConfigureAwait(false);
    }

    public static async Task<string> PrepareAsync(DailyStageNavigation navigation, JsonObject context,
        Func<Task<DailyStageFrame>> read, Func<string,string?,JsonObject?,Task<JsonObject>> relay,
        CancellationToken token)
    {
        var policy=DailyNavigationPolicy.Load();
        async Task<JsonObject> Observe()
        {
            token.ThrowIfCancellationRequested();
            var observed=await read().ConfigureAwait(false);
            if(!JsonNode.DeepEquals(context,observed.Context))throw new IOException("lastnight.account_changed");
            return observed.Frame;
        }
        string? Surface(JsonObject frame)
        {
            var types=DailyNavigationDecision.Types(frame);
            if(types.Any(t=>t.StartsWith("BattleUI",StringComparison.Ordinal))||
                types.Overlaps(["BattleResultUI","InventoryBattleUI","InventoryBattleResultUI"]))
                throw new IOException("lastnight.battle_active");
            if(DailyHomeDecision.Transitioning(frame))return null;
            var mode=DailyNavigationDecision.Rows(frame).Where(r=>DailyNavigationDecision.Text(r,"Type")=="TotalWarUI").ToArray();
            if(mode.Length==1&&DailyNavigationDecision.ReadyInput(mode[0],false)&&
                DailyNavigationDecision.Blockers(frame,"TotalWarUI",policy).Length==0)return "TotalWarUI";
            // A menu left visible behind another ordinary page is not the
            // current input owner. Reuse the same foreground-page decision as
            // the actual route instead of dispatching through that page.
            return DailyHomeDecision.Inspect(frame,policy).Kind=="ready"?"MenuUI":null;
        }
        if(Surface(await Observe().ConfigureAwait(false)) is string ready)return ready;
        var result=await navigation.RecoverAsync("weekly_book",context,"lastnight.capture",relay).ConfigureAwait(false);
        token.ThrowIfCancellationRequested();
        if(!DailyData.B(result["safe"]))
            throw new IOException(DailyData.S(result["reason"])=="active_or_unsettled_battle"?"lastnight.battle_active":"lastnight.open_lobby",
                new IOException(DailyData.S(result["reason"])));
        return Surface(await Observe().ConfigureAwait(false))??throw new IOException("lastnight.open_lobby");
    }
}
