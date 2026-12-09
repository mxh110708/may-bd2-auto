using System.Globalization;
using System.Text.Json.Nodes;
using static Dustweave.DailyData;

namespace Dustweave;

/// <summary>Runs user-configured post-daily AFK tools (Territory / Fishing) after routine daily work completes.</summary>
public static class DailyPostDaily
{
    public const string Stage = DailyPostDailyTools.Stage;

    public static async Task<JsonObject> Run(DailyWorkflow w)
    {
        var config = w.Settings.PostDaily ?? new();
        if (!config.HasRunnableSteps)
            return DailyWorkflow.Skipped("post_daily_disabled");

        var steps = config.Steps
            .Where(s => s is { Enabled: true } && DailyPostDailyTools.IsSupported(s.ToolId))
            .ToArray();
        if (steps.Length == 0)
            return DailyWorkflow.Skipped("post_daily_disabled");

        var outcomes = new JsonArray();
        var summaries = new List<string>();
        bool anyCompleted = false, anyPartial = false, anySkipped = false;
        bool stoppedByOperator = false;

        for (int i = 0; i < steps.Length; i++)
        {
            if (w.StopRequested)
            {
                stoppedByOperator = true;
                if (steps[i..].Any(s => s.StopMode == PostDailyStopModes.Duration))
                    anyPartial = true;
                break;
            }
            var step = steps[i];
            bool hasNext = i + 1 < steps.Length;
            JsonObject outcome = step.ToolId switch
            {
                DailyPostDailyTools.Territory => await RunTerritoryStepAsync(w, step, i, steps.Length),
                DailyPostDailyTools.Fishing => await RunFishingStepAsync(w, step, i, steps.Length, hasNext),
                _ => O(("tool", step.ToolId), ("state", "skipped"), ("reason", "不支持的工具：" + step.ToolId))
            };
            outcomes.Add(outcome);
            string state = S(outcome["state"]);
            string summary = S(outcome["summary"]);
            if (summary.Length > 0) summaries.Add(summary);
            if (state == "completed") anyCompleted = true;
            else if (state == "skipped") anySkipped = true;
            else anyPartial = true;

            if (B(outcome["stopped_by_operator"]) || w.StopRequested)
            {
                stoppedByOperator = true;
                if (i + 1 < steps.Length && steps[(i + 1)..].Any(s => s.StopMode == PostDailyStopModes.Duration))
                    anyPartial = true;
                break;
            }
        }

        string finalState = anyPartial
            ? "partial"
            : anyCompleted
                ? "completed"
                : anySkipped
                    ? "skipped"
                    : stoppedByOperator
                        ? "completed"
                        : "skipped";

        string detail = string.Join("；", summaries.Where(s => !string.IsNullOrWhiteSpace(s)));
        var result = O(
            ("state", finalState),
            ("detail", detail),
            ("steps", outcomes),
            ("stopped_by_operator", stoppedByOperator),
            ("engine", "dotnet-post-daily-v1"));
        w.Save("post-daily-latest.json", result);
        return result;
    }

    private static async Task<JsonObject> RunTerritoryStepAsync(DailyWorkflow w, PostDailyToolStep step, int index, int totalSteps)
    {
        var options = step.UseToolSettings
            ? PostDailyTerritoryOptions.LoadToolDefaults(w.Root)
            : (step.Territory ?? new()).Clone();
        options.Validate();

        if (!options.Logging && !options.Mining && !options.Farming && !options.Cooking)
            return StepResult(DailyPostDailyTools.Territory, "skipped", 0, "领地自动化未勾选任何作业项，已跳过");
        if (options.Farming && options.FixedCrop && options.FixedSeedId <= 0)
            return StepResult(DailyPostDailyTools.Territory, "partial", 0, "领地固定种植未选择作物，请先在日常后设置中选择作物");

        ReportProgress(w, "post_territory", 0, step.StopMode == PostDailyStopModes.Duration ? step.DurationMinutes : 0,
            PrefixStep(index, totalSteps, "正在进入领地卡带…"));

        try
        {
            if (!await DailyTravel.Enter(w, 2, "square.pack", packType: 13, surfaces: ["AvatarLifeGameFieldDefaultUI"]))
                return StepResult(DailyPostDailyTools.Territory, "skipped", 0, "领地卡带尚未开放，已跳过");
            await DailyMiniGameChannel.Connect(w, "connect-territory");
        }
        catch (StageHostException ex) when (ex.Kind == "stopped")
        {
            return StepResult(DailyPostDailyTools.Territory, step.StopMode == PostDailyStopModes.Unlimited ? "completed" : "partial", 0,
                "进入领地前已手动停止", stoppedByOperator: true);
        }

        var channel = new DailyMiniGameChannel("BD2Territory", w.Context["actor"]!.AsArray());
        try
        {
            channel.Acquire();
            return await RunTerritoryConnectedAsync(w, step, options, index, totalSteps, channel.Read, channel.Write);
        }
        finally
        {
            await DailyMiniGameChannel.RetireAsync(w);
        }
    }

