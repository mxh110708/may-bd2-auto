using System.Text.Json;
using System.Text.Json.Nodes;
using Dustweave.Accounts;
using static Dustweave.DailyData;
namespace Dustweave;

/// <summary>Recover from a network timeout once with a bounded cooldown wait and single game restart. Never switch, restore or renew credentials.</summary>
public static class DailyNetworkRecovery
{
    public const string RestartContext = "network_timeout_return_title";
    public const string RequestContext = "request_timeout_ack_only";
    public static readonly TimeSpan RestartCooldown = TimeSpan.FromSeconds(15);
    public const string Manual = "网络超时后的重启恢复未完成，已停止自动登录并保留进度。请先在游戏中确认网络和登录状态，再继续上次进度。";
    public const string Waiting = "网络超时，等待后将尝试重启一次游戏；原进度已保留。";
    public static StageHostException Interrupted() => new("network", Waiting) { HoldQueue = true, Display = DailyText.Of("network.recovery_wait", Waiting) };
    private static StageHostException Failure(string detail) => new("network", Manual + "（" + detail + "）") { HoldQueue = true, Display = DailyText.Of("network.recovery_manual", Manual) };

    internal static Task<JsonObject> ResumeQueueAsync(DailyQueueRequest request, Func<DailyQueueRequest, Task<JsonObject>> execute,
        Func<JsonObject, Task<bool>> recover, Func<bool> stopped)
        => ResumeQueueAsync(request, execute, (context, _) => recover(context), stopped);

    internal static async Task<JsonObject> ResumeQueueAsync(DailyQueueRequest request, Func<DailyQueueRequest, Task<JsonObject>> execute,
        Func<JsonObject, string, Task<bool>> recover, Func<bool> stopped)
    {
        var record = await execute(request);
        if (S(record["state"]) != "paused" || stopped()) return record;
        try
        {
            if (!await recover(record["context"]!.AsObject(), S(record["error_kind"])) || stopped()) return record;
            // Resume by ID: keep task selection, completed work and pending proofs.
            record = await execute(new(request.Root, request.Account, request.Output, S(record["id"])));
            // No second recovery in this invocation, including a new error popup.
            if (S(record["state"]) == "paused" && S(record["error_kind"]) == "network")
                throw Failure("重启游戏后再次网络超时，未再次重启");
        }
        catch (Exception error)
        {
            record["state"] = "paused"; record["error"] = error.Message; record["error_detail"] = error.ToString();
            record["display"] = JsonSerializer.SerializeToNode((error as StageHostException)?.Display);
            DailyJson.Write(DailyQueueEngine.RecordPath(request.Root, S(record["id"])), record);
        }
        return record;
    }

