using System.Text.Json.Nodes;
using static Dustweave.DailyData;
using static Dustweave.DailyFieldRoute;
namespace Dustweave;

public sealed record DailyPotMap(long Pack, long Map, long[] Targets);

// Daily facts and route intent share one atomic checkpoint across standalone and
// merged journeys. Process IDs, package versions and weekly cycles are not keys.
internal sealed class DailyPotProgress
{
    private readonly DailyPotMap[] maps;
    private readonly HashSet<(long Pack, long Map, long Id)> targets;
    private readonly HashSet<(long Pack, long Map, long Id)> completed = [];
    private readonly string? path;
    private readonly JsonArray? scope;
    private (long Pack, long Map, long Id) cursor;
    internal DailyPotProgress(IEnumerable<DailyPotMap> maps, DailyWorkflow? workflow = null)
    {
        this.maps = DailyPotPlan.Supported(maps);
        targets = this.maps.SelectMany(m => m.Targets.Select(id => (m.Pack, m.Map, id))).ToHashSet();
        if (workflow == null) return;
        var context = workflow.Context;
        scope = new(Copy(context["actor"]![3]), Copy(context["actor"]![4]), Copy(context["server"]), Copy(context["cycle"]));
        path = Path.Combine(workflow.Root, "live", "pots-checkpoints", DailyIdentity.Hash(scope.ToJsonString()) + ".json");
        var saved = DailyJson.TryRead<JsonObject>(path);
        if (ImportConfirmed(saved, scope, completed) && saved?["cursor"] is JsonObject position)
            cursor = ReadKey(position);
        // Import only confirmed facts for this exact player, server and reset. The
        // active host retains its own route cursor and reconciles its own pending dashes.
        var sandbox = DailyAccountProgress.CurrentSandboxForImport(workflow.Root, S(scope[0]));
        if (sandbox != null)
        {
            var shared = DailyJson.TryRead<JsonObject>(Path.Combine(sandbox, "live", "pots-checkpoints", Path.GetFileName(path)));
            ImportConfirmed(shared, scope, completed);
        }
        // Upgrade older packages and close the crash window between accepting a
        // pickup receipt and saving the route checkpoint. Never infer completion
        // from an unscoped progress report or an uncertain action.
        var records = workflow.Business.MatchingRecords(context, DailyPots.Role,
            p => JsonNode.DeepEquals(p["cycle"], context["cycle"])).ToArray();
        foreach (var op in records)
        {
            long pack = N(op["scope"]?["pack"]), map = N(op["scope"]?["map"]), id = N(op["scope"]?["object"]);
            if (S(op["state"]) == "completed")
            {
                // Settled journal summaries retain the verified result even if
                // their diagnostic scene snapshots have already been compacted.
                if (N(op["result"]?["object"]) == id && N(op["result"]?["accepted"]) > 0) completed.Add((pack, map, id));
                if (op["after"] is JsonObject after && after["Readings"] is JsonArray)
                {
                    try
                    {
                        var observed = R(after, "field.pots", "$self") as JsonObject;
                        var plan = this.maps.FirstOrDefault(m => m.Pack == pack && m.Map == map);
                        if (plan != null && observed != null)
                            completed.UnionWith(plan.Targets.Except(DailyPotPlan.Unresolved(plan, observed)).Select(i => (pack, map, i)));
                    }
                    catch (Exception error) when (error is InvalidDataException or InvalidOperationException or System.Text.Json.JsonException)
                    { /* Optional old scene diagnostics cannot invalidate a settled pickup receipt. */ }
                }
            }
            else if (B(op["reconciliation"]?["server_obtained"])) completed.Add((pack, map, id));
        }
        foreach (var op in records.Where(DailyManagedBusiness.Pending).OrderBy(p => N(p["at"])))
        {
            var pending = (Pack: N(op["scope"]?["pack"]), Map: N(op["scope"]?["map"]), Id: N(op["scope"]?["object"]));
            if (targets.Contains(pending)) { completed.Remove(pending); cursor = pending; }
        }
        NormalizeCursor();
        Save();
    }
    private static long CheckpointNumber(JsonNode? node) =>
        node is JsonValue && long.TryParse(node.ToString(), System.Globalization.NumberStyles.Integer,
            System.Globalization.CultureInfo.InvariantCulture, out long value) ? value : 0;
    private static (long Pack, long Map, long Id) ReadKey(JsonObject row) =>
        (CheckpointNumber(row["pack"]), CheckpointNumber(row["map"]), CheckpointNumber(row["id"]));
    internal static bool ImportConfirmed(JsonObject? checkpoint, JsonArray scope, HashSet<(long Pack, long Map, long Id)> destination)
    {
        if (checkpoint == null || CheckpointNumber(checkpoint["schema"]) != 1 ||
            !JsonNode.DeepEquals(checkpoint["scope"], scope) || checkpoint["completed"] is not JsonArray entries) return false;
        foreach (var entry in entries.OfType<JsonObject>())
        {
            var key = ReadKey(entry);
            if (key.Pack > 0 && key.Map > 0 && key.Id > 0) destination.Add(key);
        }
        return true;
    }
    internal bool Complete(DailyPotMap map) => !map.Targets.Any(id => Outstanding(map, id));
    internal long[] Remaining(DailyPotMap map) => map.Targets.Where(id => Outstanding(map, id)).ToArray();
    private bool Outstanding(DailyPotMap map, long id) =>
        !FieldPotRules.Excluded(map.Pack, map.Map, id) && !completed.Contains((map.Pack, map.Map, id));
    internal long PreferredPack => cursor.Pack;
    internal long PreferredMap => cursor.Map;
    internal long PreferredTarget(DailyPotMap map) => cursor.Pack == map.Pack && cursor.Map == map.Map ? cursor.Id : 0;
    internal void Begin(DailyPotMap map, long id = 0)
    {
        if (Complete(map)) return;
        if (id == 0 && cursor.Pack == map.Pack && cursor.Map == map.Map) return;
        var next = (map.Pack, map.Map, id);
        if (cursor == next) return;
        cursor = next; Save();
    }
    internal void Confirm(long pack, long map, long id)
    {
        if (!targets.Contains((pack, map, id)) || !completed.Add((pack, map, id))) return;
        NormalizeCursor(); Save();
    }
    internal void FinishMap(DailyPotMap map)
    {
        // A bounded pass that deliberately deferred this map is no longer an
        // interrupted journey. Keep its pending targets, but allow a fresh route
        // order next time instead of forcing a stale destination indefinitely.
        if (cursor.Pack != map.Pack || cursor.Map != map.Map) return;
        cursor = default; Save();
    }
    internal void Observe(DailyPotMap map, IEnumerable<long> unresolved)
    {
        var remaining = unresolved.ToHashSet();
        bool changed = false;
        foreach (long id in map.Targets)
            if (targets.Contains((map.Pack, map.Map, id)) && !remaining.Contains(id)) changed |= completed.Add((map.Pack, map.Map, id));
        if (changed) { NormalizeCursor(); Save(); }
    }
    private void NormalizeCursor()
    {
        var map = maps.FirstOrDefault(m => m.Pack == cursor.Pack && m.Map == cursor.Map);
        if (map == null || Complete(map)) cursor = default;
        else if (!map.Targets.Contains(cursor.Id) || completed.Contains(cursor)) cursor.Id = 0;
    }
    private void Save()
    {
        if (path == null) return;
        DailyJson.Write(path, O(("schema", 1), ("scope", scope),
            ("completed", Array(completed.OrderBy(p => p.Pack).ThenBy(p => p.Map).ThenBy(p => p.Id)
                .Select(p => O(("pack", p.Pack), ("map", p.Map), ("id", p.Id))))),
            ("cursor", O(("pack", cursor.Pack), ("map", cursor.Map), ("id", cursor.Id)))));
    }
    internal JsonObject Read(string step = "collect") => new DailyWorkProgress(step, targets.Count(completed.Contains), targets.Count, "pots").ToJson();
    internal JsonObject Outcome(JsonArray mapResults)
    {
        var progress = Read("verify");
        bool finished = targets.Count > 0 && N(progress["completed"]) == targets.Count;
        return O(("state", finished ? "completed" : "partial"),
            ("reason", targets.Count == 0 ? "no_available_packs" : finished ? "pots_checked" : "pots_remaining"),
            ("pot_progress", progress), ("maps", mapResults), ("unverified_skipped", 6));
    }
}