    internal static async Task<JsonObject> RunTerritoryConnectedAsync(
        DailyWorkflow w,
        PostDailyToolStep step,
        PostDailyTerritoryOptions options,
        int index,
        int totalSteps,
        Func<string, JsonObject> read,
        Action<string, JsonNode> write)
    {
        long now = w.Driver.UtcTicks;
        var prior = read("control.json");
        if (B(prior["Enabled"]) && N(prior["UntilUtcTicks"]) > now)
            return StepResult(DailyPostDailyTools.Territory, "partial", 0, "领地已有其他运行中的控制器，未接管");

        string owner = Guid.NewGuid().ToString("N");
        int pid = I(w.Context["actor"]![0]);
        var command = O(("OwnerId", owner), ("ProcessId", pid), ("Enabled", true), ("UntilUtcTicks", now + TimeSpan.TicksPerSecond * 3));
        options.ApplyToControl(command);

        bool timed = step.StopMode == PostDailyStopModes.Duration;
        double targetSeconds = timed ? step.DurationMinutes * 60.0 : double.PositiveInfinity;
        double startedAt = w.Time;
        double unavailableSince = double.NaN;
        double lastProgressPublish = double.NegativeInfinity;
        bool started = false, catalogSaved = false;
        long? baseGathers = null, baseItems = null, baseCooked = null, baseSold = null, baseBatches = null;
        JsonObject lastState = new();

        string BuildSummary(string prefix, double elapsed)
        {
            long gathers = Math.Max(0, N(lastState["GatherReplies"]) - (baseGathers ?? N(lastState["GatherReplies"])));
            long items = Math.Max(0, N(lastState["ReceivedItems"]) - (baseItems ?? N(lastState["ReceivedItems"])));
            long cooked = Math.Max(0, N(lastState["Cooked"]) - (baseCooked ?? N(lastState["Cooked"])));
            long sold = Math.Max(0, N(lastState["SoldItems"]) - (baseSold ?? N(lastState["SoldItems"])));
            var parts = new List<string> { $"领地自动化 · {prefix}（{FormatDuration(elapsed)}）" };
            var metrics = new List<string>();
            if (gathers > 0 || items > 0) metrics.Add($"采集 {gathers} 次／{items} 个");
            if (cooked > 0) metrics.Add($"料理 {cooked} 份");
            if (sold > 0) metrics.Add($"售卖 {sold} 个");
            if (metrics.Count > 0) parts.Add(string.Join("，", metrics));
            return string.Join(" · ", parts);
        }

        try
        {
            while (true)
            {
                double elapsed = Math.Max(0, w.Time - startedAt);
                if (w.StopRequested)
                    return StepResult(DailyPostDailyTools.Territory, timed ? "partial" : "completed", elapsed,
                        BuildSummary(timed ? "已提前手动停止" : "已手动结束", elapsed),
                        stoppedByOperator: true, metrics: TerritoryMetrics(lastState, baseGathers, baseItems, baseCooked, baseSold, baseBatches));

                if (timed && elapsed >= targetSeconds)
                {
                    var latest = read("latest.json");
                    if (DailyWeeklyFishing.Fresh(latest, pid, w.Driver.UtcTicks)) lastState = latest;
                    return StepResult(DailyPostDailyTools.Territory, "completed", elapsed,
                        BuildSummary("已完成定时挂机", elapsed),
                        metrics: TerritoryMetrics(lastState, baseGathers, baseItems, baseCooked, baseSold, baseBatches));
                }

                try
                {
                    await w.Observe();
                }
                catch (StageHostException ex) when (ex.Kind == "stopped")
                {
                    return StepResult(DailyPostDailyTools.Territory, timed ? "partial" : "completed", elapsed,
                        BuildSummary(timed ? "已提前手动停止" : "已手动结束", elapsed),
                        stoppedByOperator: true, metrics: TerritoryMetrics(lastState, baseGathers, baseItems, baseCooked, baseSold, baseBatches));
                }

                lastState = read("latest.json");
                var current = read("control.json");
                if (B(current["Enabled"]) && N(current["UntilUtcTicks"]) > w.Driver.UtcTicks && S(current["OwnerId"]) != owner)
                    return StepResult(DailyPostDailyTools.Territory, "partial", elapsed,
                        BuildSummary("领地控制权已变化，已停止接管", elapsed),
                        metrics: TerritoryMetrics(lastState, baseGathers, baseItems, baseCooked, baseSold, baseBatches));

                bool fresh = DailyWeeklyFishing.Fresh(lastState, pid, w.Driver.UtcTicks);
                if (!fresh || !B(lastState["Ready"]))
                {
                    if (double.IsNaN(unavailableSince)) unavailableSince = w.Time;
                    if (w.Time - unavailableSince >= 15)
                        return StepResult(DailyPostDailyTools.Territory, "partial", elapsed,
                            BuildSummary(started ? "领地画面或连接暂不可用，已安全停止" : "领地画面尚未就绪，未开始挂机", elapsed),
                            metrics: TerritoryMetrics(lastState, baseGathers, baseItems, baseCooked, baseSold, baseBatches));
                    if (fresh && started)
                    {
                        command["UntilUtcTicks"] = w.Driver.UtcTicks + TimeSpan.TicksPerSecond * 3;
                        write("control.json", command);
                    }
                    await DelayQuietlyAsync(w, 200);
                    continue;
                }

                unavailableSince = double.NaN;
                if (!catalogSaved)
                {
                    PostDailyCatalogCache.SaveTerritoryFromSnapshot(w.Root, lastState);
                    if (lastState["Seeds"] is JsonArray { Count: > 0 } || lastState["Recipes"] is JsonArray { Count: > 0 })
                        catalogSaved = true;
                }
                if (baseGathers == null)
                {
                    baseGathers = N(lastState["GatherReplies"]);
                    baseItems = N(lastState["ReceivedItems"]);
                    baseCooked = N(lastState["Cooked"]);
                    baseSold = N(lastState["SoldItems"]);
                    baseBatches = N(lastState["CompletedBatches"]);
                }

                if (S(lastState["OwnerId"]) == owner && S(lastState["Error"]) != "")
                    return StepResult(DailyPostDailyTools.Territory, "partial", elapsed,
                        BuildSummary("运行暂停：" + S(lastState["Error"]), elapsed),
                        metrics: TerritoryMetrics(lastState, baseGathers, baseItems, baseCooked, baseSold, baseBatches));

                command["UntilUtcTicks"] = w.Driver.UtcTicks + TimeSpan.TicksPerSecond * 3;
                write("control.json", command);
                started = true;

                if (w.Time - lastProgressPublish >= 1.0)
                {
                    lastProgressPublish = w.Time;
                    int elapsedMin = Math.Clamp((int)(elapsed / 60.0), 0, timed ? step.DurationMinutes : int.MaxValue);
                    string timeInfo = timed
                        ? $"剩余 {FormatCountdown(Math.Max(0, targetSeconds - elapsed))}（{elapsedMin}/{step.DurationMinutes} 分钟）"
                        : $"已挂机 {FormatDuration(elapsed)}（不限时，随时可点停止）";
                    string phase = TerritoryPhaseLabel(S(lastState["WorkPhase"]), S(lastState["Reason"]));
                    long g = Math.Max(0, N(lastState["GatherReplies"]) - baseGathers.Value);
                    long c = Math.Max(0, N(lastState["Cooked"]) - baseCooked!.Value);
                    long s = Math.Max(0, N(lastState["SoldItems"]) - baseSold!.Value);
                    string stats = $"采集 {g}" + (c > 0 ? $" · 料理 {c}" : "") + (s > 0 ? $" · 售卖 {s}" : "");
                    ReportProgress(w, "post_territory", timed ? elapsedMin : 0, timed ? step.DurationMinutes : 0,
                        PrefixStep(index, totalSteps, $"领地自动化 · {timeInfo} · {phase} · {stats}"));
                }

                await DelayQuietlyAsync(w, 250);
            }
        }
        catch (IOException error)
        {
            double elapsed = Math.Max(0, w.Time - startedAt);
            w.Driver.Diagnostics.Event("post_daily_territory_io", O(("reason", error.Message)));
            return StepResult(DailyPostDailyTools.Territory, "partial", elapsed,
                BuildSummary("领地连接暂不可用，已安全停止", elapsed),
                metrics: TerritoryMetrics(lastState, baseGathers, baseItems, baseCooked, baseSold, baseBatches));
        }
        finally
        {
            await ReleasePipeAsync(w, pid, owner, command, read, write, started, "post_daily_territory_stop");
        }
    }