    public static JsonObject? Popup(JsonObject frame) => DailyNavigationDecision.Rows(frame)
        .SingleOrDefault(u => S(u["Type"]) == "MessagePopupUI" && S(u["NativeContext"]) == RestartContext);
    public static JsonObject? RequestTimeoutPopup(JsonObject frame) => DailyNavigationDecision.Rows(frame)
        .SingleOrDefault(u => S(u["Type"]) == "MessagePopupUI" && S(u["NativeContext"]) == RequestContext);
    public static bool IsNetworkTimeoutPopup(JsonObject frame) => Popup(frame) != null || RequestTimeoutPopup(frame) != null;
    public static bool TimeoutPopup(JsonObject frame)
    {
        var popup = Popup(frame);
        return N(frame["BridgeVersion"]) >= 146 && popup != null && B(popup["InputReady"])
            && (popup["Targets"] as JsonArray)?.Any(t => S(t?["Field"]) == "_buttonOK" && B(t?["Enabled"])) == true
            && !(popup["Targets"] as JsonArray)!.Any(t => S(t?["Field"]) == "_buttonCancel" && B(t?["Enabled"]))
            && !DailyNavigationDecision.Rows(frame).Any(u => B(u["Popup"]) && N(u["Id"]) != N(popup["Id"])
                && N(u["Order"]) >= N(popup["Order"]) && !DailyNavigationDecision.PassiveSurface(S(u["Type"])));
    }
    private static string Journal(string root, JsonObject context)
    {
        var actor = context["actor"]!.AsArray();
        return Path.Combine(root, "live", "diagnostics", "network-recovery", DailyIdentity.Hash(actor.ToJsonString()) + ".json");
    }
    // Only an explicit run with a fresh, healthy identified game resets the budget.
    // Reopening a failed popup or restarting the host never grants another login.
    public static void BeginManualRun(string root, DailyStageFrame observed)
    {
        long at = DateTime.UtcNow.Ticks;
        if (observed.Daily is not { State: "identified", Loading: false } d || d.Startup?.Visible == true || !StartupPolicy.Fresh(d, at)
            || Popup(observed.Frame) != null || DailyNavigationDecision.Rows(observed.Frame).Any(u => B(u["Popup"]))
            || d.AccountKey != S(observed.Context["actor"]?[3]) || d.PlayerKey != S(observed.Context["actor"]?[4])
            || at - N(observed.Frame["AtUtcTicks"]) is < 0 or > 30000000) return;
        string path = Journal(root, observed.Context);
        if (File.Exists(path)) DailyJson.Write(path, O(("state", "manual_ready"), ("used", false), ("at", DateTime.UtcNow.Ticks)));
    }

    internal static void Validate(DailyStageFrame observed, JsonObject context, string dailyInstance, long now)
    {
        var f = observed.Frame; var d = observed.Daily ?? throw new IOException("等待账号观察");
        var a = context["actor"]!.AsArray();
        if (N(f["ProcessId"]) != N(a[0]) || N(f["ProcessStartTicks"]) != N(a[1]) || S(f["Instance"]) != S(a[2])
            || d.ProcessId != N(a[0]) || d.ProcessStartTicks != N(a[1]) || d.InstanceId != dailyInstance)
            throw Failure("游戏进程或控制连接已变化");
        if (N(f["Protocol"]) != 1 || N(f["BridgeVersion"]) != DailyBridgeVersion.Current)
            throw Failure("执行组件已变化");
        foreach (var key in new[] { S(f["AccountKey"]), d.AccountKey })
            if (key.Length > 0 && key != S(a[3])) throw Failure("当前账号已变化");
        foreach (var role in new[] { S(f["PlayerKey"]), d.PlayerKey })
            if (role.Length > 0 && role != S(a[4])) throw Failure("当前角色已变化");
        if (d.Guild is { } g && (!string.IsNullOrEmpty(g.ServerKey) && g.ServerKey != S(context["server"])
            || !string.IsNullOrEmpty(g.CycleKey) && g.CycleKey != S(context["cycle"]))) throw Failure("服务器或每日重置周期已变化");
        if (d.ErrorCode.Length > 0 || d.LeaseOwner.Length > 0
            || S(f["Error"]) is not ("" or "Waiting for fresh account identity")) throw Failure("登录识别失败或控制已被接管");
        if (!StartupPolicy.Fresh(d, now) || now - N(f["AtUtcTicks"]) is < -20000000 or > 30000000)
            throw new IOException("等待最新登录观察");
    }