/// <summary>Verified target identities, not saved Unity instances or completion flags.</summary>
public static class DailyPotPlan
{
    internal static DailyPotMap[] Supported(IEnumerable<DailyPotMap> maps) => maps.Where(m => !FieldPotRules.SkippedMap(m.Pack, m.Map))
        .Select(m => m with { Targets = m.Targets.Where(id => !FieldPotRules.Excluded(m.Pack, m.Map, id)).ToArray() })
        .Where(m => m.Targets.Length > 0).ToArray();
    public static DailyPotMap[] Selected(IEnumerable<DailyPotMap> maps, StagePreferences settings)
        => Supported(maps).Where(m => settings.IncludesPotMap(m.Map)).ToArray();
    public static DailyPotMap[] Read(JsonObject asset)
    {
        Require(N(asset["schema"]) == 1, "pots.route_schema");
        var maps = Rows(asset["maps"]).Select(m => new DailyPotMap(N(m["pack"]), N(m["map"]), m["targets"]!.AsArray().Select(N).ToArray())).ToArray();
        Require(maps.Length > 0 && maps.All(m => m.Pack > 0 && m.Map > 0 && m.Targets.Length > 0 && m.Targets.All(id => id > 0)
            && m.Targets.Distinct().Count() == m.Targets.Length) && maps.Select(m => (m.Pack, m.Map)).Distinct().Count() == maps.Length, "pots.route_invalid");
        // Older copied flow assets must not restore a retired detour or make
        // the remaining valid route fail validation.
        return Supported(maps);
    }
    public static JsonObject[] Remaining(DailyPotMap map, JsonObject snapshot) => Rows(snapshot["Pots"])
        .GroupBy(p => N(p["Id"])).Where(g => g.Count() == 1).Select(g => g.First())
        .Where(p => map.Pack == N(snapshot["Pack"]) && map.Map == N(snapshot["Map"]) && map.Targets.Contains(N(p["Id"])) && B(p["Active"]) && B(p["Alive"])
            && !FieldPotRules.Excluded(map.Pack, map.Map, N(p["Id"]))).ToArray();
    public static long[] Unresolved(DailyPotMap map, JsonObject snapshot) => map.Targets.Where(id =>
    {
        var rows = Rows(snapshot["Pots"]).Where(p => N(p["Id"]) == id).ToArray();
        return N(snapshot["Pack"]) != map.Pack || N(snapshot["Map"]) != map.Map || rows.Length != 1
            || rows[0]["Alive"] is not JsonValue v || !v.TryGetValue<bool>(out var alive) || alive;
    }).ToArray();
    public static JsonObject? Next(DailyPotMap map, JsonObject snapshot, ISet<long> deferred)
    {
        return ReachableWithin(Remaining(map, snapshot).Where(p => !deferred.Contains(N(p["Id"]))), double.PositiveInfinity)
            .MinBy(p => DailyRegionRouter.D(p["Distance"]));
    }
    internal static JsonObject[] ReachableWithin(IEnumerable<JsonObject> live, double limit) => live.Where(p =>
        B(p["Reachable"]) && p["Distance"] != null && DailyRegionRouter.D(p["Distance"]) <= limit).ToArray();
}

// An open tour ends at the last pot. The first leg uses the observed walking
// distance. For later legs the positions and differences in walking distance
// are estimates; every actual walk still resolves against the current terrain.
internal sealed class DailyPotItinerary
{
    internal const int Limit = 32;
    internal readonly record struct Stop(long Id, double X, double Y, double Z, double FromPlayer);
    private readonly Dictionary<(long Id, long Instance), Stop?> positions = [];
    private long[] previous = [];
    internal bool NeedsPositions { get; private set; } = true;

    internal static long[] Order(Stop[] stops, long[] previous)
    {
        int n = stops.Length;
        if (n < 3 || n > Limit) throw new ArgumentOutOfRangeException(nameof(stops));
        var cost = new double[n + 1, n + 1];
        for (int i = 0; i < n; i++)
        {
            var a = stops[i];
            cost[n, i] = cost[i, n] = a.FromPlayer;
            for (int j = 0; j < i; j++)
            {
                var b = stops[j];
                double dx = a.X - b.X, dy = a.Y - b.Y, dz = a.Z - b.Z;
                cost[i, j] = cost[j, i] = Math.Max(Math.Sqrt(dx * dx + dy * dy + dz * dz), Math.Abs(a.FromPlayer - b.FromPlayer));
            }
        }

        var tour = new int[n];
        var used = new bool[n];
        int from = n;
        for (int k = 0; k < n; k++)
        {
            int nearest = -1;
            for (int i = 0; i < n; i++)
                if (!used[i] && (nearest < 0 || cost[from, i] < cost[from, nearest])) nearest = i;
            tour[k] = nearest;
            used[nearest] = true;
            from = nearest;
        }

        double Length(int[] order)
        {
            double length = cost[n, order[0]];
            for (int i = 1; i < n; i++) length += cost[order[i - 1], order[i]];
            return length;
        }
        if (previous.Length >= n)
        {
            var indexes = stops.Select((s, i) => (s.Id, i)).ToDictionary(p => p.Id, p => p.i);
            var tail = previous.Where(indexes.ContainsKey).Select(id => indexes[id]).ToArray();
            if (tail.Length == n && Length(tail) <= Length(tour)) tour = tail;
        }

        // Reversing a segment changes only its two boundary edges. Include the
        // first and last stops so the optimizer can change the initial direction.
        for (int pass = 0; pass < n; pass++)
        {
            double bestSaving = .000001;
            int left = -1, right = -1;
            for (int i = 0; i < n - 1; i++)
            {
                int prior = i == 0 ? n : tour[i - 1];
                for (int j = i + 1; j < n; j++)
                {
                    double saving = cost[prior, tour[i]] - cost[prior, tour[j]];
                    if (j + 1 < n) saving += cost[tour[j], tour[j + 1]] - cost[tour[i], tour[j + 1]];
                    if (saving > bestSaving) { bestSaving = saving; left = i; right = j; }
                }
            }
            if (left < 0) break;
            System.Array.Reverse(tour, left, right - left + 1);
        }
        return tour.Select(i => stops[i].Id).ToArray();
    }

