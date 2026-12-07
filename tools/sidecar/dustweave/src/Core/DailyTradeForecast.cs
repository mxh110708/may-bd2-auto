using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

/// <summary>Shared 29-day supplies plus bounded end-stock value. Future actions are never executable orders.</summary>
internal sealed class DailyTradeForecast
{
    public long[] CarryKeys { get; }
    public int Start { get; }
    public int Count { get; }
    // A physical item has the same unit throughout the model: purchases,
    // recipes, sales and carried stock are all whole quantities. In particular,
    // future purchases must not remain fractional when a recipe is normalized
    // to its integer solution. Dated funding follows the same whole quantities.
    public int[] IntegralQuantities => Enumerable.Range(buyStart, endStockEnd-buyStart)
        .Concat(transition?.IntegralQuantities ?? []).ToArray();
    public double[] Cost { get; private set; } = [];
    private readonly JsonObject[] offers, recipes;
    private readonly JsonObject[][] shopsByOffer;
    private readonly Dictionary<long, JsonObject> items;
    private readonly long[] keys;
    private readonly JsonObject state;
    private readonly Dictionary<long, long> supply;
    private readonly int buyStart, cookStart, saleStart, tailStart, endStockEnd;
    private readonly (long Item, long Limit, double Value)[] tail;
    private readonly DailyTradeCashFlow.Receipt[] receipts;
    private readonly long minRecipeGain;
    public DailyTradeCashFlow? CashFlow { get; private set; }
    private readonly DailyTradeTransitionFunding? transition;

