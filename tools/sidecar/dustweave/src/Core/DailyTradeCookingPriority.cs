using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

public sealed partial class DailyTradeExecution
{
    private async Task<JsonObject> RunCookingPriority()
    {
        string account = S(w.Context["actor"]![3]);
        Require(DailyProfiles.ValidKey(account), "Invalid trade account");
        string path = Path.Combine(w.Root, "trade", "executions", account, "manual", "execution.json");
        var settings = DailyTradePlan.ReadSettings(w.Root, account);
        var saved = DailyJson.TryRead<JsonObject>(path);
        var ledger = Rows(saved?["ledger"] ?? new JsonArray());
        var known = ledger.Select(o => S(o["id"])).ToHashSet();
        var unsettled = ledger.Where(DailyManagedBusiness.Pending).Select(o => S(o["id"])).ToHashSet();
        // Route on small journal headers. Do not load every historic inventory,
        // especially unrelated walking/collection captures, to start shopping.
        var records = w.Business.MatchingRecords(w.Context, o => B(o["trade"]) && N(o["cycle"]) == N(w.Context["cycle"]) &&
            (!known.Contains(S(o["id"])) || unsettled.Contains(S(o["id"])))).ToArray();
        var journal = new DailyCookingPriorityJournal(w.Context, saved, records);
        var job = journal.Job;
        job["started_at"] ??= w.Driver.UtcTicks;
        job.Remove("ledger_first_cycle");
        void Save(string? phase = null) { if (phase != null) job["phase"] = phase; job["spent"] = journal.Spent; job["held"] = journal.Held; journal.Snapshot(); DailyJson.Write(path, job); }
        void Record(JsonObject op) { journal.Record(op); Save(); }
        Save("audit");
        using var closeSession = w.Driver.OwnTradeClose(job);
        await SettleForReplan();
        await OpenShop();
        var evidence = await Evidence();
        if (records.Any(o => S(o["scope"]?["manual_policy"]) == TradePreferences.CookingPriorityMode && DailyManagedBusiness.Pending(o)))
        {
            // Wait for a stable, input-ready native page before adopting stock.
            // Busy cooking and purchase popups were settled above, not interrupted.
            await PurchasePageReady(); await w.Delay(500);
            var second = await Evidence(); DailyTradeClose.SameResources(evidence, second); evidence = second;
        }
        // Recover exact settled receipts first. A restart does not grant another
        // purchase budget. Unknown trades still replan from the actual inventory.
        foreach (var op in records.Where(o => S(o["scope"]?["manual_policy"]) == TradePreferences.CookingPriorityMode && DailyManagedBusiness.Pending(o)))
        {
            try
            {
                var proof = DailyTradeProof.Verify(op, w.Business.Events(op), evidence);
                op["state"] = "completed"; op["proof"] = proof; op["after"] = evidence.DeepClone();
                w.Business.Save(op); journal.Record(op);
            }
            catch (Exception error) when (error is InvalidDataException or InvalidOperationException or System.Text.Json.JsonException)
            {
                if (JsonNode.DeepEquals(op["cycle"], w.Context["cycle"]) && DailyCookingPriorityJournal.ObserveSettlement(op, evidence) is { } settlement)
                {
                    op["priority_settlement"] = settlement; op["state"] = "superseded";
                    w.Business.Save(op); journal.Record(op);
                }
            }
        }
        Save();
        async Task<JsonObject> ShopEvidence()
        {
            w.Check();
            var current = await Evidence();
            _ = DailyTradeResume.Wallet(current);
            _ = DailyCookingProcurement.Offers(catalog, State(current, "trade.native", "$self"));
            return current;
        }
        async Task<bool> Supply(long required, bool allowed)
        {
            while (true)
            {
                var e = await ShopEvidence(); var wallet = DailyTradeResume.Wallet(e);
                long missing = Math.Max(0, checked(required + w.Settings.General.TalentPotionReserve) - N(wallet["potions"]));
                if (missing == 0) return true;
                if (!allowed) return false;
                JsonObject quote;
                try { quote = DailyTalentPotions.Offer(State(e, "trade.native", "$self"), w.Settings.General); }
                catch (DailyPotionSupplyException) { return false; }
                if (checked(missing * N(quote["Price"])) > DailyCookingProcurement.Budget(wallet, settings, journal.Spent)) return false;
                long count = Math.Min(missing, N(quote["Remaining"]));
                if (count <= 0) return false;
                Save("purchase");
                Record(await Buy([O(("kind", "potion"), ("shop", quote["Shop"]), ("product", quote["Product"]), ("count", count), ("price", quote["Price"]))], false, journal.Scope("potions")));
            }
        }
        async Task<bool> BargainIfPossible()
        {
            var e = await ShopEvidence();
            if (B(R(e, "trade.bargain", "$self"))) return true;
            if (!await Supply(10, w.Settings.General.RefillTalentPotions)) return false;
            Save("purchase");
            Record(await Bargain(journal.Scope("bargain")));
            await w.WaitEvidence(["trade"], x => B(R(x, "trade.bargain", "$self")) && B(State(x, "trade.native", "$self")["BargainActive"]), 12, "等待砍价后的商店报价");
            return true;
        }
        async Task CloseCurrent()
        {
            Save("audit");
            await Close();
        }
        foreach (long id in w.Settings.Trade.CookingRecipes)
        {
            var progress = journal.Recipe(id);
            if (B(progress["done"])) continue;
            if (progress["target"] != null && journal.Made(id) >= N(progress["target"]))
            { progress["done"] = true; progress["made"] = journal.Made(id); Save(); continue; }
            await OpenShop();
            evidence = await ShopEvidence();
            // Only bargain when this recipe could need purchased ingredients.
            // Potion-only cooking does not spend another ten pills on bargaining.
            var initial = DailyCookingProcurement.Recipe(catalog, id, DailyTradeResume.Wallet(evidence), State(evidence, "trade.native", "$self"), settings,
                journal.Spent, w.Settings.General.TalentPotionReserve, w.Settings.Trade.RefillCookingPotions, DailyCustomCooking.Available(catalog, evidence),
                allowFullPricePotions: w.Settings.General.AllowFullPricePotions);
            bool purchasable = DailyCustomCooking.Recipes(catalog).SingleOrDefault(r => N(r["id"]) == id)?["materials"] is JsonObject materials &&
                DailyCookingProcurement.Offers(catalog, State(evidence, "trade.native", "$self")).Any(o => materials.ContainsKey(S(o["item"])));
            bool canBuyDiscounted = B(R(evidence, "trade.bargain", "$self"));
            if (DailyCustomCooking.Available(catalog, evidence).Contains(id) &&
                (Rows(initial["purchases"]).Length > 0 || N(initial["count"]) == 0 && purchasable)) canBuyDiscounted = await BargainIfPossible();
            while (true)
            {
                evidence = await ShopEvidence();
                long made = journal.Made(id), remaining = progress["target"] == null ? int.MaxValue : Math.Max(0, N(progress["target"]) - made);
                if (remaining == 0) break;
                var plan = DailyCookingProcurement.Recipe(catalog, id, DailyTradeResume.Wallet(evidence), State(evidence, "trade.native", "$self"), settings,
                    journal.Spent, w.Settings.General.TalentPotionReserve, w.Settings.Trade.RefillCookingPotions, DailyCustomCooking.Available(catalog, evidence), remaining,
                    w.Settings.General.AllowFullPricePotions);
                progress["last_plan"] = plan.DeepClone();
                if (N(plan["count"]) == 0) { progress["reason"] = Copy(plan["reason"]); break; }
                progress["target"] ??= checked(made + N(plan["count"])); Save();
                if (N(plan["potion_buy"]) > 0)
                {
                    if (!await Supply(N(plan["potions"]), w.Settings.Trade.RefillCookingPotions)) { progress["reason"] = "potions_unavailable"; break; }
                    continue;
                }
                var purchase = Rows(plan["purchases"]).FirstOrDefault();
                if (purchase != null)
                {
                    if (!canBuyDiscounted)
                    {
                        canBuyDiscounted = await BargainIfPossible();
                        if (!canBuyDiscounted) { progress["reason"] = "potions_unavailable"; break; }
                        continue;
                    }
                    Save("purchase"); Record(await Buy([purchase], false, journal.Scope("recipe-buy", id)));
                    continue;
                }
                await CloseCurrent();
                Save("cooking");
                await w.Step("GameFieldDefaultUI", operation: "trade_menu", value: 7, expect: "QuickMenuUI");
                await Talent(7); await Surface("CookingSelectUI");
                var op = await Cook(plan, journal.Scope("recipe-cook", id), skipUnavailable: true);
                if (S(op["state"]) == "skipped") { progress["reason"] = "unavailable_recipe"; await CloseCurrent(); break; }
                Record(op); await CloseCurrent();
                if (journal.Made(id) >= N(progress["target"])) break;
                // A native batch cap may split a recipe. Fresh stock supplies the
                // remainder; only a completed receipt advances the made count.
                await OpenShop();
            }
            progress["done"] = true; progress["made"] = journal.Made(id); Save();
        }
        await OpenShop();
        // Remaining money buys only profitable raw ingredients, never additional
        // recipe inputs. Do not feed resale inventory back into today's cooking.
        if (DailyCookingProcurement.Budget(DailyTradeResume.Wallet(await ShopEvidence()), settings, journal.Spent) > 0 && await BargainIfPossible())
        {
            while (true)
            {
                evidence = await ShopEvidence();
                var row = DailyCookingProcurement.Resales(catalog, DailyTradeResume.Wallet(evidence), State(evidence, "trade.native", "$self"), settings, journal.Spent).FirstOrDefault();
                if (row == null) break;
                Save("purchase"); Record(await Buy([row], false, journal.Scope("resale-buy")));
            }
        }
        Save("sale");
        if (S(R(await Evidence(), "trade.shop_ui", ShopMode)) != "Sell") await w.Step("ShopUI", "_sellButton.root");
        var sales = new JsonArray();
        while (true)
        {
            evidence = await ShopEvidence(); var wallet = DailyTradeResume.Wallet(evidence);
            var row = DailyCustomSales.AllFoodAtHighPrice(catalog, wallet, State(evidence, "trade.native", "$self"), settings).FirstOrDefault();
            if (row == null) break;
            Record(await Sell(row, journal.Scope("priority-sale"))); sales.Add(row);
        }
        await CloseCurrent();
        // Quotes belong to the open ShopUI. Closing it intentionally removes
        // trade.native; the final balance audit only needs account inventory.
        var finalWallet = DailyTradeResume.Wallet(await w.Evidence("trade.currency", "trade.inventory", "trade.storage"));
        var cooked = Array(w.Settings.Trade.CookingRecipes.Select(id => journal.Recipe(id)));
        var remainingFood = Array(DailyCustomSales.Choices(catalog, "zh-CN").Where(c => N(finalWallet["items"]?[c.Id.ToString()]) > 0)
            .Select(c => O(("item", c.Id), ("count", finalWallet["items"]![c.Id.ToString()]))));
        job["state"] = journal.Held > 0 ? "interrupted" : "completed"; Save();
        return O(("state", journal.Held > 0 ? "partial" : "completed"), ("reason", journal.Held > 0 ? "tradepriority.held" : "tradepriority.completed"),
            ("gold_spent", journal.Spent - journal.Held), ("budget_held", journal.Held),
            ("remaining_budget", DailyCookingProcurement.Budget(finalWallet, settings, journal.Spent)),
            ("cooking", cooked), ("sales", sales), ("remaining_food_stock", remainingFood), ("engine", "dotnet-trade-cooking-priority-v1"));
    }
}