    // Injectable state machine: one error acknowledgement, one pinned title and
    // two advancing identity observations. Delays are observation only, not retries.
    internal static async Task<bool> RecoverAsync(JsonObject context, Func<Task<DailyStageFrame>> read,
        Func<Task> acknowledge, Action<StartupPermit?> permit, Action claim, Func<bool> stopped,
        Action<string> report, Func<long>? now = null, Func<TimeSpan, Task>? delay = null)
    {
        now ??= () => DateTime.UtcNow.Ticks; delay ??= t => Task.Delay(t);
        var elapsed = System.Diagnostics.Stopwatch.StartNew();
        long deadline = now() + TimeSpan.FromMinutes(3).Ticks;
        DailyStageFrame first = await read();
        if (Popup(first.Frame) == null) return false;
        string dailyInstance = first.Daily?.InstanceId ?? "";
        Validate(first, context, dailyInstance, now());
        void Stop() { if (stopped()) throw new StageHostException("stopped", "已停止网络恢复，原进度已保留。"); }
        long popupDeadline = now() + TimeSpan.FromSeconds(5).Ticks;
        // The observer can interrupt while the native popup is still animating.
        // Wait for its button without consuming an attempt or sending input.
        while (!TimeoutPopup(first.Frame))
        {
            Stop();
            if (now() >= popupDeadline || elapsed.Elapsed >= TimeSpan.FromSeconds(5))
                throw Failure("网络提示尚未就绪，未点击确认");
            await delay(TimeSpan.FromMilliseconds(350));
            try { var next = await read(); Validate(next, context, dailyInstance, now()); first = next; }
            catch (Exception e) when (e is IOException or TimeoutException) { continue; }
            if (Popup(first.Frame) == null) return false;
        }
        if (S(first.Frame["AccountKey"]) != S(context["actor"]![3]) || first.Daily!.AccountKey != S(context["actor"]![3]))
            throw Failure("尚未确认原登录账号");
        string owner = Guid.NewGuid().ToString("N");
        long popupId = N(Popup(first.Frame)!["Id"]), readySequence = 0;
        int title = 0; bool leftPopup = false, titleSeen = false, entered = false;
        try
        {
            Stop();
            claim(); // Durable BEFORE the first input. Even an uncertain receipt uses this attempt.
            report("network.recovery_wait");
            try { await acknowledge(); }
            catch (DailyStepException e) when (e.MayHaveDispatched) { /* Only observe; never send another confirmation. */ }
            long earliestStart = now() + TimeSpan.FromSeconds(3).Ticks;
            while (now() < deadline && elapsed.Elapsed < TimeSpan.FromMinutes(3))
            {
                Stop();
                DailyStageFrame current;
                try { current = await read(); Validate(current, context, dailyInstance, now()); }
                catch (Exception e) when (e is IOException or TimeoutException)
                { permit(null); await delay(TimeSpan.FromMilliseconds(350)); continue; }
                var f = current.Frame; var d = current.Daily!; var t = d.Startup;
                var popup = Popup(f);
                if (popup != null)
                {
                    permit(null);
                    if (leftPopup || N(popup["Id"]) != popupId) throw Failure("本次重新登录再次失败，未重复确认");
                    await delay(TimeSpan.FromMilliseconds(350)); continue;
                }
                leftPopup = true;
                bool ready = titleSeen && !d.Loading && d.State == "identified" && t?.Visible != true && S(f["Scene"]) is not ("Splash" or "ReGame")
                    && d.AccountKey == S(context["actor"]![3]) && d.PlayerKey == S(context["actor"]![4])
                    && S(f["AccountKey"]) == d.AccountKey && S(f["PlayerKey"]) == d.PlayerKey
                    && d.Guild?.ServerKey == S(context["server"]) && d.Guild.CycleKey == S(context["cycle"]);
                // Never accept another error/terms/account prompt. Loading without
                // observations is allowed to settle within the same fixed deadline.
                if (!ready && DailyNavigationDecision.Rows(f).Any(u => B(u["Popup"]) && !DailyNavigationDecision.PassiveSurface(S(u["Type"]))))
                    throw Failure("游戏弹窗需要手动处理");
                if (t?.Visible == true)
                {
                    titleSeen = true; readySequence = 0;
                    if (t.BlockReason.Contains("弹窗", StringComparison.Ordinal) || t.DownloadVisible)
                        throw Failure("启动页需要手动处理");
                    if (title != 0 && t.TitleInstanceId != 0 && title != t.TitleInstanceId)
                        throw Failure("已再次返回登录页，未重复登录");
                    if (t.Attempted) { entered = true; permit(null); }
                    else if (!entered && now() >= earliestStart && t.Supported && t.Ready && t.ClickEnabled && t.BlockReason.Length == 0
                        && t.TitleInstanceId != 0 && d.AccountKey == S(context["actor"]![3]))
                    {
                        title = t.TitleInstanceId;
                        Stop();
                        permit(new StartupPermit { Owner = owner, AccountKey = d.AccountKey, InstanceId = d.InstanceId,
                            ProcessId = d.ProcessId, ProcessStartTicks = d.ProcessStartTicks,
                            ExpiresUtcTicks = now() + TimeSpan.FromSeconds(5).Ticks, ResumeOnly = true, TitleInstanceId = title });
                    }
                    else permit(null);
                }
                else
                {
                    permit(null);
                    if (ready && readySequence > 0 && d.Sequence > readySequence) { Stop(); return true; }
                    readySequence = ready ? d.Sequence : 0;
                }
                await delay(TimeSpan.FromMilliseconds(350));
            }
            throw Failure("等待重新进入游戏超时，未再次登录");
        }
        finally { permit(null); }
    }