    private static async Task<JsonObject> RunFishingStepAsync(DailyWorkflow w, PostDailyToolStep step, int index, int totalSteps, bool hasNextStep)
    {
        var options = step.UseToolSettings
            ? PostDailyFishingOptions.LoadToolDefaults(w.Root)
            : (step.Fishing ?? new()).Clone();
        options.Validate();

        ReportProgress(w, "post_fishing", 0, step.StopMode == PostDailyStopModes.Duration ? step.DurationMinutes : 0,
            PrefixStep(index, totalSteps, "正在进入钓鱼卡带与钓点…"));

        var channel = new DailyMiniGameChannel("BD2Fishing", w.Context["actor"]!.AsArray().DeepClone().AsArray());
        bool connected = false;
        try
        {
            try
            {
                await DailyMiniGameChannel.Connect(w, "connect");
                connected = true;
                channel.Acquire();
                if (options.TargetMapGroupId > 0)
                {
                    Require(await DailyTravel.Enter(w, 2, "square.pack", packType: 12, surfaces: ["AvatarFishingHarborUI", "FishingGameFieldDefaultUI", "AvatarFishingWorldMapUI"]), "钓鱼卡带未开放");
                    if (await w.Has("AvatarFishingWorldMapUI"))
                        await w.Step("AvatarFishingWorldMapUI", "_objBackButton", absent: "AvatarFishingWorldMapUI");
                }
                else
                {
                    await DailyWeeklyFishing.Enter(w);
                }
            }
            catch (StageHostException ex) when (ex.Kind == "stopped")
            {
                return StepResult(DailyPostDailyTools.Fishing, step.StopMode == PostDailyStopModes.Unlimited ? "completed" : "partial", 0,
                    "进入钓鱼前已手动停止", stoppedByOperator: true);
            }
            catch (InvalidDataException ex) when (ex.Message.Contains("未开放", StringComparison.Ordinal))
            {
                return StepResult(DailyPostDailyTools.Fishing, "skipped", 0, "钓鱼卡带尚未开放，已跳过");
            }

            var outcome = await RunFishingConnectedAsync(w, step, options, index, totalSteps, channel.Read, channel.Write);

            if (hasNextStep && !w.StopRequested && !B(outcome["stopped_by_operator"]))
            {
                try
                {
                    if (await w.Has("FishingGameFieldDefaultUI"))
                    {
                        await w.Step("FishingGameFieldDefaultUI", "_objBackButton", expect: "AvatarFishingMessagePopupUI");
                        await w.Step(O(("ui", "AvatarFishingMessagePopupUI"), ("field", "_objBtnConfirm"), ("expect", "AvatarFishingHarborUI"), ("timeout", 45)));
                    }
                }
                catch (Exception ex) when (ex is StageHostException or DailyStepException or IOException)
                {
                    w.Driver.Diagnostics.Event("post_daily_fishing_leave_warn", O(("reason", ex.Message)));
                }
            }

            return outcome;
        }
        finally
        {
            if (connected) await DailyMiniGameChannel.RetireAsync(w);
        }
    }

