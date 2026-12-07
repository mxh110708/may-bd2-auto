using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

/// <summary>Policy progress only. Orders always come from a fresh native quote and wallet.</summary>
public sealed class DailyCookingPriorityJournal
{
    public JsonObject Job { get; }
    private readonly Dictionary<string, JsonObject> operations;
    public DailyCookingPriorityJournal(JsonObject context, JsonObject? saved, IEnumerable<JsonObject> records)
    {
        var identity = O(("account", context["actor"]![3]), ("player", context["actor"]![4]), ("server", context["server"]), ("cycle", context["cycle"]));
        bool sameOwner = saved != null && new[] { "account", "player", "server" }.All(k => JsonNode.DeepEquals(saved["context"]?[k], identity[k]));
        operations = sameOwner ? Rows(saved!["ledger"] ?? new JsonArray()).ToDictionary(o => S(o["id"]), Compact) : new();
        foreach (var op in records.Where(DailyTradeJournal.IsTrade)) operations[S(op["id"])] = Compact(op);
        Job = saved != null && S(saved["state"]) != "completed" && JsonNode.DeepEquals(saved["context"], identity)
            ? saved.DeepClone().AsObject() : O(("id", Guid.NewGuid().ToString("N")), ("state", "running"), ("phase", "purchase"),
                ("account", context["actor"]![3]), ("context", identity), ("recipes", new JsonObject()));
        Job["state"] = "running";
    }
    private static JsonObject Compact(JsonObject op)
    {
        var result = new JsonObject(new[] { "id", "role", "at", "state", "scope", "priority_settlement", "command_id", "confirmation_not_submitted" }
            .Where(op.ContainsKey).Select(k => new KeyValuePair<string, JsonNode?>(k, Copy(op[k]))));
        return result;
    }
    public void Snapshot() => Job["ledger"] = Array(Current);
    public JsonObject Scope(string action, long? recipe = null) => O(("trade_session", Job["id"]),
        ("manual_policy", TradePreferences.CookingPriorityMode), ("action", action), ("recipe", recipe));
    public void Record(JsonObject op) => operations[S(op["id"])] = Compact(op);
    internal static JsonObject Delta(JsonObject op) => op["priority_settlement"]?["delta"] as JsonObject ?? op["scope"]?["_proof"]?["delta"] as JsonObject ?? new();
    internal static bool Settled(JsonObject op) => S(op["state"]) == "completed" || op["priority_settlement"] is JsonObject;
    /// <summary>Read-only adoption of a settled native inventory, including partial cooking.
    /// This is not a replay or a claim that the original full order succeeded.</summary>
    public static JsonObject? ObserveSettlement(JsonObject op, JsonObject evidence)
    {
        var proof = op["scope"]?["_proof"] as JsonObject;
        if (proof?["delta"] is not JsonObject expected || op["before"] is not JsonObject before) return null;
        var old = DailyTradeResume.Wallet(before); var current = DailyTradeResume.Wallet(evidence);
        string kind = S(proof["kind"]); long units = 0, total = 1;
        if (kind == "buy")
        {
            var stock = Rows(proof["stock"] ?? new JsonArray());
            if (stock.Length == 1)
            {
                var row = stock[0]; total = N(row["count"]);
                long? Remaining(JsonObject e) => Rows(State(e, "trade.native", "$self")["Offers"])
                    .Where(o => N(o["Shop"]) == N(row["shop"]) && N(o["Product"]) == N(row["product"]))
                    .Select(o => (long?)N(o["Remaining"])).SingleOrDefault();
                var start = Remaining(before); var end = Remaining(evidence);
                if (start == null || end == null) return null;
                units = start.Value - end.Value;
            }
            else if (stock.Length == 0 && N(expected["potions"]) > 0)
            { total = N(expected["potions"]); units = N(current["potions"]) - N(old["potions"]); }
            else return null;
        }
        else if (kind == "cook")
        {
            total = N(proof["count"]); long output = N(proof["output_count"]);
            if (total <= 0 || output <= 0 || output % total != 0) return null;
            long change = N(current["items"]?[S(proof["item"])]) - N(old["items"]?[S(proof["item"])]);
            if (change < 0 || change % (output / total) != 0) return null;
            units = change / (output / total);
        }
        else return null;
        if (total <= 0 || units < 0 || units > total) return null;
        long Scale(JsonNode? value) { long n = N(value); if (n % total != 0) throw new InvalidDataException("Nonintegral native settlement"); return checked(n / total * units); }
        var items = new JsonObject(); foreach (var p in expected["items"] as JsonObject ?? new()) items[p.Key] = Scale(p.Value);
        var delta = O(("gold", Scale(expected["gold"])), ("potions", Scale(expected["potions"])), ("items", items));
        try { _ = DailyTradeProof.Delta(before, evidence, delta); }
        catch (InvalidDataException) { return null; }
        return O(("method", "adopt_settled_native_stock"), ("delta", delta), ("count", kind == "cook" ? units : 0), ("original_full_success_claimed", false));
    }
    private IEnumerable<JsonObject> Current => operations.Values.Where(o => S(o["scope"]?["trade_session"]) == S(Job["id"]));
    // A dispatched purchase with an unresolved reply retains its finite budget
    // reservation. Never replay it or count the same spend twice after restart.
    public static bool Charged(JsonObject op) => Settled(op) ||
        S(op["state"]) is "dispatching" or "unknown" ||
        S(op["state"]) == "superseded" && op["command_id"] != null && !B(op["confirmation_not_submitted"]);
    public long Spent => Current.Where(Charged).Sum(o => Math.Max(0, -N(Delta(o)["gold"])));
    public long Held => Current.Where(o => Charged(o) && !Settled(o))
        .Sum(o => Math.Max(0, -N(o["scope"]?["_proof"]?["delta"]?["gold"])));
    public long Made(long recipe) => Current.Where(o => Settled(o) && S(o["role"]) == "trade.cook" && N(o["scope"]?["recipe"]) == recipe)
        .Sum(o => N(o["priority_settlement"]?["count"] ?? o["scope"]?["count"]));
    public JsonObject Recipe(long recipe)
    {
        var entries = Job["recipes"]!.AsObject(); string key = recipe.ToString();
        if (entries[key] is not JsonObject row) entries[key] = row = O(("recipe", recipe), ("done", false));
        return row;
    }
}
