extern alias liveUtility;

using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Nodes;
using Dustweave;
using Dustweave.LastNight;
using Dustweave.LastNight.Native;
using LiveEntry = liveUtility::Dustweave.Connection.LiveEntry;

namespace MayBD2Sidecar;

internal sealed class SidecarLastNightSession : ILastNightSaveSession, IDisposable
{
    private const string Reading = "lastnight.configuration";
    private readonly IDisposable lease;
    private readonly DailyCommandDriver driver;
    private readonly DailyManagedBusiness business;
    private readonly DailyWorkflow workflow;
    private readonly string server;

    private SidecarLastNightSession(IDisposable lease, DailyCommandDriver driver, DailyManagedBusiness business,
        DailyWorkflow workflow, string account, string server)
    {
        this.lease = lease;
        this.driver = driver;
        this.business = business;
        this.workflow = workflow;
        this.server = server;
        Account = account;
    }

    public string Account { get; }

    public static async Task<SidecarLastNightSession> OpenAsync(string root, Action<string> report,
        CancellationToken token, LastNightInputs? expected = null)
    {
        var lease = DailyToolControl.Acquire(root);
        DailyCommandDriver? driver = null;
        DailyManagedBusiness? business = null;
        try
        {
            var host = new DailyGameHost(root);
            using var accounts = new AccountSessions(host);
            await CurrentGameObservation.ConnectAsync(accounts, host, report, token);
            var identity = host.ReadSnapshot() ?? throw new IOException("无法读取当前游戏账号。");
            string account = identity.AccountKey;
            string? initialServer = identity.Guild?.ServerKey;
            if (!DailyProfiles.ValidKey(account) || !DailyProfiles.ValidKey(identity.PlayerKey))
                throw new IOException("无法识别当前游戏账号或角色。");
            var game = host.Find() ?? throw new IOException("游戏已退出，请重新连接。");
            if (game.ProcessId != identity.ProcessId || game.StartTicks != identity.ProcessStartTicks ||
                (expected is not null && (expected.Account != account || expected.Player != identity.PlayerKey ||
                    initialServer is { Length: > 0 } && expected.Server != initialServer)))
                throw new IOException("lastnight.account_changed");

            await DailySuite.ActivateAsync(host, root, "daily", report, token);
            await LiveEntry.RunAsync(["ready"], configureConsole: false,
                invokeUtility: args => LiveEntry.RunAsync(args, configureConsole: false, cancellation: token),
                evidenceSpec: "lastnight-evidence-spec.json", cancellation: token);

            bool Stopped() => token.IsCancellationRequested;
            Task Delay(TimeSpan duration) => Task.Delay(duration, token);
            var observation = DailyStageObservation.Attach(root, account, Stopped);
            var observed = await observation.ReadFrameAsync();
            string server = DailyData.S(observed.Context["server"]);
            if (observed.Daily is not { } current || current.ProcessId != game.ProcessId ||
                current.ProcessStartTicks != game.StartTicks || current.PlayerKey != identity.PlayerKey ||
                initialServer is { Length: > 0 } && initialServer != server ||
                expected is not null && expected.Server != server)
                throw new IOException("lastnight.account_changed");

            var mailbox = new DailyPipeMailbox(root, game);
            if (mailbox.Read("live", "command.json") is not null)
                throw new IOException("上一条游戏指令仍在处理，请稍后重试。");
            var commandDriver = new DailyCommandDriver(root, mailbox, observation.ReadFrameAsync, Stopped, delay: Delay);
            driver = commandDriver;
            driver.Bind(observed.Context);
            driver.Acquire("live");
            token.ThrowIfCancellationRequested();
            mailbox.Delete("live", "pause");
            var navigation = new DailyStageNavigation(observation.ReadFrameAsync, Stopped, delay: Delay);
            business = new DailyManagedBusiness(root, driver, [], Stopped);
            Task<JsonObject> Relay(string operation, string? _, JsonObject? args) => operation switch
            {
                "home_recovery" => commandDriver.HomeRecoveryAsync(DailyData.S(args?["kind"])),
                "navigation_step" => commandDriver.NavigationAsync(args!["action"]!.AsObject()),
                _ => throw new InvalidOperationException($"不支持的导航操作 {operation}。")
            };
            var workflow = new DailyWorkflow(root, AppContext.BaseDirectory, observed.Context,
                driver, business, navigation, [], Stopped, Relay, report);
            return new(lease, driver, business, workflow, account, server);
        }
        catch
        {
            DisposeResources(lease, driver, business);
            throw;
        }
    }

    public async Task<LastNightCapturedAccount> ReadCaptureAsync(CancellationToken token) =>
        (await CaptureAsync(token)).Capture;

    public async Task<LastNightGameState> ReadAsync(CancellationToken token) =>
        (await ReadCaptureAsync(token)).State;