    // Injectable bounded wait + single game restart state machine. Never switches
    // or restores credentials, and never launches more than once per claimed attempt.
    internal static async Task<GameInstance> RestartAfterWaitAsync(
        JsonObject context,
        IGameHost host,
        Action launch,
        Action<GameInstance> acquire,
        Action<StartupPermit?> permit,
        Action claim,
        Func<bool> stopped,
        Action<string> report,
        Func<Task>? prepare = null,
        TimeSpan? wait = null,
        CancellationToken token = default,
        Func<DateTimeOffset>? clock = null,
        Func<TimeSpan, Task>? delay = null)
    {
        clock ??= () => DateTimeOffset.UtcNow;
        delay ??= t => Task.Delay(t, token);
        var cooldown = wait ?? RestartCooldown;
        void Stop()
        {
            if (stopped() || token.IsCancellationRequested)
                throw new StageHostException("stopped", "已停止网络恢复，原进度已保留。");
        }
        Stop();
        var old = await DailyProcessObservation.FindAsync(host, token) ?? throw Failure("游戏已退出");
        if (old.ProcessId != N(context["actor"]?[0]) || old.StartTicks != N(context["actor"]?[1]))
            throw Failure("游戏进程已变化");
        // Bounded cooldown wait before closing the game so transient network errors can settle.
        report("network.recovery_restart_wait");
        var waitUntil = clock().Add(cooldown);
        while (clock() < waitUntil)
        {
            Stop();
            if (!host.IsRunning(old))
                throw Failure("等待期间游戏已退出");
            var remaining = waitUntil - clock();
            var slice = remaining > TimeSpan.FromMilliseconds(250) ? TimeSpan.FromMilliseconds(250) : remaining;
            if (slice > TimeSpan.Zero) await delay(slice);
        }
        Stop();
        if (!host.IsRunning(old))
            throw Failure("等待期间游戏已退出");
        // Claim the single restart attempt durably BEFORE closing the game.
        claim();
        report("network.recovery_restarting");
        await host.CloseAsync(old, token);
        Stop();
        if (await DailyProcessObservation.FindAsync(host, token) != null)
            throw Failure("游戏未能正常关闭");
        launch(); // Exactly once. Failure does not recursively restart or sign in.
        var deadline = clock().AddMinutes(3);
        var elapsed = System.Diagnostics.Stopwatch.StartNew();
        GameInstance? game = null;
        ProcessScopePendingException? pending = null;
        while (true)
        {
            Stop();
            try { game = host.Find(); pending = null; }
            catch (ProcessScopePendingException error) { pending = error; }
            if (game != null) break;
            if (clock() >= deadline || elapsed.Elapsed >= TimeSpan.FromMinutes(3))
            {
                if (pending != null) throw pending;
                throw Failure("等待重启后的游戏进程超时");
            }
            await delay(TimeSpan.FromMilliseconds(350));
        }
        if (game == old || !Path.GetFullPath(game.Executable).Equals(Path.GetFullPath(old.Executable), StringComparison.OrdinalIgnoreCase))
            throw Failure("重启后的游戏程序路径不一致");
        try
        {
            await DailyPracticeRestart.EnterAsync(context, host, game, acquire, permit, token, clock, delay, deadline, elapsed);
        }
        catch (StageHostException error) when (error.Kind == "practice_restart")
        {
            throw Failure(error.Message);
        }
        if (prepare != null)
        {
            Stop();
            await prepare();
        }
        report("network.recovery_restarted");
        return game;
    }