    public DailyTradeForecast(JsonObject catalog, JsonObject snapshot, int currentStart, IReadOnlyDictionary<long, long> available, Action? check = null,
        IReadOnlyDictionary<long,long>? futurePrices = null, int deferredColumns = 0, long minRecipeGain = 0)
    {
        state = snapshot; this.minRecipeGain = minRecipeGain; supply = DailyTradeDropForecast.Supply(catalog, snapshot);
        items = Rows(catalog["items"]).ToDictionary(i => N(i["id"]));
        var observedItems = items;
        if (futurePrices?.Count > 0)
        {
            items = items.ToDictionary(p => p.Key, p => p.Value.DeepClone().AsObject());
            foreach (var p in futurePrices) items[p.Key]["sale"] = p.Value;
        }
        keys = items.Keys.Order().ToArray();
        var visible = Rows(state["offers"]).Select(p => (N(p["shop"]), N(p["product"]))).ToHashSet();
        var visibleOffers = Rows(catalog["offers"]).Where(p => visible.Contains((N(p["shop"]), N(p["product"])))).ToArray();
        // Tomorrow's identical goods at the same price share a daily limit.
        // Today's executable orders still use the observed stock of each shop.
        shopsByOffer = visibleOffers.GroupBy(o => (N(o["item"]),Price(o))).Select(g => g.ToArray()).ToArray();
        offers = shopsByOffer.Select(group =>
        {
            var offer = group[0].DeepClone().AsObject();
            offer["limit"] = group.Sum(o => N(o["limit"]));
            return offer;
        }).ToArray();
        var unlocked = state["recipes"]!.AsArray().Select(N).ToHashSet();
        recipes = Rows(catalog["recipes"]).Where(r => unlocked.Contains(N(r["id"]))).ToArray();
        CarryKeys = recipes.SelectMany(r => r["materials"]!.AsObject().Select(p => long.Parse(p.Key))).Distinct().Order().ToArray();
        Start = currentStart + CarryKeys.Length + 1 + deferredColumns;
        buyStart = Start; cookStart = buyStart + offers.Length; saleStart = cookStart + recipes.Length;
        tailStart = saleStart + keys.Length;
        tail = EndStockValues(visibleOffers,check);
        Count = endStockEnd = tailStart + tail.Length;
        var today = DateOnly.ParseExact(S(state["game_date"]), "yyyy-MM-dd");
        int saleStartToday = currentStart - keys.Length;
        bool autoSell = state["processing_enabled"] == null || B(state["processing_enabled"]);
        var quoted = Rows(state["today_quotes"]).Where(q => N(q["rate"]) == 120)
            .ToDictionary(q => (N(q["item"]),N(q["shop"])), q => N(q["price"]));
        var sellable = available.Where(p => p.Value > 0).Select(p => p.Key)
            .Concat(Rows(state["offers"]).Where(o => N(o["remaining"]) > 0)
                .Join(visibleOffers, o => (N(o["shop"]),N(o["product"])), o => (N(o["shop"]),N(o["product"])), (_,o) => N(o["item"])))
            .Concat(recipes.Select(r => N(r["output"]))).ToHashSet();
        receipts = keys.Select((k,i) => new DailyTradeCashFlow.Receipt(saleStartToday+i,k,
                DateOnly.ParseExact(DailyTradeOptimizer.NextSale(S(state["game_date"]),I(items[k]["day"])),"yyyy-MM-dd").DayNumber-today.DayNumber,
                N(observedItems[k]["sale"])))
            .Where(r => autoSell && sellable.Contains(r.Item) && r.Price > 0 && r.SaleDay < DailyTradeCashFlow.Days &&
                (r.SaleDay != 0 || quoted.GetValueOrDefault((r.Item,N(items[r.Item]["shop"]))) == r.Price)).ToArray();
        if(futurePrices?.Count>0)
        {
            int sales=currentStart-keys.Length;
            int deferred=currentStart+CarryKeys.Length+1;
            var delayed=keys.Where(futurePrices.ContainsKey).ToArray();
            var transitionReceipts=new List<DailyTradeTransitionFunding.Receipt>();
            foreach(long k in keys.Where(k=>available.GetValueOrDefault(k)>0))
            {
                int day=DateOnly.ParseExact(DailyTradeOptimizer.NextSale(S(state["game_date"]),I(items[k]["day"])),"yyyy-MM-dd").DayNumber-today.DayNumber;
                bool confirmed=day!=0 || ((state["processing_enabled"]==null || B(state["processing_enabled"])) && Rows(state["today_quotes"]).Any(q=>N(q["item"])==k && N(q["shop"])==N(items[k]["shop"]) && N(q["rate"])==120 && N(q["price"])==N(observedItems[k]["sale"])));
                if(confirmed) transitionReceipts.Add(new(k,sales+System.Array.IndexOf(keys,k),day,N(observedItems[k]["sale"]),available[k]));
                if(futurePrices.TryGetValue(k,out long value))
                {
                    int release=DateOnly.ParseExact(DailyTradeOptimizer.NextSale(DailyTradePriceChange.EffectiveDate.ToString("yyyy-MM-dd"),I(items[k]["day"])),"yyyy-MM-dd").DayNumber-today.DayNumber;
                    transitionReceipts.Add(new(k,deferred+System.Array.IndexOf(delayed,k),release,value,available[k]));
                }
            }
            transition=new(Count,offers,transitionReceipts);Count=transition.Count;
        }
    }