    public async Task SaveIfCurrentAsync(string operation, LastNightGameState expected, LastNightPlan target,
        CancellationToken token)
    {
        try
        {
            var (view, capture) = await CaptureAsync(token);
            var actual = capture.State;
            if (!expected.Inputs.SameActor(actual.Inputs))
                throw new IOException("lastnight.account_changed");
            if (!expected.Inputs.SameResources(actual.Inputs))
                throw new IOException("lastnight.recalculate");
            if (actual.SaveInFlight || expected.Plan.WithoutMainOptions().Fingerprint != actual.Plan.WithoutMainOptions().Fingerprint)
                throw new IOException("lastnight.deck_changed");

            var targetJson = LastNightConfigurationCodec.ToNativeJson(
                LastNightConfigurationCodec.Encode(actual.Inputs, target));
            var request = CreateSaveRequest(actual.Inputs, target, view, targetJson);
            string surface = await LastNightNavigation.PrepareAsync(workflow, token);
            var saved = await SubmitAsync(surface, "lastnight_save", "saved", token, LastNightTransfer.Encode(request),
                operation, request.MainOptions is { Length: > 0 } ? 1 : 0);
            var after = LastNightInventory.Build(saved, server).State;
            if (!after.Inputs.SameActor(actual.Inputs) ||
                after.Plan.WithoutMainOptions().Fingerprint != target.WithoutMainOptions().Fingerprint)
                throw new IOException("lastnight.readback_changed");
        }
        catch (Exception error) when (error is DailyStepException or StageHostException or InvalidDataException)
        {
            token.ThrowIfCancellationRequested();
            throw new IOException(error.Message, error);
        }
    }

    internal static LastNightNativeSaveRequest CreateSaveRequest(LastNightInputs inputs,
        LastNightPlan target, LastNightNativeView view, string targetJson) => new()
    {
        ModeKey = view.ModeKey,
        InventoryKey = view.InventoryKey,
        RulesKey = view.RulesKey,
        TargetJson = targetJson,
        MainOptions = LastNightSave.BuildMainOptionChanges(inputs, target)
            .Select(change => new LastNightNativeMainOptionSwitch
            {
                Equipment = change.Equipment,
                GroupId = change.GroupId,
                FromOptionId = change.FromOptionId,
                ToOptionId = change.ToOptionId
            }).ToArray()
    };

    private async Task<(LastNightNativeView View, LastNightCapturedAccount Capture)> CaptureAsync(CancellationToken token)
    {
        try
        {
            string surface = await LastNightNavigation.PrepareAsync(workflow, token);
            var view = await SubmitAsync(surface, "lastnight_read", "ready", token);
            return (view, LastNightInventory.Build(view, server));
        }
        catch (Exception error) when (error is DailyStepException or StageHostException or InvalidDataException)
        {
            token.ThrowIfCancellationRequested();
            throw new IOException(error.Message, error);
        }
    }

    internal static async Task<long> DispatchWhenIdleAsync(Func<Task<LastNightNativeView>> waitForIdle,
        Func<Task> dispatch, Func<CancellationToken, Task> retryDelay, CancellationToken token)
    {
        for (int attempt = 0; ; attempt++)
        {
            token.ThrowIfCancellationRequested();
            var before = await waitForIdle();
            try
            {
                await dispatch();
                return before.Revision;
            }
            catch (DailyStepException error) when (
                error.DefinitelyNotDispatched && error.RejectionCode == "lastnight.network_busy")
            {
                if (attempt >= 15)
                    throw new IOException("游戏网络繁忙，请稍后重试末日配装。", error);
                await retryDelay(token);
            }
        }
    }

    private async Task<LastNightNativeView> SubmitAsync(string surface, string kind, string success,
        CancellationToken token, long[]? items = null, string reason = "末日配装", int value = 0)
    {
        long revision;
        using (var idle = CancellationTokenSource.CreateLinkedTokenSource(token))
        {
            idle.CancelAfter(TimeSpan.FromSeconds(15));
            try
            {
                revision = await DispatchWhenIdleAsync(
                    () => WaitForViewAsync(view => !view.NetworkBusy && view.Status is not ("reading" or "saving"), idle.Token),
                    () => driver.SubmitAsync(new JsonObject
                    {
                        ["ui"] = surface,
                        ["operation"] = kind,
                        ["value"] = value,
                        ["items"] = JsonSerializer.SerializeToNode(items ?? []),
                        ["reason"] = reason
                    }),
                    ct => Task.Delay(250, ct), idle.Token);
            }
            catch (OperationCanceledException error) when (!token.IsCancellationRequested)
            {
                throw new IOException("游戏网络繁忙，请稍后重试末日配装。", error);
            }
        }

        var result = await WaitForViewAsync(view => view.Revision > revision &&
            view.Status is "ready" or "saved" or "failed" or "uncertain", token);
        if (result.Status != success)
            throw new IOException(string.IsNullOrEmpty(result.Error) ? "lastnight.read_again" : result.Error);
        return result;
    }

    private async Task<LastNightNativeView> WaitForViewAsync(Func<LastNightNativeView, bool> accept,
        CancellationToken token)
    {
        var timeout = Stopwatch.StartNew();
        do
        {
            token.ThrowIfCancellationRequested();
            var evidence = await workflow.Evidence(Reading);
            var view = DailyEvidence.Reading(evidence, Reading, "$self")?
                .Deserialize<LastNightNativeView>(DailyJson.Options);
            if (view is not null)
            {
                var actor = workflow.Context["actor"]!.AsArray();
                if (view.Status != "idle" && (view.Account != Account || view.Player != DailyData.S(actor[4]) ||
                    view.Instance != DailyData.S(actor[2]) || view.ProcessId != DailyData.I(actor[0]) ||
                    view.ProcessStartTicks != DailyData.N(actor[1])))
                    throw new IOException("lastnight.account_changed");
                if (accept(view))
                    return view;
            }
            await Task.Delay(200, token);
        }
        while (timeout.Elapsed < TimeSpan.FromSeconds(85));
        throw new TimeoutException("末日配装数据尚未返回，请稍后重试。");
    }

    public void Dispose() => DisposeResources(lease, driver, business);

    private static void DisposeResources(IDisposable lease, DailyCommandDriver? driver, DailyManagedBusiness? business)
    {
        try { business?.Dispose(); }
        finally
        {
            try { driver?.Dispose(); }
            finally { lease.Dispose(); }
        }
    }
}