    private void ReadPositions(JsonObject evidence, JsonObject[] candidates)
    {
        positions.Clear();
        var instances = candidates.Select(p => N(p["Instance"])).ToHashSet();
        if (evidence["Readings"] is not JsonArray readings) return;
        foreach (var row in readings.OfType<JsonObject>())
        {
            if (S(row["Id"]) != "mainline.reward" || S(row["Error"]) != "") continue;
            if (!long.TryParse(S(row["InstanceId"]), out long instance) || !instances.Contains(instance) || row["Values"] is not JsonArray values) continue;
            string? Field(string name)
            {
                var value = values.OfType<JsonObject>().FirstOrDefault(v => S(v["Path"]) == name && S(v["Error"]) == "");
                return value == null ? null : S(value["Json"]);
            }
            double? Coordinate(string axis) => double.TryParse(Field("transform.position." + axis), System.Globalization.NumberStyles.Float,
                System.Globalization.CultureInfo.InvariantCulture, out double d) && double.IsFinite(d) ? d : null;
            if (!long.TryParse(Field(DailyFieldRoute.ObjectPath), out long id) || Coordinate("x") is not double x
                || Coordinate("y") is not double y || Coordinate("z") is not double z) continue;
            if (!positions.TryAdd((id, instance), new Stop(id, x, y, z, 0))) positions[(id, instance)] = null;
        }
    }

    internal JsonObject? Choose(JsonObject[] candidates, JsonObject evidence)
    {
        if (candidates.Length is < 3 or > Limit) return null;
        if (NeedsPositions) ReadPositions(evidence, candidates);
        var stops = new Stop[candidates.Length];
        for (int i = 0; i < stops.Length; i++)
        {
            var row = candidates[i];
            if (positions.GetValueOrDefault((N(row["Id"]), N(row["Instance"]))) is not Stop position)
            {
                NeedsPositions = true;
                return null;
            }
            stops[i] = position with { FromPlayer = DailyRegionRouter.D(row["Distance"]) };
        }
        NeedsPositions = false;
        previous = Order(stops, previous);
        return candidates.First(p => N(p["Id"]) == previous[0]);
    }
}