    internal static async Task<JsonObject> RunFishingConnectedAsync(
        DailyWorkflow w,
        PostDailyToolStep step,
        PostDailyFishingOptions options,
        int index,
        int totalSteps,
        Func<string, JsonObject> read,
        Action<string, JsonNode> write)
    {
        long now = w.Driver.UtcTicks;
        var prior = read("control.json");
        if (DailyWeeklyFishing.Active(prior, now))
            return StepResult(DailyPostDailyTools.Fishing, "partial", 0, "另一钓鱼控制器正在运行，未接管");

        int pid = I(w.Context["actor"]![0]);
        string owner = Guid.NewGuid().ToString("N");
        var command = O(("OwnerId", owner), ("ProcessId", pid), ("Enabled", true), ("UntilUtcTicks", now + TimeSpan.TicksPerSecond * 3));
        options.ApplyToControl(command);

        bool timed = step.StopMode == PostDailyStopModes.Duration;
        double targetSeconds = timed ? step.DurationMinutes * 60.0 : double.PositiveInfinity;
        double startedAt = w.Time;
        double unavailableSince = double.NaN;
        double lastProgressPublish = double.NegativeInfinity;
        bool started = false, arrived = false, catalogSaved = false, draining = false;
        double drainDeadline = 0;
        long? baseCatches = null, baseSold = null, baseBait = null, baseRenewals = null;
        JsonObject lastState = new();

        string ActiveSeaName()
        {
            int id = I(lastState["MapGroupId"]);
            if (id <= 0) id = options.TargetMapGroupId;
            if (id <= 0) return "";
            if (lastState["FishingMaps"] is JsonArray maps)
            {
                foreach (var m in maps.OfType<JsonObject>())
                    if (I(m["MapGroupId"]) == id && S(m["Name"]).Trim().Length > 0)
                        return System.Text.RegularExpressions.Regex.Replace(S(m["Name"]), "<[^>]*>", "").Trim();
            }
            return PostDailyFishingMaps.FallbackName(id, "zh-CN");
        }

        string BuildSummary(string prefix, double elapsed)
        {
            long catches = Math.Max(0, N(lastState["Catches"]) - (baseCatches ?? N(lastState["Catches"])));
            long sold = Math.Max(0, N(lastState["SoldCount"]) - (baseSold ?? N(lastState["SoldCount"])));
            long renewals = Math.Max(0, N(lastState["MapRenewals"]) - (baseRenewals ?? N(lastState["MapRenewals"])));
            string sea = ActiveSeaName();
            string title = sea.Length > 0 ? $"自动钓鱼（{sea}）" : "自动钓鱼";
            var parts = new List<string> { $"{title} · {prefix}（{FormatDuration(elapsed)}）" };
            var metrics = new List<string> { $"钓获 {catches} 条" };
            if (sold > 0) metrics.Add($"售出 {sold} 条");
            if (renewals > 0) metrics.Add($"换图 {renewals} 次");
            parts.Add(string.Join("，", metrics));
            return string.Join(" · ", parts);
        }

        try
        {
            while (true)
            {
                double elapsed = arrived ? Math.Max(0, w.Time - startedAt) : 0;
                if (w.StopRequested)
                    return StepResult(DailyPostDailyTools.Fishing, timed ? "partial" : "completed", elapsed,
                        BuildSummary(timed ? "已提前手动停止" : "已手动结束", elapsed),
                        stoppedByOperator: true, metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));

                try
                {
                    await w.Observe();
                }
                catch (StageHostException ex) when (ex.Kind == "stopped")
                {
                    return StepResult(DailyPostDailyTools.Fishing, timed ? "partial" : "completed", elapsed,
                        BuildSummary(timed ? "已提前手动停止" : "已手动结束", elapsed),
                        stoppedByOperator: true, metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));
                }

                var current = read("control.json");
                if (DailyWeeklyFishing.Active(current, w.Driver.UtcTicks) && S(current["OwnerId"]) != owner)
                    return StepResult(DailyPostDailyTools.Fishing, "partial", elapsed,
                        BuildSummary("钓鱼控制权已变化，已停止接管", elapsed),
                        metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));