    public static Task<bool> RunAsync(string root, JsonObject context, Func<bool> stopped, Action<string> report)
        => RunAsync(root, context, stopped, report, errorKind: null, prepare: null, accountSessions: null);

    public static async Task<bool> RunAsync(string root, JsonObject context, Func<bool> stopped, Action<string> report,
        string? errorKind, Func<Task>? prepare, IAccountSessions? accountSessions = null)
    {
        if (stopped()) return false;
        var host = new DailyGameHost(root);
        var actor = context["actor"]!.AsArray();
        var old = await DailyProcessObservation.FindAsync(host, CancellationToken.None, report, root);
        if (old == null || old.ProcessId != N(actor[0]) || old.StartTicks != N(actor[1])) return false;
        var oldMailbox = new DailyPipeMailbox(root, old);
        JsonObject? frame = null;
        try
        {
            var bytes = oldMailbox.Read("live", "snapshot.json");
            if (bytes != null) frame = JsonNode.Parse(bytes)?.AsObject();
        }
        catch (Exception e) when (e is IOException or TimeoutException or JsonException) { frame = null; }
        bool hasTimeoutPopup = frame != null && IsNetworkTimeoutPopup(frame);
        bool networkPause = string.Equals(errorKind, "network", StringComparison.Ordinal);
        if (!hasTimeoutPopup && !networkPause) return false;
        // Never restart over an unrelated blocking popup (terms, download, token expiry, etc.).
        if (frame != null && !hasTimeoutPopup && DailyNavigationDecision.Rows(frame).Any(u => B(u["Popup"]) && !DailyNavigationDecision.PassiveSurface(S(u["Type"]))))
            return false;
        string account = S(actor[3]);
        DailySandbox.RequireBoundAccount(account);
        using var ownAccounts = accountSessions == null ? new AccountSessions() : null;
        var accounts = accountSessions ?? ownAccounts!;
        if (accounts.Read().CurrentKey != account)
            throw Failure("当前账号已变化");
        GameLauncher.ValidateLaunchContext(old.Executable);
        if (oldMailbox.Read("live", "command.json") != null)
            throw Failure("上一操作仍待确认，未重启游戏");
        string journal = Journal(root, context), permitPath = Path.Combine(root, "startup-permit.json");
        var previousPermit = DailyJson.TryRead<StartupPermit>(permitPath);
        if (previousPermit != null && previousPermit.Owner.Length > 0 && previousPermit.ExpiresUtcTicks > DateTime.UtcNow.Ticks)
            throw Failure("已有登录操作正在进行");
        var saved = DailyJson.TryRead<JsonObject>(journal);
        if (saved == null && File.Exists(journal))
            throw Failure("上次恢复记录无法读取；请手动进入游戏后继续");
        var record = saved ?? new JsonObject();
        if (B(record["used"]))
            throw Failure("同一次运行已尝试重启游戏，请手动处理后继续");
        using var stopCts = new CancellationTokenSource();
        using var stopPoll = new PeriodicTimer(TimeSpan.FromMilliseconds(150));
        var watcher = Task.Run(async () =>
        {
            try
            {
                while (await stopPoll.WaitForNextTickAsync(stopCts.Token))
                    if (stopped()) { stopCts.Cancel(); break; }
            }
            catch (OperationCanceledException) { }
        });
        DailyPipeMailbox? newMailbox = null;
        string owner = "";
        void Permit(StartupPermit? value)
        {
            if (newMailbox == null) return;
            var prevBytes = newMailbox.Read("daily", "startup-permit.json");
            var active = prevBytes == null ? null : JsonSerializer.Deserialize<StartupPermit>(prevBytes, DailyJson.Options);
            if (value != null)
            {
                if (stopped() || stopCts.IsCancellationRequested)
                    throw new StageHostException("stopped", "已停止网络恢复。");
                if (active is { Owner.Length: > 0 } && active.Owner != owner && active.ExpiresUtcTicks > DateTime.UtcNow.Ticks)
                    throw Failure("另一项登录操作已接管");
                owner = value.Owner;
                newMailbox.Write("daily", "startup-permit.json", JsonSerializer.SerializeToUtf8Bytes(value, DailyJson.Options));
            }
            else if (owner.Length > 0 && active?.Owner == owner)
                newMailbox.Write("daily", "startup-permit.json", JsonSerializer.SerializeToUtf8Bytes(new StartupPermit(), DailyJson.Options));
        }
        try
        {
            var newGame = await RestartAfterWaitAsync(
                context,
                host,
                launch: () =>
                {
                    if (stopped() || stopCts.IsCancellationRequested)
                        throw new StageHostException("stopped", "已停止网络恢复，原进度已保留。");
                    if (accounts.Read().CurrentKey != account)
                        throw Failure("当前账号已变化");
                    GameLauncher.LaunchDirect(old.Executable);
                },
                acquire: game => { newMailbox = new(root, game); newMailbox.Acquire("daily"); },
                permit: Permit,
                claim: () =>
                {
                    if (B(record["used"]))
                        throw Failure("同一次运行已尝试重启游戏，请手动处理后继续");
                    record = O(("used", true), ("state", "restarting"), ("mode", "game_restart"), ("at", DateTime.UtcNow.Ticks), ("context", context));
                    DailyJson.Write(journal, record);
                },
                stopped: stopped,
                report: report,
                prepare: prepare,
                token: stopCts.Token);
            record["state"] = "restarted";
            record["restartedPid"] = newGame.ProcessId;
            record["restartedStartTicks"] = newGame.StartTicks;
            DailyJson.Write(journal, record);
            // Also mark the restarted process's actor journal as used so a
            // second timeout during the same queue run cannot loop.
            if (host.ReadSnapshot(newGame) is { } snap && !string.IsNullOrEmpty(snap.InstanceId))
            {
                var nextContext = context.DeepClone().AsObject();
                nextContext["actor"]![0] = newGame.ProcessId;
                nextContext["actor"]![1] = newGame.StartTicks;
                nextContext["actor"]![2] = snap.InstanceId;
                DailyJson.Write(Journal(root, nextContext), O(("used", true), ("state", "restarted"), ("mode", "game_restart"), ("at", DateTime.UtcNow.Ticks), ("context", nextContext)));
            }
            return true;
        }
        catch (OperationCanceledException) when (stopped() || stopCts.IsCancellationRequested)
        {
            record["state"] = "stopped";
            DailyJson.Write(journal, record);
            throw new StageHostException("stopped", "已停止网络恢复，原进度已保留。");
        }
        catch (Exception error)
        {
            record["state"] = "paused";
            record["error"] = error.ToString();
            DailyJson.Write(journal, record);
            if (error is StageHostException) throw;
            throw Failure(error.Message);
        }
        finally
        {
            Permit(null);
            stopCts.Cancel();
            try { await watcher; } catch { }
        }
    }
}