    // A finite integer horizon calls an incomplete final batch "surplus" and
    // repeatedly spends it on lower-yield recipes. Value a bounded residue using
    // the dual prices of ONE joint recurring-supply LP, not per-recipe maxima.
    // Its fractions describe average long-run rates for valuation only; all
    // physical item quantities in the actual 29-day allocation remain integral.
    private (long Item, long Limit, double Value)[] EndStockValues(JsonObject[] offers, Action? check)
    {
        var daily = keys.ToDictionary(k => k, k => offers.Where(p => N(p["item"]) == k).Sum(p => (double)N(p["limit"])) + supply.GetValueOrDefault(k) / 29d);
        long threshold = Math.Max(1, minRecipeGain);
        var viable = recipes.Where(r => r["materials"]!.AsObject().All(p => daily[long.Parse(p.Key)] > 0)
            && DailyTradeOptimizer.ProcessingGain(r, items, N(state["potion_price"])) >= threshold).ToArray();
        var limits = CarryKeys.ToDictionary(k => k, k => viable.Select(r => N(r["materials"]?[k.ToString()]) - 1).DefaultIfEmpty(0).Max());
        if (!limits.Any(p => p.Value > 0)) return [];
        int cook = offers.Length, sell = cook + viable.Length, n = sell + keys.Length;
        var cost = new double[n]; var upper = Enumerable.Repeat(DailyLinearOptimizer.Infinity, n).ToArray();
        var balances = keys.ToDictionary(k => k, _ => new double[n]);
        for (int i = 0; i < offers.Length; i++)
        {
            var offer = offers[i]; balances[N(offer["item"])][i] = 1;
            upper[i] = N(offer["limit"]); cost[i] = Price(offer);
        }
        for (int i = 0; i < viable.Length; i++)
        {
            var recipe = viable[i]; int j = cook + i;
            foreach (var p in recipe["materials"]!.AsObject()) balances[long.Parse(p.Key)][j] -= N(p.Value);
            balances[N(recipe["output"])][j] += N(recipe["count"]);
            cost[j] = N(recipe["potions"]) * N(state["potion_price"]);
        }
        for (int i = 0; i < keys.Length; i++) { balances[keys[i]][sell + i] = -1; cost[sell + i] = -N(items[keys[i]]["sale"]); }
        var rhs = keys.Select(k => -supply.GetValueOrDefault(k) / 29d).ToArray();
        var solved = DailyLinearOptimizer.Solve(cost, upper, keys.Select(k => balances[k]).ToArray(), rhs, rhs, false, 2, check);
        if (solved?.Optimal != true) return [];
        return CarryKeys.Where(k => limits[k] > 0).Select(k => (Item: k, Limit: limits[k], Value: Math.Round(solved.RowDual[System.Array.IndexOf(keys, k)], 6)))
            .Where(p => double.IsFinite(p.Value) && p.Value > N(items[p.Item]["sale"]) + 1e-6).ToArray();
    }

    public void Add(double[] upper, double[] objective, List<double[]> rows, List<double> lower, List<double> caps,
        double[] currentCash, long budget, int carryStart)
    {
        int n = upper.Length;
        Cost = new double[n];
        var balances = keys.ToDictionary(k => k, _ => new double[n]);
        var funding = (double[])currentCash.Clone();
        for (int i = 0; i < CarryKeys.Length; i++) balances[CarryKeys[i]][carryStart + i] = 1;
        for (int i = 0; i < offers.Length; i++)
        {
            var p = offers[i]; int j = buyStart + i;
            balances[N(p["item"])][j] = 1;
            Cost[j] = funding[j] = Price(p);
            upper[j] = DailyTradeCashFlow.Days * N(p["limit"]);
        }
        for (int i = 0; i < recipes.Length; i++)
        {
            var r = recipes[i]; int j = cookStart + i;
            foreach (var p in r["materials"]!.AsObject()) balances[long.Parse(p.Key)][j] -= N(p.Value);
            balances[N(r["output"])][j] = N(r["count"]);
            Cost[j] = funding[j] = N(r["potions"]) * N(state["potion_price"]);
            // Opt-in extras are allocated only for today's actual leftovers.
            // Never reserve future supply/cash for zero or excluded processing margin.
            if(DailyTradeOptimizer.ProcessingGain(r,items,N(state["potion_price"]))<Math.Max(1,minRecipeGain))upper[j]=0;
        }
        for (int i = 0; i < keys.Length; i++)
        {
            balances[keys[i]][saleStart + i] = -1;
            Cost[saleStart + i] = -N(items[keys[i]]["sale"]);
        }
        for (int i = 0; i < tail.Length; i++)
        {
            var ending = tail[i]; int j = tailStart + i;
            balances[ending.Item][j] = -1; upper[j] = ending.Limit; Cost[j] = -ending.Value;
        }
        foreach (var pair in balances) { rows.Add(pair.Value); lower.Add(-supply.GetValueOrDefault(pair.Key)); caps.Add(-supply.GetValueOrDefault(pair.Key)); }
        if (transition != null)
            transition.Add(upper,rows,lower,caps,currentCash,funding,budget,buyStart,Price);
        else
        {
            var orders = offers.Select((o,i) => new DailyTradeCashFlow.Offer(buyStart+i,N(o["limit"]),Price(o))).ToArray();
            CashFlow = new(receipts,orders,currentCash,funding,budget);
        }
        for (int j = Start; j < Count; j++) objective[j] = Cost[j];
    }