                lastState = read("latest.json");
                bool fresh = DailyWeeklyFishing.Fresh(lastState, pid, w.Driver.UtcTicks);
                if (fresh && S(lastState["Error"]) != "")
                    return StepResult(DailyPostDailyTools.Fishing, "partial", elapsed,
                        BuildSummary("运行暂停：" + S(lastState["Error"]), elapsed),
                        metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));

                bool targetPending = options.TargetMapGroupId > 0 && (!B(lastState["Ready"]) || I(lastState["MapGroupId"]) != options.TargetMapGroupId);
                bool canTravelTarget = targetPending && (B(lastState["LobbyReady"]) || B(lastState["Ready"]));
                bool transitional = B(lastState["MapTravelBusy"]) || B(lastState["Busy"]) || B(lastState["NetworkPending"])
                    || B(lastState["SaleActive"]) || B(lastState["SalePending"]) || canTravelTarget;
                double tolerance = transitional ? 120 : 15;
                if (!fresh || (!B(lastState["Ready"]) && !transitional && !B(lastState["ResultPopup"]) && !B(lastState["LevelPopup"])) || (targetPending && !arrived))
                {
                    if (fresh && !catalogSaved)
                    {
                        PostDailyCatalogCache.SaveFishingFromSnapshot(w.Root, lastState);
                        if (lastState["FishSpecies"] is JsonArray { Count: > 0 } && lastState["FishingMaps"] is JsonArray { Count: > 0 })
                            catalogSaved = true;
                    }
                    if (fresh && targetPending && lastState["FishingMaps"] is JsonArray maps)
                    {
                        foreach (var m in maps.OfType<JsonObject>())
                            if (I(m["MapGroupId"]) == options.TargetMapGroupId && !B(m["Unlocked"]))
                                return StepResult(DailyPostDailyTools.Fishing, "partial", elapsed,
                                    BuildSummary("目标海域尚未解锁，请在游戏内解锁或切换其他海域", elapsed),
                                    metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));
                    }
                    if (double.IsNaN(unavailableSince)) unavailableSince = w.Time;
                    if (w.Time - unavailableSince >= tolerance)
                        return StepResult(DailyPostDailyTools.Fishing, "partial", elapsed,
                            BuildSummary(targetPending ? "前往目标海域超时，已安全停止" : started ? "钓鱼画面或连接暂不可用，已安全停止" : "钓鱼心跳尚未就绪，未开始挂机", elapsed),
                            metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));
                    if (fresh && (started || canTravelTarget))
                    {
                        command["UntilUtcTicks"] = w.Driver.UtcTicks + TimeSpan.TicksPerSecond * 3;
                        write("control.json", command);
                        started = true;
                        if (targetPending && w.Time - lastProgressPublish >= 1.0)
                        {
                            lastProgressPublish = w.Time;
                            string sea = ActiveSeaName();
                            ReportProgress(w, "post_fishing", 0, timed ? step.DurationMinutes : 0,
                                PrefixStep(index, totalSteps, sea.Length > 0 ? $"自动钓鱼 · 正在前往目标海域（{sea}）…" : "自动钓鱼 · 正在前往目标海域…"));
                        }
                    }
                    await DelayQuietlyAsync(w, 150);
                    continue;
                }

                if (!arrived)
                {
                    arrived = true;
                    startedAt = w.Time;
                    elapsed = 0;
                }
                unavailableSince = double.NaN;
                if (!catalogSaved)
                {
                    PostDailyCatalogCache.SaveFishingFromSnapshot(w.Root, lastState);
                    if (lastState["FishSpecies"] is JsonArray { Count: > 0 } && (options.TargetMapGroupId == 0 || lastState["FishingMaps"] is JsonArray { Count: > 0 }))
                        catalogSaved = true;
                }
                if (baseCatches == null)
                {
                    baseCatches = N(lastState["Catches"]);
                    baseSold = N(lastState["SoldCount"]);
                    baseBait = N(lastState["BaitUsedCount"]);
                    baseRenewals = N(lastState["MapRenewals"]);
                }

                if (S(lastState["Error"]) != "")
                    return StepResult(DailyPostDailyTools.Fishing, "partial", elapsed,
                        BuildSummary("运行暂停：" + S(lastState["Error"]), elapsed),
                        metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));

                if (!draining && B(lastState["BagFull"]))
                {
                    if (!options.AutoSell)
                        return StepResult(DailyPostDailyTools.Fishing, "partial", elapsed,
                            BuildSummary("鱼背包已满且未开启自动出售，已停止后续抛竿", elapsed),
                            metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));
                    if (B(lastState["SaleReady"]) && N(lastState["SellableCount"]) <= 0 && !B(lastState["SaleActive"]) && !B(lastState["SalePending"]))
                        return StepResult(DailyPostDailyTools.Fishing, "partial", elapsed,
                            BuildSummary("鱼背包已满且没有符合保留规则的可售鱼，已停止后续抛竿", elapsed),
                            metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));
                }

                if (timed && elapsed >= targetSeconds)
                {
                    if (!step.GracefulStop || IsFishingIdle(lastState))
                        return StepResult(DailyPostDailyTools.Fishing, "completed", elapsed,
                            BuildSummary("已完成定时挂机", elapsed),
                            metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));
                    if (!draining)
                    {
                        draining = true;
                        drainDeadline = w.Time + 45;
                        command["NextCastMilliseconds"] = 60000;
                        ReportProgress(w, "post_fishing", step.DurationMinutes, step.DurationMinutes,
                            PrefixStep(index, totalSteps, "自动钓鱼 · 定时已到，等待本竿与结算完成后释放…"));
                    }
                    else if (w.Time >= drainDeadline)
                    {
                        return StepResult(DailyPostDailyTools.Fishing, "completed", elapsed,
                            BuildSummary("已完成定时挂机（收尾等待超时已释放）", elapsed),
                            metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));
                    }
                }

                command["UntilUtcTicks"] = w.Driver.UtcTicks + TimeSpan.TicksPerSecond * 3;
                write("control.json", command);
                started = true;

                if (!draining && w.Time - lastProgressPublish >= 1.0)
                {
                    lastProgressPublish = w.Time;
                    int elapsedMin = Math.Clamp((int)(elapsed / 60.0), 0, timed ? step.DurationMinutes : int.MaxValue);
                    string timeInfo = timed
                        ? $"剩余 {FormatCountdown(Math.Max(0, targetSeconds - elapsed))}（{elapsedMin}/{step.DurationMinutes} 分钟）"
                        : $"已挂机 {FormatDuration(elapsed)}（不限时，随时可点停止）";
                    long c = Math.Max(0, N(lastState["Catches"]) - baseCatches.Value);
                    long s = Math.Max(0, N(lastState["SoldCount"]) - baseSold!.Value);
                    string reason = S(lastState["Reason"]);
                    string stats = $"钓获 {c} 条" + (s > 0 ? $" · 售出 {s} 条" : "");
                    string sea = ActiveSeaName();
                    string title = sea.Length > 0 ? $"自动钓鱼（{sea}）" : "自动钓鱼";
                    ReportProgress(w, "post_fishing", timed ? elapsedMin : 0, timed ? step.DurationMinutes : 0,
                        PrefixStep(index, totalSteps, $"{title} · {timeInfo} · {(reason.Length > 0 ? reason + " · " : "")}{stats}"));
                }

                await DelayQuietlyAsync(w, 150);
            }
        }
        catch (IOException error)
        {
            double elapsed = Math.Max(0, w.Time - startedAt);
            w.Driver.Diagnostics.Event("post_daily_fishing_io", O(("reason", error.Message)));
            return StepResult(DailyPostDailyTools.Fishing, "partial", elapsed,
                BuildSummary("钓鱼连接暂不可用，已安全停止", elapsed),
                metrics: FishingMetrics(lastState, baseCatches, baseSold, baseBait, baseRenewals));
        }
        finally
        {
            await ReleasePipeAsync(w, pid, owner, command, read, write, started, "post_daily_fishing_stop");
        }
    }

    private static bool IsFishingIdle(JsonObject state) =>
        S(state["State"]) == "None"
        && !new[] { "ResultPopup", "LevelPopup", "NetworkPending", "Busy", "MapTravelBusy", "CastRunning", "SalePending", "SaleActive", "BaitPending" }
            .Any(k => B(state[k]));

    private static async Task ReleasePipeAsync(
        DailyWorkflow w,
        int pid,
        string owner,
        JsonObject command,
        Func<string, JsonObject> read,
        Action<string, JsonNode> write,
        bool started,
        string diagnosticEvent)
    {
        try
        {
            if (S(read("control.json")["OwnerId"]) == owner)
            {
                command["Enabled"] = false;
                command["UntilUtcTicks"] = 0;
                write("control.json", command);
            }
            double stopBy = w.Time + 3;
            while (started && w.Time < stopBy)
            {
                var stopped = read("latest.json");
                if (DailyWeeklyFishing.Fresh(stopped, pid, w.Driver.UtcTicks) && !B(stopped["Enabled"]))
                    break;
                await w.Driver.DelayAsync(TimeSpan.FromMilliseconds(100));
            }
        }
        catch (IOException error)
        {
            w.Driver.Diagnostics.Event(diagnosticEvent, O(("reason", error.Message)));
        }
    }

    private static async Task DelayQuietlyAsync(DailyWorkflow w, int milliseconds)
    {
        if (w.StopRequested) return;
        await w.Driver.DelayAsync(TimeSpan.FromMilliseconds(milliseconds));
    }

    private static void ReportProgress(DailyWorkflow w, string step, int completed, int total, string detail)
    {
        w.Report(detail);
        var payload = O(("step", step), ("completed", Math.Max(0, completed)), ("total", Math.Max(0, total)), ("unit", total > 0 ? "minutes" : ""), ("detail", detail));
        w.WorkProgress?.Invoke(payload);
    }

    private static string PrefixStep(int index, int totalSteps, string message) =>
        totalSteps > 1 ? $"[{index + 1}/{totalSteps}] {message}" : message;

    private static string TerritoryPhaseLabel(string workPhase, string reason) => workPhase switch
    {
        "Harvesting" => "收获作物",
        "Gathering" => "砍树／采矿",
        "Planting" => "集中播种",
        "Processing" => "料理／售卖",
        _ => reason.Length > 0 ? reason : "巡检等待"
    };

    private static JsonObject StepResult(string tool, string state, double elapsedSeconds, string summary, bool stoppedByOperator = false, JsonObject? metrics = null) =>
        O(("tool", tool), ("state", state), ("elapsed_seconds", Math.Round(Math.Max(0, elapsedSeconds), 1)),
            ("summary", summary), ("stopped_by_operator", stoppedByOperator), ("metrics", metrics));

    private static JsonObject TerritoryMetrics(JsonObject s, long? g, long? i, long? c, long? sold, long? b) =>
        O(("gather_replies", Math.Max(0, N(s["GatherReplies"]) - (g ?? N(s["GatherReplies"])))),
          ("received_items", Math.Max(0, N(s["ReceivedItems"]) - (i ?? N(s["ReceivedItems"])))),
          ("cooked", Math.Max(0, N(s["Cooked"]) - (c ?? N(s["Cooked"])))),
          ("sold_items", Math.Max(0, N(s["SoldItems"]) - (sold ?? N(s["SoldItems"])))),
          ("completed_batches", Math.Max(0, N(s["CompletedBatches"]) - (b ?? N(s["CompletedBatches"])))));

    private static JsonObject FishingMetrics(JsonObject s, long? c, long? sold, long? bait, long? renewals) =>
        O(("catches", Math.Max(0, N(s["Catches"]) - (c ?? N(s["Catches"])))),
          ("sold", Math.Max(0, N(s["SoldCount"]) - (sold ?? N(s["SoldCount"])))),
          ("bait_used", Math.Max(0, N(s["BaitUsedCount"]) - (bait ?? N(s["BaitUsedCount"])))),
          ("map_renewals", Math.Max(0, N(s["MapRenewals"]) - (renewals ?? N(s["MapRenewals"])))));

    internal static string FormatDuration(double seconds)
    {
        var span = TimeSpan.FromSeconds(Math.Max(0, seconds));
        if (span.TotalHours >= 1)
            return $"{(int)span.TotalHours} 小时 {span.Minutes} 分";
        if (span.TotalMinutes >= 1)
            return $"{(int)span.TotalMinutes} 分 {span.Seconds:00} 秒";
        return $"{Math.Max(0, (int)Math.Round(span.TotalSeconds))} 秒";
    }

    internal static string FormatCountdown(double seconds)
    {
        var span = TimeSpan.FromSeconds(Math.Max(0, Math.Ceiling(seconds)));
        return span.TotalHours >= 1
            ? $"{(int)span.TotalHours:00}:{span.Minutes:00}:{span.Seconds:00}"
            : $"{span.Minutes:00}:{span.Seconds:00}";
    }
}