public static class DailyPots
{
    public const string Stage = "pots", Role = "pots.pickup";
    internal static void RecheckSkipped(JsonObject record)
    {
        if (record["items"] is not JsonArray items) return;
        foreach (var row in items.OfType<JsonObject>().Where(row => S(row["task"]) == Stage && S(row["state"]) == "skipped"))
        {
            if (row["result"] is not JsonObject result) continue;
            string reason = S(result["reason"]);
            if (reason is "disabled" or "pot_map_excluded" or "pot_route_excluded" or "no_selected_pot_maps") continue;
            static long Number(JsonNode? n) => long.TryParse(n?.ToString(), out long value) ? value : 0;
            bool unfinished = result["maps"] is JsonArray maps && maps.OfType<JsonObject>().Any(m =>
                Number(m["pack"]) > 0 && Number(m["map"]) > 0 && m["remaining"] is JsonArray ids
                && ids.Select(Number).Any(id => id > 0 && !FieldPotRules.Excluded(Number(m["pack"]), Number(m["map"]), id)));
            if (reason is not ("no_available_packs" or "pots_remaining") && !unfinished) continue;
            row["state"] = "partial";
            result["state"] = "partial";
            result["reason"] = reason == "no_available_packs" ? reason : "pots_remaining";
            result.Remove("detail");
            if (S(record["state"]) == "completed") record["state"] = "partial";
        }
    }
    private static bool Boolean(JsonNode? n) => n is JsonValue v && v.TryGetValue<bool>(out _);
    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<DailyFieldRoute, HashSet<(long, long)>> suppressionAttempted = new();
    // Fresh reconciliation supplements the durable, account/day-scoped checkpoint.
    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<DailyFieldRoute, HashSet<(long, long, long)>> recoveredTaken = new();
    private static readonly System.Runtime.CompilerServices.ConditionalWeakTable<DailyFieldRoute, Dictionary<long, DailyCollectionNavigator>> navigators = new();
    public static JsonObject State(JsonObject evidence)
    {
        var s = R(evidence, "field.pots", "$self") as JsonObject;
        Require(s != null && N(s["Pack"]) > 0 && N(s["Map"]) > 0 && s["Pots"] is JsonArray
            && Boolean(s["NetworkBusy"]) && Boolean(s["Running"]) && Boolean(s["NativeForcedMove"]) && Boolean(s["CanDash"]), "pots.observation_incomplete");
        Require(s!["Pots"]!.AsArray().All(p => p is JsonObject && N(p["Id"]) > 0 && Boolean(p["Alive"]) && Boolean(p["Active"])), "pots.observation_incomplete");
        return s;
    }
    public static DailyBusinessProof Proof() => new(Role, Stage, ["field.pots"], Verify,
        ["mainline.pickup", "mainline.pickup_list"], CanResume: (op, _) => N(op["scope"]?["pack"]) > 0 && N(op["scope"]?["map"]) > 0 && N(op["scope"]?["object"]) > 0);
    internal static JsonObject Verify(JsonObject op, JsonArray events, JsonObject after)
    {
        var before = op["before"]!.AsObject(); Identity(before, after);
        var a = State(before); var b = State(after); var scope = op["scope"]!;
        Require(N(a["Pack"]) == N(scope["pack"]) && N(a["Map"]) == N(scope["map"]) && N(b["Pack"]) == N(a["Pack"]) && N(b["Map"]) == N(a["Map"]), "pots.scene_changed");
        long id = N(scope["object"]);
        var original = Rows(a["Pots"]).Where(p => N(p["Id"]) == id).ToArray();
        var current = Rows(b["Pots"]).Where(p => N(p["Id"]) == id).ToArray();
        Require(original.Length == 1 && B(original[0]["Alive"]) && current.Length == 1 && !B(current[0]["Alive"]), "pots.pickup_unconfirmed");
        var replies = new List<JsonObject>();
        foreach (string role in new[] { "mainline.pickup", "mainline.pickup_list" })
        {
            // One dash can collide with several pots before the first reply.
            // Require the whole accepted chain, including actor and ordering,
            // rather than treating request/request/response/response as failure.
            replies.AddRange(Responses(role, events, before, after, minimum: 0));
        }
        Require(replies.Count > 0, "pots.receipt_pending");
        return O(("object", id), ("accepted", replies.Count));
    }
    // A fresh server collection query is the recovery boundary. A stale disk
    // flag, animation or timeout cannot authorize replay of the old dash.
    internal static bool RecoverySettled(JsonObject first, JsonObject second, long pack, long map, long id)
    {
        bool Idle(JsonObject s) => N(s["Pack"]) == pack && N(s["Map"]) == map
            && new[] { "NetworkBusy", "Running", "NativeForcedMove" }.All(k => Boolean(s[k]) && !B(s[k]));
        if (!Idle(first) || !Idle(second)) return false;
        var a = Rows(first["Pots"]).Where(p => N(p["Id"]) == id).ToArray();
        var b = Rows(second["Pots"]).Where(p => N(p["Id"]) == id).ToArray();
        return a.Length == 1 && b.Length == 1 && Boolean(a[0]["Alive"]) && Boolean(b[0]["Alive"]) && JsonNode.DeepEquals(a[0]["Alive"], b[0]["Alive"]);
    }
    private static Task<JsonObject> PotEvidence(DailyWorkflow w, bool positions = false) => w.WaitEvidence(positions ? ["field.pots", "mainline.reward"] : ["field.pots"], e =>
    {
        try { State(e); return true; }
        catch (Exception ex) when (ex is InvalidDataException or InvalidOperationException or System.Text.Json.JsonException) { return false; }
    }, 8, "pots.observation_incomplete");
    private static async Task<JsonObject> Snapshot(DailyWorkflow w) => State(await PotEvidence(w));
    private static async Task Stop(DailyWorkflow w)
    {
        var f = await w.Observe();
        if (FieldInputReady(f.Frame)) await w.Step("GameFieldDefaultUI", operation: "field_pot_stop");
    }
    private static async Task Settle(DailyFieldRoute route)
    {
        await route.FieldReady(settle: 0);
        await route.W.WaitEvidence(["field.pots"], e =>
        {
            var s = State(e);
            return !B(s["NativeForcedMove"]) && !B(s["NetworkBusy"]) && !B(s["Running"]);
        }, 20, "pots.waiting_ready");
    }
    internal static async Task PreparePack(DailyFieldRoute route, long pack)
    {
        // Field stages may begin at MenuUI. Enter closes that overlay through
        // normal cartridge reuse before requiring a movable field. If already
        // outdoors, let a guard's forced return finish before changing maps.
        if (FieldInputReady((await route.W.Observe()).Frame))
        {
            await Stop(route.W); await Settle(route);
        }
        await route.Enter(pack);
        await route.FieldReady(settle: 0); await Stop(route.W); await Settle(route);
    }
    private static async Task Protect(DailyFieldRoute route, double? walkingDistance = null, bool continuous = false)
    {
        await route.FieldReady(settle: 0);
        var e = await route.Evidence();
        var location = (N(Map(e)["packId"]), N(Map(e)["id"]));
        var attempted = suppressionAttempted.GetOrCreateValue(route);
        if (route.CanSuppress(location.Item2) && B(R(e, "mainline.map", "HasCanOverwhelmMonster()")) && !attempted.Contains(location))
        {
            var result = await route.Skill(3, optional: true);
            if (S(result["state"]) == "skipped") attempted.Add(location); // No menu loop when this account cannot suppress.
        }
        await route.Protection(await route.Evidence(), walking: true, speed: true, walkingDistance: walkingDistance, continuous: continuous);
        e = await route.Evidence();
        if (route.MovementThreat(e) && Remaining(e, 17) <= 5)
            throw new DailyTravelBlocked("pots.stealth_unavailable");
    }
    // Resume from the actual landing, including same-map knockback. A loading
    // race can invalidate one recovery too; bound that race and let the caller
    // defer this map rather than restarting the cartridge or the whole route.
    private static async Task ResumeMap(DailyFieldRoute route, DailyPotMap map)
    {
        for (int attempt = 0; ; attempt++)
        {
            try
            {
                await route.FieldReady(settle: 0);
                await Stop(route.W);
                await Settle(route);
                var current = await route.Evidence();
                if (N(Map(current)["packId"]) != map.Pack) throw new DailyTravelBlocked("pots.scene_changed");
                if (N(Map(current)["id"]) != map.Map) await Arrive(route, map);
                return;
            }
            catch (Exception ex) when (attempt == 0 && (ex is DailyCollectionLocationChanged || ex is DailyStepException step && UnsentTransition(step)))
            {
                route.W.Driver.Diagnostics.Event("pots_recovery_transition", O(("pack", map.Pack), ("map", map.Map), ("error", ex.Message)));
            }
        }
    }
    internal static bool RecoverableMovement(Exception ex) => ex is DailyTravelBlocked or DailyCollectionLocationChanged or DailyCollectionReadUnavailable
        || ex is DailyStepException step && UnsentTransition(step)
        || ex is StageHostException { Kind: "adapter", HoldQueue: false };
    internal static async Task StopDeferred(DailyFieldRoute route)
    {
        try { await Stop(route.W); }
        catch (Exception ex) when (RecoverableMovement(ex))
        { route.W.Driver.Diagnostics.Event("pots_deferred_stop_transition", O(("error", ex.Message))); }
    }
    private static async Task Go(DailyFieldRoute route, long pack, long destination)
    {
        var byPack = navigators.GetOrCreateValue(route);
        if (!byPack.TryGetValue(pack, out var nav))
            byPack[pack] = nav = new DailyCollectionNavigator(route, pack, await route.Evidence());
        // Pot routes include regions deliberately omitted by weekly collection.
        // Keep the same native graph, departure validation and bounded recovery.
        for (int step = 0; step < 64; step++)
        {
            if (await nav.Observe() == destination) return;
            nav.TrackProgress(O(("pot_destination", destination)));
            var plan = await nav.PlanPots(destination); var actions = Rows(plan["actions"]);
            if (actions.Length == 0) throw new DailyTravelBlocked("pots.no_route");
            if (S(actions[0]["kind"]) == "walk") await Protect(route);
            await nav.Step(actions[0]);
        }
        throw new DailyTravelBlocked("pots.route_retry_limit");
    }
    internal static async Task Arrive(DailyFieldRoute route, DailyPotMap map)
    {
        if (FieldPotRules.SkippedMap(map.Pack, map.Map)) return;
        if (map.Pack == 6 && map.Map == 612)
        {
            // Both entrances share a map ID but occupy disconnected regions.
            await Go(route, 6, 610); await Protect(route); await route.WalkGate(611, recovery: true);
            await Protect(route); await route.WalkGate(612, recovery: true); return;
        }
        await Go(route, map.Pack, map.Map);
    }
    internal static async Task Recover(DailyFieldRoute route)
    {
        var w = route.W;
        foreach (var op in w.Business.Records(w.Context, Role).Where(DailyManagedBusiness.Pending).ToArray())
        {
            long pack = N(op["scope"]?["pack"]), map = N(op["scope"]?["map"]), id = N(op["scope"]?["object"]);
            if (FieldPotRules.Excluded(pack, map, id))
            {
                // Retire the route intent, not the uncertain pickup result.
                // Never travel back, query for replay or count it as collected.
                await Stop(w);
                op["reconciliation"] = O(("method", FieldPotRules.SkippedMap(pack, map) ? "pot_map_excluded" : "pot_target_excluded"), ("at", w.Driver.UtcTicks),
                    ("previous_state", op["state"]), ("original_success_claimed", false), ("saved_action_replayed", false), ("actions", 0));
                op["state"] = "superseded"; w.Business.Save(op);
                continue;
            }
            await PreparePack(route, pack);
            await Arrive(route, new(pack, map, [id]));
            // Refresh server objects without reconciling unrelated weekly journals.
            JsonObject? server = null;
            try
            {
                var query = await w.Step(O(("ui", "GameFieldDefaultUI"), ("operation", "collection_query"), ("value", pack), ("items", new long[] { map })));
                await w.WaitEvidence(["mainline.network"], e =>
                {
                    var n = DailyData.State(e, "mainline.network", "$self");
                    if (S(n["Query"]) != S(query["id"])) return false;
                    if (S(n["State"]) == "failed") throw new StageHostException("pending", "pots.recovery_pending");
                    bool ready = S(n["State"]) == "ready" && S(n["Error"]) == "" && N(n["Pack"]) == pack && n["Maps"] is JsonArray maps && maps.Select(N).SequenceEqual([map]);
                    if (ready) server = n;
                    return ready;
                }, 35, "pots.recovery_pending");
            }
            catch (StageHostException ex) when (ex.Kind == "adapter" && !ex.HoldQueue) { throw new StageHostException("pending", "pots.recovery_pending"); }
            JsonArray rewards;
            try
            {
                rewards = JsonNode.Parse(S(server!["Rewards"])) as JsonArray ?? throw new InvalidDataException("Missing server reward list");
                Require(rewards.All(r => r is JsonObject && N(r["id"]) > 0), "Invalid server reward list");
            }
            catch (Exception ex) when (ex is InvalidDataException or System.Text.Json.JsonException) { throw new StageHostException("pending", "pots.recovery_pending"); }
            bool taken = Rows(rewards).Any(r => N(r["id"]) == id);
            double end = w.Time + 15;
            while (true)
            {
                var first = await Snapshot(w); await w.Delay(300); var second = await Snapshot(w);
                if (taken || RecoverySettled(first, second, pack, map, id) && B(Rows(second["Pots"]).Single(p => N(p["Id"]) == id)["Alive"]))
                {
                    if (taken) recoveredTaken.GetOrCreateValue(route).Add((pack, map, id));
                    op["reconciliation"] = O(("method", "fresh_server_query_and_native_pot_state"), ("at", w.Driver.UtcTicks),
                        ("previous_state", op["state"]), ("available", !taken), ("server_obtained", taken), ("actions", 0));
                    op["state"] = "superseded"; w.Business.Save(op);
                    if (taken) route.PotProgress?.Confirm(pack, map, id);
                    break;
                }
                if (w.Time >= end) throw new StageHostException("pending", "pots.recovery_pending");
            }
        }
    }
    internal const string DashButton = "$pointer/Parent/IntButtonLayout/IntButtonParent/Button - Dash";
    private const string PlayerPosition = "ὪὨὯὢὫὮὨὩὮὡὬ.transform.position.";

