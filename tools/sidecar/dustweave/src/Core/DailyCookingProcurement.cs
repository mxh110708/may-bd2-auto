using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

/// <summary>Whole-batch recipe procurement using native unit prices and one spendable wallet.</summary>
public static class DailyCookingProcurement
{
    public static long Budget(JsonObject wallet, JsonObject settings, long spent)
    {
        Require(spent >= 0, "tradepriority.invalid_budget");
        long remaining = Math.Max(0, N(wallet["gold"]) - N(settings["reserve_gold"]));
        return settings["max_spend"] == null ? remaining : Math.Min(remaining, Math.Max(0, N(settings["max_spend"]) - spent));
    }
    public static JsonObject[] Offers(JsonObject catalog, JsonObject native)
    {
        var shops = (native["AvailableShops"] as JsonArray ?? throw new InvalidDataException("tradepriority.quote_missing")).Select(N).ToHashSet();
        var known = Rows(catalog["offers"]).ToDictionary(r => (N(r["shop"]), N(r["product"])));
        var result = new List<JsonObject>();
        foreach (var offer in Rows(native["Offers"]))
        {
            var key = (N(offer["Shop"]), N(offer["Product"]));
            if (!shops.Contains(key.Item1) || !known.TryGetValue(key, out var product)) continue;
            Require(N(offer["Item"]) == N(product["item"]) && N(offer["Type"]) == 5 && N(offer["PriceType"]) == 4
                && N(offer["Price"]) > 0 && N(offer["Remaining"]) >= 0 && N(offer["NoBargain"]) == 0 && !B(offer["Unlimited"]), "tradepriority.quote_changed");
            if (N(offer["Remaining"]) == 0) continue;
            result.Add(O(("shop", key.Item1), ("product", key.Item2), ("item", offer["Item"]), ("kind", "food"), ("price", offer["Price"]), ("count", offer["Remaining"])));
        }
        Require(result.Select(r => (N(r["shop"]), N(r["product"]))).Distinct().Count() == result.Count, "tradepriority.quote_changed");
        return result.OrderBy(r => N(r["price"])).ThenBy(r => N(r["shop"])).ThenBy(r => N(r["product"])).ToArray();
    }
    private static Dictionary<long, long> Protected(JsonObject wallet, JsonObject settings)
    {
        var result = Rows(wallet["protected"] is JsonObject protectedRows ? Array(protectedRows.Select(k => k.Value!)) : new JsonArray())
            .GroupBy(p => N(p["id"])).ToDictionary(g => g.Key, g => g.Sum(p => N(p["count"])));
        foreach (var p in settings["reserve_items"] as JsonObject ?? new())
        { long id = long.Parse(p.Key); result[id] = Math.Max(result.GetValueOrDefault(id), N(p.Value)); }
        return result;
    }
    public static JsonObject Recipe(JsonObject catalog, long id, JsonObject wallet, JsonObject native, JsonObject settings,
        long spent, long potionReserve, bool refill, IEnumerable<long> available, long maxBatches = int.MaxValue, bool allowFullPricePotions = false)
    {
        JsonObject Empty(string reason) => O(("recipe", id), ("count", 0), ("reason", reason), ("purchases", new JsonArray()), ("cost", 0), ("potion_buy", 0));
        var recipe = DailyCustomCooking.Recipes(catalog).SingleOrDefault(r => N(r["id"]) == id);
        if (recipe == null || !available.Contains(id)) return Empty("unavailable_recipe");
        var materials = recipe["materials"]!.AsObject(); long output = N(recipe["output"]), multiplier = N(recipe["count"]), potionCost = N(recipe["potions"]);
        Require(materials.Count > 0 && materials.All(p => N(p.Value) > 0 && long.Parse(p.Key) != output) && multiplier > 0 && potionCost >= 0 && potionReserve >= 0, "tradepriority.invalid_recipe");
        var definitions = DailyCustomCooking.Items(catalog).ToDictionary(r => N(r["id"]));
        Require(definitions.ContainsKey(output) && materials.All(p => definitions.ContainsKey(long.Parse(p.Key))), "tradepriority.invalid_recipe");
        var storage = new DailyTradeStorage(wallet["storage"] as JsonObject ?? throw new InvalidDataException("tradepriority.inventory_missing"));
        var offers = Offers(catalog, native); var held = Protected(wallet, settings);
        long Stock(long item) => Math.Max(0, N(wallet["items"]?[item.ToString()]) - held.GetValueOrDefault(item));
        long budget = Budget(wallet, settings, spent), potionPrice = 0, potionLimit = 0;
        if (refill)
        {
            try
            {
                var p = DailyTalentPotions.Offer(native, allowFullPricePotions); potionPrice = N(p["Price"]);
                potionLimit = B(p["Unlimited"]) ? Math.Max(0, int.MaxValue - N(wallet["potions"])) : N(p["Remaining"]);
            }
            catch (DailyPotionSupplyException) { } // Existing spendable potions remain usable.
        }
        long upper = Math.Min(Math.Clamp(maxBatches, 0, int.MaxValue), materials.Min(p => checked(Stock(long.Parse(p.Key))
            + offers.Where(o => N(o["item"]) == long.Parse(p.Key)).Sum(o => N(o["count"]))) / N(p.Value)));
        upper = Math.Min(upper, storage.Additional(output, N(definitions[output]["stack"])) / multiplier);
        if (potionCost > 0) upper = Math.Min(upper, Math.Max(0, checked(N(wallet["potions"]) + potionLimit) - potionReserve) / potionCost);
        JsonObject? Basket(long count)
        {
            long cost = 0, slots = 0; var buys = new JsonArray(); var consumption = new JsonObject();
            foreach (var part in materials)
            {
                long item = long.Parse(part.Key), required = checked(count * N(part.Value)), missing = Math.Max(0, required - Stock(item));
                consumption[part.Key] = required;
                slots = checked(slots + storage.NewSlots(item, N(definitions[item]["stack"]), missing));
                foreach (var offer in offers.Where(o => N(o["item"]) == item))
                {
                    long take = Math.Min(missing, N(offer["count"])); if (take == 0) continue;
                    cost = checked(cost + take * N(offer["price"])); if (cost > budget) return null;
                    var buy = offer.DeepClone().AsObject(); buy["count"] = take; buys.Add(buy); missing -= take;
                }
                if (missing > 0) return null;
            }
            long potions = checked(count * potionCost), missingPotions = count == 0 ? 0 : Math.Max(0, checked(potions + potionReserve) - N(wallet["potions"]));
            if (missingPotions > potionLimit || missingPotions > 0 && potionPrice == 0) return null;
            cost = checked(cost + missingPotions * potionPrice);
            // Match the native cooking preflight: do not assume consumed input
            // stacks free slots before the output has actually been accepted.
            slots = checked(slots + storage.NewSlots(output, N(definitions[output]["stack"]), checked(count * multiplier)));
            if (cost > budget || slots > storage.Free) return null;
            return O(("recipe", id), ("item", output), ("count", count), ("output_count", checked(count * multiplier)),
                ("materials", consumption), ("potions", potions), ("potion_buy", missingPotions), ("potion_price", potionPrice),
                ("cost", cost), ("purchases", buys), ("reason", count > 0 ? "planned" : "insufficient_resources"));
        }
        long low = 0, high = upper;
        while (low < high) { long middle = low + (high - low + 1) / 2; if (Basket(middle) != null) low = middle; else high = middle - 1; }
        return low > 0 ? Basket(low)! : Empty("insufficient_resources");
    }
    public static JsonObject[] Resales(JsonObject catalog, JsonObject wallet, JsonObject native, JsonObject settings, long spent)
    {
        long budget = Budget(wallet, settings, spent);
        var storage = new DailyTradeStorage(wallet["storage"] as JsonObject ?? throw new InvalidDataException("tradepriority.inventory_missing"));
        var shops = native["AvailableShops"]!.AsArray().Select(N).ToHashSet();
        var items = Rows(catalog["items"]).Where(i => shops.Contains(N(i["shop"]))).ToDictionary(i => N(i["id"]));
        var working = new Dictionary<long, long>(); long slots = storage.Free; var result = new List<JsonObject>();
        var offers = Offers(catalog, native).Where(o => items.ContainsKey(N(o["item"]))
            && (N(items[N(o["item"])]["sale"]) > N(o["price"]) || B(settings["include_break_even_resales"]) && N(items[N(o["item"])]["sale"]) == N(o["price"])));
        foreach (var offer in offers.OrderByDescending(o => (decimal)(N(items[N(o["item"])]["sale"]) - N(o["price"])) / N(o["price"]))
            .ThenByDescending(o => N(items[N(o["item"])]["sale"]) - N(o["price"])).ThenBy(o => N(o["shop"])).ThenBy(o => N(o["product"])))
        {
            long item = N(offer["item"]), size = N(items[item]["stack"]), prior = working.GetValueOrDefault(item);
            long room = checked(Math.Max(0, storage.Headroom(item, size) - prior) + slots * size);
            // Any new partially filled stack from an earlier offer is shared.
            if (prior > storage.Headroom(item, size)) room = checked(slots * size + (size - (prior - storage.Headroom(item, size)) % size) % size);
            long take = Math.Min(N(offer["count"]), Math.Min(budget / N(offer["price"]), room));
            if (take <= 0) continue;
            long added = storage.NewSlots(item, size, checked(prior + take)) - storage.NewSlots(item, size, prior);
            Require(added <= slots, "tradepriority.inventory_missing"); slots -= added; working[item] = checked(prior + take);
            var row = offer.DeepClone().AsObject(); row["count"] = take; row["sale_price"] = Copy(items[item]["sale"]);
            budget -= checked(take * N(row["price"])); result.Add(row);
        }
        return result.ToArray();
    }
}
