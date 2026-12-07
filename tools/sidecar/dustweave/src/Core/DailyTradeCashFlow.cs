using System.Diagnostics;
using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

/// <summary>Finance future purchases from goods allocated to sale by this round.
/// Before a receipt, only purchases that cannot fit in the remaining shop days are mandatory.
/// Buying each offer as late as possible attains all these minima simultaneously.</summary>
internal sealed class DailyTradeCashFlow
{
    internal const int Days = 29;
    internal sealed record Receipt(int Column, long Item, int SaleDay, long Price);
    internal sealed record Offer(int Column, long Limit, long Price);
    private readonly Receipt[] receipts;
    private readonly Offer[] offers;
    private readonly double[] currentCash, totalCost;
    private readonly long budget;
    private readonly int[] cutoffs;
    private readonly List<(double[] Row, double Limit)> cuts = [];

    internal DailyTradeCashFlow(Receipt[] receipts, Offer[] offers, double[] currentCash, double[] totalCost, long budget)
    {
        this.receipts = receipts;
        this.offers = offers;
        this.currentCash = currentCash;
        this.totalCost = totalCost;
        this.budget = budget;
        // Within an interval with no new money the last purchase day is the tightest.
        cutoffs = receipts.Select(r => r.SaleDay).Where(day => day > 0).Distinct().Order().ToArray();
    }

    private double[] AfterReceipts(double[] cost, int day)
    {
        var row = (double[])cost.Clone();
        foreach (var r in receipts.Where(r => r.SaleDay < day)) row[r.Column] -= r.Price;
        return row;
    }

    private double[] FinalRow() => AfterReceipts(totalCost, Days);
    private static double Value(double[] row, double[] x) => row.Zip(x, (a,b) => a*b).Sum();

    // For a fixed plan this supporting inequality is exact, including whole units.
    private (double[] Row, double Limit) Prefix(double[] x, int day)
    {
        var row = AfterReceipts(currentCash, day);
        long limit = budget;
        foreach (var offer in offers)
        {
            long remaining = (Days - day) * offer.Limit;
            if (x[offer.Column] <= remaining) continue;
            row[offer.Column] += offer.Price;
            limit = checked(limit + remaining * offer.Price);
        }
        return (row, limit);
    }

    internal void ForFixedPurchases(double[] x, List<double[]> rows, List<double> lower, List<double> caps)
    {
        rows.Add(FinalRow()); lower.Add(double.NegativeInfinity); caps.Add(budget);
        foreach (int day in cutoffs)
        {
            var (row,limit) = Prefix(x, day);
            rows.Add(row); lower.Add(double.NegativeInfinity); caps.Add(limit);
        }
    }

    internal DailyLinearOptimizer.Result? Solve(double[] objective, double[] upper, IReadOnlyList<double[]> rows,
        IReadOnlyList<double> lower, IReadOnlyList<double> caps, double seconds, Action? check,
        int integerColumns, int[] extraIntegers, double[]? initial)
    {
        var timer = Stopwatch.StartNew();
        double Remaining() => Math.Max(.001, seconds - timer.Elapsed.TotalSeconds);
        // Most plans already meet every dated limit. Only expand a prefix when
        // it actually cuts off a candidate. All cuts are valid for every plan.
        for (int pass = 0; pass < 2; pass++)
        {
            var result = DailyLinearOptimizer.Solve(objective, upper, [..rows, ..cuts.Select(c => c.Row)],
                [..lower, ..cuts.Select(_ => double.NegativeInfinity)], [..caps, ..cuts.Select(c => c.Limit)],
                true, Remaining(), check, integerColumns, extraIntegers, initial);
            if (result == null) return null;
            var violations = cutoffs.Select(day => Prefix(result.Values, day)).Append((Row:FinalRow(),Limit:(double)budget))
                .Where(c => Value(c.Row, result.Values) > c.Limit + 1e-5).ToArray();
            if (violations.Length == 0) return result;
            cuts.AddRange(violations);
        }

        // Exact sparse formulation for tighter instances. Auxiliary variables
        // are lower bounds for integer order quantities, never fractional orders.
        static Dictionary<int,double> Sparse(double[] row) => row.Select((v,i) => (v,i))
            .Where(p => p.v != 0).ToDictionary(p => p.i, p => p.v);
        var matrix = rows.Select(r => (IReadOnlyDictionary<int,double>)Sparse(r)).ToList();
        var lows = lower.ToList(); var highs = caps.ToList(); var bounds = upper.ToList();
        matrix.Add(Sparse(FinalRow())); lows.Add(double.NegativeInfinity); highs.Add(budget);
        var seed = initial?.ToList();
        foreach (int day in cutoffs)
        {
            var funding = Sparse(AfterReceipts(currentCash, day));
            foreach (var offer in offers)
            {
                long remaining = (Days-day)*offer.Limit;
                int aux = bounds.Count;
                bounds.Add(day*offer.Limit);
                seed?.Add(Math.Max(0, initial![offer.Column]-remaining));
                matrix.Add(new Dictionary<int,double> { [offer.Column]=1, [aux]=-1 });
                lows.Add(double.NegativeInfinity); highs.Add(remaining);
                funding[aux] = offer.Price;
            }
            matrix.Add(funding); lows.Add(double.NegativeInfinity); highs.Add(budget);
        }
        var costs = new double[bounds.Count]; objective.CopyTo(costs,0);
        var exact = DailyLinearOptimizer.SolveSparse(costs,bounds.ToArray(),matrix,lows,highs,true,
            Remaining(),check,integerColumns,extraIntegers,seed?.ToArray());
        return exact == null ? null : exact with { Values=exact.Values[..upper.Length] };
    }

    internal JsonObject Report(double[] x)
    {
        long spent = checked((long)Value(currentCash,x));
        long purchases = offers.Sum(o => checked((long)x[o.Column] * o.Price));
        long pills = checked((long)Value(totalCost,x)-spent-purchases);
        long balance = budget-spent;
        Require(balance >= 0, "Current purchases exceed available cash");
        var days = new JsonArray();
        for (int day=1; day<=Days; day++)
        {
            long received = receipts.Where(r => r.SaleDay==day-1).Sum(r => checked((long)x[r.Column]*r.Price));
            long bought = offers.Sum(o => checked(Math.Clamp((long)x[o.Column]-(Days-day)*o.Limit,0L,o.Limit)*o.Price));
            long potionCost = day==Days ? pills : 0;
            balance = checked(balance+received-bought-potionCost);
            Require(balance >= 0,"Future purchases precede sale proceeds");
            days.Add(O(("day",day),("receipts",received),("purchases",bought),("potion_cost",potionCost),("closing_cash",balance)));
        }
        return O(("initial_budget",budget),("current_spend",spent),("days",days),
            ("receipts",Array(receipts.Where(r => x[r.Column]>0).Select(r =>
                O(("item",r.Item),("sale_day",r.SaleDay),("available_day",r.SaleDay+1),("count",(long)x[r.Column]),("price",r.Price))))));
    }
}