    private static double? FiniteNumber(string? value) =>
        double.TryParse(value, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out double n)
        && double.IsFinite(n) ? n : null;

    private static (double X, double Z)? Position(JsonObject row, string prefix)
    {
        double? Axis(string axis) => FiniteNumber(S(row[prefix + axis]));
        return Axis("x") is double x && Axis("z") is double z ? (x, z) : null;
    }
    private static double Gap((double X, double Z) a, (double X, double Z) b) =>
        Math.Sqrt(Math.Pow(a.X - b.X, 2) + Math.Pow(a.Z - b.Z, 2));

    // The ordinary reward walk resolves a reachable point INSIDE the object's game-defined
    // contact area. Follow that walk, then use the same dash control available to a player.
    // Navigation is non-consuming. Only the dash opens a pickup transaction.
    private static async Task<bool> WalkToContact(DailyFieldRoute route, DailyPotMap map, long id, JsonObject target)
    {
        var w = route.W;
        var instance = N(target["Instance"]);
        var clock = new DailyTravelProgress(w.Time);
        int replans = 0;
        async Task<JsonObject> Walk()
        {
            var evidence = await route.Evidence();
            if (N(Map(evidence)["id"]) != map.Map || N(Map(evidence)["packId"]) != map.Pack)
                throw new DailyTravelBlocked("pots.scene_changed");
            var walk = O(("ui", "GameFieldDefaultUI"), ("operation", "mainline_walk"), ("value", instance), ("require_stealth", route.MovementThreat(evidence)));
            if (N(evidence["Frame"]?["BridgeVersion"]) >= 153) walk["items"] = new JsonArray(map.Pack, map.Map, id, replans);
            await w.Step(walk);
            return evidence;
        }
        try
        {
            var travel = await Walk();
            (double X, double Z)? endpoint = null;
            double? endpointY = null;
            double nextProtection = w.Time + 2;
            double? contactWaiting = null;
            var end = w.Time + 120;
            while (w.Time < end)
            {
                var e = await w.Evidence("mainline.map", "mainline.reward", "field.pots", "route.navigation");
                Identity(travel, e);
                var s = State(e);
                if (N(s["Map"]) != map.Map || N(s["Pack"]) != map.Pack || B(s["NativeForcedMove"]))
                {
                    w.Driver.Diagnostics.Failure("pots_movement_interrupted", O(("pack", map.Pack), ("map", map.Map),
                        ("object", id), ("error", "pots.scene_changed"), ("actual", s)));
                    throw new DailyTravelBlocked("pots.scene_changed");
                }
                if (!FieldInputReady(e["Frame"]!.AsObject())) throw new DailyTravelBlocked("pots.scene_changed");
                var pot = Rows(s["Pots"]).SingleOrDefault(p => N(p["Id"]) == id && N(p["Instance"]) == instance);
                if (pot == null) throw new DailyTravelBlocked("pots.target_changed");
                if (!B(pot["Alive"])) return false;
                var nav = s["Navigation"] as JsonObject;
                var mapRow = FieldRows(e, "map").Single();
                var reward = FieldRows(e, "reward").SingleOrDefault(r => N(r["instance"]) == instance);
                if (Position(mapRow, PlayerPosition) is not { } player || reward == null || Position(reward, "transform.position.") is not { } center)
                    throw new DailyTravelBlocked("pots.observation_incomplete");
                // A local avoidance waypoint can be nowhere near the pot. Use only the
                // final planned goal, or the agent's destination on a direct route.
                var reading = Rows(e["Readings"]).FirstOrDefault(r => S(r["Id"]) == "route.navigation");
                var values = (reading?["Values"] as JsonArray)?.OfType<JsonObject>();
                string? AgentValue(string suffix) => S(values?.FirstOrDefault(v => S(v["Error"]) == ""
                    && S(v["Path"]).EndsWith("." + suffix, StringComparison.Ordinal))?["Json"]);
                bool direct = S(nav?["Status"]) == "native_walk";
                if (nav?["Goal"] is JsonArray { Count: 3 } goal)
                {
                    endpoint = (DailyRegionRouter.D(goal[0]), DailyRegionRouter.D(goal[2]));
                    endpointY = FiniteNumber(S(goal[1]));
                }
                else if (direct && FiniteNumber(AgentValue("destination.x")) is double x && FiniteNumber(AgentValue("destination.z")) is double z)
                {
                    endpoint = (x, z);
                    endpointY = FiniteNumber(AgentValue("destination.y"));
                }
                double? pathLeft = direct && AgentValue("hasPath") == "true" ? FiniteNumber(AgentValue("remainingDistance")) : null;
                double? ground = endpointY ?? FiniteNumber(S(reward["transform.position.y"]));
                double? playerY = FiniteNumber(S(mapRow[PlayerPosition + "y"]));
                bool sameFloor = !ground.HasValue || !playerY.HasValue || Math.Abs(ground.Value - playerY.Value) <= .65;
                bool pathArrived = !(direct && AgentValue("pathPending") == "true") && !(pathLeft > .35);
                bool stationary = clock.Sample([player.X, player.Z], pathLeft, w.Time);
                // An already reached goal can disappear from the navigation agent when
                // the game hands control back. Confirm a settled nearby character.
                bool settled = stationary && Gap(player, center) <= 1 && (endpoint == null || Gap(player, endpoint.Value) <= .35);
                // Current bridges report the native pickup area's height/sector rules.
                // Neither a sampled-point distance nor a solid corridor to the model
                // pivot can replace the game's actual pickup predicate.
                bool atContact = pot["ContactReady"] is JsonValue contact && contact.TryGetValue<bool>(out bool ready)
                    ? ready : sameFloor && pathArrived && (endpoint is { } stand && Gap(player, stand) <= .15 || settled);
                if (atContact)
                {
                    if (B(s["CanDash"]) && !B(s["NetworkBusy"])) return true;
                    contactWaiting ??= w.Time;
                    if (w.Time - contactWaiting >= 10)
                    {
                        w.Driver.Diagnostics.Failure("pots_dash_unavailable", O(("pack", map.Pack), ("map", map.Map),
                            ("object", id), ("error", "pots.waiting_ready"), ("actual", s)));
                        throw new PotApproachUnavailable("pots.waiting_ready");
                    }
                }
                else if (stationary)
                {
                    w.Driver.Diagnostics.Failure("pots_contact_stalled", O(("pack", map.Pack), ("map", map.Map), ("object", id), ("error", "pots.contact_walk_stalled"),
                        ("player", new[] { player.X, player.Z }), ("navigation", nav), ("path_remaining", pathLeft),
                        ("contact_ready", pot["ContactReady"]), ("replans", replans),
                        ("agent_has_path", AgentValue("hasPath")), ("agent_path_pending", AgentValue("pathPending")),
                        ("agent_stopping_distance", FiniteNumber(AgentValue("stoppingDistance"))),
                        ("pot_center", new[] { center.X, center.Z }), ("player_y", playerY), ("goal_y", endpointY),
                        ("can_dash", s["CanDash"]), ("network_busy", s["NetworkBusy"])));
                    if (replans >= 2) throw new PotApproachUnavailable("pots.contact_walk_stalled");
                    replans++;
                    await w.Step("GameFieldDefaultUI", operation: "mainline_cancel_nav");
                    await Protect(route, continuous: true);
                    travel = await Walk();
                    endpoint = null; endpointY = null; contactWaiting = null;
                    // Only an explicit, bounded recovery gets a fresh progress window.
                    // Ordinary speed/stealth renewals below preserve the original clock.
                    clock = new DailyTravelProgress(w.Time);
                    w.Driver.Diagnostics.Event("pots_contact_replanned", O(("pack", map.Pack), ("map", map.Map), ("object", id), ("attempt", replans)));
                    continue;
                }
                else contactWaiting = null;
                if (w.Time >= nextProtection)
                {
                    travel = await route.Evidence();
                    if (route.FastTravelDue(travel) || route.MovementThreat(travel) && Remaining(travel, 17) <= 4)
                    {
                        double pause = w.Time;
                        await w.Step("GameFieldDefaultUI", operation: "mainline_cancel_nav");
                        var stopped = await Snapshot(w);
                        if (N(stopped["Map"]) != map.Map || N(stopped["Pack"]) != map.Pack) throw new DailyTravelBlocked("pots.scene_changed");
                        if (Rows(stopped["Pots"]).Any(p => N(p["Id"]) == id && !B(p["Alive"]))) return false;
                        await Protect(route, continuous: true);
                        // Talent menus are intentional pauses. Renewing a buff
                        // must not erase a character's previous lack of motion.
                        clock.Suspend(w.Time - pause);
                        travel = await Walk();
                        endpoint = null;
                        endpointY = null;
                    }
                    nextProtection = w.Time + 2;
                }
                await w.Delay(140);
            }
            throw new PotApproachUnavailable("pots.contact_walk_stalled");
        }
        catch (DailyStepException ex) when (ex.DefinitelyNotDispatched && ex.Kind == "rejected"
            && (ex.Message.Contains("travel_unreachable:", StringComparison.Ordinal) || UnsentTransition(ex)))
        {
            // A failed walk is not a failed pickup. Return to current-field
            // recovery without discarding the other pots or their progress.
            if (ex.Message.Contains("travel_unreachable:", StringComparison.Ordinal) && !ex.Message.Contains("stealth_expired", StringComparison.Ordinal))
                throw new PotApproachUnavailable(ex.Message);
            throw new DailyTravelBlocked(ex.Message);
        }
        finally
        {
            try
            {
                if (FieldInputReady((await w.Observe()).Frame)) await w.Step("GameFieldDefaultUI", operation: "mainline_cancel_nav");
            }
            catch (DailyStepException ex) when (UnsentTransition(ex))
            {
                // The gate can finish loading between observation and cancel.
                // Do not replace the original movement result with this UI race.
                w.Driver.Diagnostics.Event("pots_cancel_transition", O(("pack", map.Pack), ("map", map.Map), ("object", id), ("error", ex.Message)));
            }
        }
    }
    private static bool UnsentTransition(DailyStepException ex) => ex.DefinitelyNotDispatched && ex.Kind == "rejected"
        && (ex.PresentationChanged || ex.Message == "Need one observed GameFieldDefaultUI; found 0");
    private sealed class PotApproachUnavailable(string message) : Exception(message);