    // A feasible, no-purchase incumbent prevents a solver timeout from erasing
    // already owned saleable stock. Expected drops remain forecast-only.
    public void Seed(double[] x)
    {
        for (int i = 0; i < keys.Length; i++) x[saleStart + i] = supply.GetValueOrDefault(keys[i]);
    }

    public void Reconcile(double[] x) => transition?.Reconcile(x);

    private long Price(JsonObject offer) => N(offer["base_price"]) * (B(state["can_bargain"]) || B(state["bargain_active"]) ? 40 : 100) / 100;

    // Equal-price future purchases/resales must not consume the spare funding
    // available to actual orders. Purchases needed for recipes remain intact.
    public void RemoveBreakEvenResales(double[] x)
    {
        for (int i = 0; i < offers.Length; i++)
        {
            long k = N(offers[i]["item"]);
            if (Price(offers[i]) != N(items[k]["sale"])) continue;
            int sale = saleStart + System.Array.IndexOf(keys, k);
            double q = Math.Min(x[buyStart + i], x[sale]);
            x[buyStart + i] -= q;
            x[sale] -= q;
        }
    }

    // Move any current stock assigned only to future raw resale back to this round.
    // Both resource balances and joint profit stay exactly unchanged.
    public void ReleaseFutureResales(double[] x, int carryStart, int currentSaleStart)
    {
        for (int i = 0; i < CarryKeys.Length; i++)
        {
            int k = System.Array.IndexOf(keys, CarryKeys[i]);
            long q = checked((long)Math.Min(x[carryStart + i], x[saleStart + k]));
            x[carryStart + i] -= q;
            x[saleStart + k] -= q;
            x[currentSaleStart + k] += q;
        }
    }
    private IEnumerable<JsonObject> ShopOrders(double[] x)
    {
        for (int i=0; i<offers.Length; i++)
        {
            long total=(long)x[buyStart+i], daily=N(offers[i]["limit"]);
            long fullDays=total/daily, partial=total%daily;
            foreach (var shop in shopsByOffer[i])
            {
                long limit=N(shop["limit"]), extra=Math.Min(partial,limit);
                partial-=extra;
                long quantity=fullDays*limit+extra;
                if (quantity>0) yield return O(("shop",shop["shop"]),("product",shop["product"]),("item",shop["item"]),
                    ("count",(double)quantity),("price",Price(shop)));
            }
        }
    }
    public JsonObject Report(double[] x) => O(("days", DailyTradeCashFlow.Days), ("executable", false), ("drop_supply", supply),
        ("purchases", Array(ShopOrders(x))),
        ("sales", Array(keys.Select((k,i)=>O(("item",k),("count",x[saleStart+i]),("price",items[k]["sale"]))).Where(r=>r["count"]!.GetValue<double>()>0))),
        ("transition_funding",transition?.Report(x)),
        ("net_value", -Cost.Select((v, j) => v * x[j]).Sum()),
        ("terminal_method", "bounded_batch_residue_joint_supply_duals"),
        ("terminal_option_value", tail.Select((p, i) => x[tailStart + i] * (p.Value - N(items[p.Item]["sale"]))).Sum()),
        ("terminal_stock", Array(tail.Select((p, i) => O(("item", p.Item), ("count", x[tailStart + i]), ("limit", p.Limit), ("unit_value", p.Value), ("raw_sale_price", items[p.Item]["sale"]))).Where(r => r["count"]!.GetValue<double>() > 1e-8))),
        ("purchase_cost", offers.Select((_, i) => (long)Cost[buyStart + i] * x[buyStart + i]).Sum()),
        ("potion_cost", recipes.Select((_, i) => (long)Cost[cookStart + i] * x[cookStart + i]).Sum()),
        ("cash_flow", CashFlow?.Report(x)),
        ("cooking", Array(recipes.Select((r, i) => O(("recipe", r["id"]), ("count", x[cookStart + i]))).Where(r => r["count"]!.GetValue<double>() > 1e-8))));
}