    internal static async Task<JsonObject> Sweep(DailyFieldRoute route, DailyPotMap map, HashSet<long>? deferred = null,
        int targetBudget = int.MaxValue, double maxDistance = double.PositiveInfinity)
    {
        if (FieldPotRules.SkippedMap(map.Pack, map.Map))
            return O(("pack", map.Pack), ("map", map.Map), ("state", "skipped"), ("reason", "pot_map_excluded"),
                ("confirmed_actions", 0), ("attempted_targets", 0));
        var w = route.W; var failed = deferred ?? new HashSet<long>(); int confirmed = 0, attempted = 0;
        var deferredTargets = new JsonArray();
        void Defer(long id, string reason)
        {
            failed.Add(id);
            var detail = O(("pack", map.Pack), ("map", map.Map), ("object", id), ("reason", reason));
            deferredTargets.Add(detail);
            detail["error"] = reason;
            w.Driver.Diagnostics.Failure("pots_target_deferred", detail);
        }
        route.ContinuousFastTravel = true;
        route.PotProgress ??= new([map], w);
        if (route.PotProgress.Complete(map))
            return O(("pack", map.Pack), ("map", map.Map), ("state", "completed"), ("confirmed_actions", 0), ("attempted_targets", 0), ("remaining", new long[0]));
        route.PotProgress.Begin(map);
        var taken = recoveredTaken.GetOrCreateValue(route);
        long[] Unresolved(JsonObject s) => DailyPotPlan.Unresolved(map, s)
            .Where(id => !taken.Contains((map.Pack, map.Map, id)) && route.PotProgress.Remaining(map).Contains(id)).ToArray();
        void Report(JsonObject s)
        {
            if (N(s["Pack"]) != map.Pack || N(s["Map"]) != map.Map) throw new DailyTravelBlocked("pots.scene_changed");
            route.PotProgress.Observe(map, Unresolved(s));
            w.WorkProgress?.Invoke(route.PotProgress.Read());
        }
        // At most three bounded attempts per verified target. Reobserve after
        // every collision to adopt collateral pickups and manual progress.
        bool fullSweep = targetBudget == int.MaxValue && double.IsPositiveInfinity(maxDistance);
        var itinerary = new DailyPotItinerary();
        bool refreshedMissing = false;
        while (attempted < targetBudget)
        {
            if (!route.PotProgress.Remaining(map).Except(failed).Any()) break;
            await route.FieldReady(settle: 0);
            bool planTour = fullSweep && route.PotProgress.Remaining(map).Length is >= 3 and <= DailyPotItinerary.Limit;
            var evidence = await PotEvidence(w, planTour && itinerary.NeedsPositions);
            var snapshot = State(evidence);
            if (B(snapshot["NativeForcedMove"]) || B(snapshot["Running"]) || B(snapshot["NetworkBusy"]))
            {
                await Stop(w); await Settle(route);
                evidence = await PotEvidence(w, planTour && itinerary.NeedsPositions);
                snapshot = State(evidence);
            }
            if (N(snapshot["Pack"]) != map.Pack || N(snapshot["Map"]) != map.Map)
            {
                await ResumeMap(route, map);
                evidence = await PotEvidence(w, planTour && itinerary.NeedsPositions);
                snapshot = State(evidence);
            }
            Report(snapshot);
            var excluded = failed.Concat(taken.Where(t => t.Item1 == map.Pack && t.Item2 == map.Map).Select(t => t.Item3))
                .Concat(map.Targets.Except(route.PotProgress.Remaining(map))).ToHashSet();
            var live = DailyPotPlan.Remaining(map, snapshot).Where(p => !excluded.Contains(N(p["Id"]))).ToArray();
            var candidates = DailyPotPlan.ReachableWithin(live, maxDistance);
            var target = candidates.FirstOrDefault(p => N(p["Id"]) == route.PotProgress.PreferredTarget(map));
            if (target == null && planTour) target = itinerary.Choose(candidates, evidence);
            target ??= candidates.MinBy(p => DailyRegionRouter.D(p["Distance"]));
            // A full sweep rechecks a live target even when an earlier position or
            // an older observation component gave no path. A weekly detour needs a known distance.
            if (target == null && fullSweep)
                target = live.FirstOrDefault();
            if (target == null)
            {
                if (fullSweep && !refreshedMissing && Unresolved(snapshot).Any(id => !excluded.Contains(id)))
                {
                    refreshedMissing = true;
                    await w.Delay(500);
                    continue;
                }
                break;
            }
            attempted++;
            long id = N(target["Id"]);
            int movementFailures = 0;
            route.PotProgress.Begin(map, id);
            for (int attempt = 0; attempt < 3; attempt++)
            {
                if (taken.Contains((map.Pack, map.Map, id))) break;
                // A map sweep is a continuous walk even when each pot is nearby.
                // Reuse the normal speed talent (13), not the collision dash (2).
                try
                {
                    await Protect(route, target["Distance"] == null ? null : DailyRegionRouter.D(target["Distance"]), continuous: true);
                    var e = await w.WaitEvidence(["field.pots"], e => { var s = State(e); return !B(s["NetworkBusy"]) && !B(s["Running"]) && !B(s["NativeForcedMove"]) && B(s["CanDash"]); }, 15, "pots.waiting_ready");
                    var s = State(e);
                    if (N(s["Pack"]) != map.Pack || N(s["Map"]) != map.Map) throw new DailyTravelBlocked("pots.scene_changed");
                    var freshTarget = DailyPotPlan.Remaining(map, s).SingleOrDefault(p => N(p["Id"]) == id);
                    Report(s);
                    if (freshTarget == null) { if (route.PotProgress.Remaining(map).Contains(id)) Defer(id, "pots.target_missing"); break; }
                    target = freshTarget;
                    if (!await WalkToContact(route, map, id, target)) { Report(await Snapshot(w)); break; }
                    var arrived = await Snapshot(w);
                    if (N(arrived["Pack"]) != map.Pack || N(arrived["Map"]) != map.Map) throw new DailyTravelBlocked("pots.scene_changed");
                    if (!Rows(arrived["Pots"]).Any(p => N(p["Id"]) == id && B(p["Alive"]))) { Report(arrived); break; }
                    var button = await w.Pointer("GameFieldDefaultUI", t => S(t["Field"]) == DashButton && B(t["Enabled"]));
                    await w.Transact(Role, O(("pack", map.Pack), ("map", map.Map), ("object", id)),
                        O(("ui", "GameFieldDefaultUI"), ("field", button["Field"])), 10);
                    route.PotProgress.Confirm(map.Pack, map.Map, id);
                    confirmed++; break;
                }
                catch (PotApproachUnavailable ex)
                {
                    // This is the fresh native preflight, not a stale preview.
                    // Repeating the same unreachable approach cannot help. Keep
                    // it unresolved for a later run and continue other targets.
                    Defer(id, ex.Message); break;
                }
                catch (Exception ex) when (RecoverableMovement(ex))
                {
                    w.Driver.Diagnostics.Event("pots_route_recovery", O(("pack", map.Pack), ("map", map.Map), ("object", id),
                        ("attempt", attempt + 1), ("error", ex.Message)));
                    // An adapter failure after dispatch still owns an uncertain
                    // pickup. Reconcile it before any new dash, even on the last try.
                    if (w.Business.Records(w.Context, Role).Any(DailyManagedBusiness.Pending)) await Recover(route);
                    if (taken.Contains((map.Pack, map.Map, id))) break;
                    if (++movementFailures >= 2 || attempt == 2 || ex.Message == "pots.stealth_unavailable")
                    { Defer(id, ex.Message); break; }
                    await ResumeMap(route, map);
                }
                catch (StageHostException ex) when (ex.Kind == "pending" && !ex.HoldQueue)
                {
                    await Recover(route);
                    if (taken.Contains((map.Pack, map.Map, id))) break;
                    if (attempt == 2) { Defer(id, ex.Message); break; }
                    await ResumeMap(route, map);
                }
            }
        }
        try
        {
            var final = await Snapshot(w);
            if (N(final["Pack"]) == map.Pack && N(final["Map"]) == map.Map) Report(final);
        }
        catch (Exception ex) when (RecoverableMovement(ex))
        { w.Driver.Diagnostics.Event("pots_final_observation_deferred", O(("pack", map.Pack), ("map", map.Map), ("error", ex.Message))); }
        var remaining = route.PotProgress.Remaining(map);
        if (targetBudget == int.MaxValue) route.PotProgress.FinishMap(map);
        return O(("pack", map.Pack), ("map", map.Map), ("state", remaining.Length == 0 ? "completed" : "partial"),
            ("confirmed_actions", confirmed), ("attempted_targets", attempted), ("remaining", remaining), ("deferred", deferredTargets));
    }
    public static async Task<JsonObject> Run(DailyWorkflow w)
    {
        if (!w.Settings.Stages.Pots) return DailyWorkflow.Skipped("disabled");
        var supported = DailyPotPlan.Read(w.Asset("pot-routes.json"));
        var selected = DailyPotPlan.Selected(supported, w.Settings.Stages);
        var route = new DailyFieldRoute(w) { ProtectWeeklyTravel = true, ContinuousFastTravel = true };
        var results = new JsonArray();
        var available = route.Catalog.AvailablePacks(await route.Evidence()).ToHashSet();
        var plan = selected.Where(m => available.Contains(m.Pack)).ToArray();
        route.PotProgress = new(plan, w);
        w.WorkProgress?.Invoke(route.PotProgress.Read("plan"));
        await Recover(route);
        w.WorkProgress?.Invoke(route.PotProgress.Read("plan"));
        foreach (var map in plan.Where(route.PotProgress.Complete))
            results.Add(O(("pack", map.Pack), ("map", map.Map), ("state", "completed"), ("restored", true), ("remaining", new long[0])));
        if (supported.Length == 0) return DailyWorkflow.Skipped("pot_route_excluded");
        if (w.Settings.Stages.PotMaps is { Length: 0 })
            return O(("state", "skipped"), ("reason", "no_selected_pot_maps"), ("detail", "未选择撞罐子地图，已跳过撞罐子。"), ("selected_pot_maps", new JsonArray()));
        if (plan.Length == 0 && w.Settings.Stages.PotMaps != null)
            return O(("state", "skipped"), ("reason", "no_selected_pot_maps"), ("detail", "所选撞罐子地图当前均不可进入，已跳过撞罐子。"),
                ("selected_pot_maps", Array(w.Settings.Stages.PotMaps.Select(id => (JsonNode)JsonValue.Create(id)!))));
        if (plan.Length == 0) return route.PotProgress.Outcome(results);
        long current = N(R(await w.Evidence("navigation.pack"), "navigation.pack", DailyTravel.CurrentPack + ".Id"));
        var packs = plan.Where(m => !route.PotProgress.Complete(m)).Select(m => m.Pack).Distinct()
            .OrderBy(p => p == route.PotProgress.PreferredPack ? 0 : p == current ? 1 : 2).ThenBy(p => p).ToArray();
        await using var quickbar = new DailyFieldQuickbar(w);
        route.Quickbar = quickbar;
        await quickbar.EnsurePreparedAsync();
        try
        {
        foreach (long pack in packs)
        {
            try
            {
                var maps = plan.Where(m => m.Pack == pack && !route.PotProgress.Complete(m))
                    .OrderBy(m => m.Map == route.PotProgress.PreferredMap ? -1 : m.Map == 612 ? 1 : 0).ThenBy(m => m.Map).ToArray();
                route.PotProgress.Begin(maps[0]);
                await PreparePack(route, pack);
                if (pack == 1003 && N(Map(await route.Evidence())["id"]) == 10034) await DailyQuickTravel.TryMove(w, 1, 10031);
                foreach (var map in maps)
                {
                    route.PotProgress.Begin(map);
                    try { await Arrive(route, map); results.Add(await Sweep(route, map)); }
                    catch (Exception ex) when (RecoverableMovement(ex))
                    {
                        await StopDeferred(route);
                        route.PotProgress.FinishMap(map);
                        var remaining = route.PotProgress.Remaining(map);
                        w.Driver.Diagnostics.Event("pots_map_deferred", O(("pack", pack), ("map", map.Map), ("remaining", remaining), ("error", ex.Message)));
                        results.Add(O(("pack", pack), ("map", map.Map), ("state", "partial"), ("remaining", remaining), ("error", ex.Message)));
                    }
                    w.Save("pots-progress.json", O(("maps", results)));
                }
                if (pack == 1003 && N(Map(await route.Evidence())["id"]) == 10034) await DailyQuickTravel.TryMove(w, 1, 10031);
            }
            catch (Exception ex) when (RecoverableMovement(ex))
            {
                await StopDeferred(route);
                results.Add(O(("pack", pack), ("state", "partial"), ("error", ex.Message)));
                w.Save("pots-progress.json", O(("maps", results)));
            }
        }
        }
        finally
        {
            await quickbar.RestoreAsync();
            route.Quickbar = null;
        }
        var outcome = route.PotProgress.Outcome(results);
        if (w.Settings.Stages.PotMaps != null)
            outcome["selected_pot_maps"] = Array(w.Settings.Stages.PotMaps.Select(id => (JsonNode)JsonValue.Create(id)!));
        return outcome;
    }
}
