extern alias liveUtility;

using System.Text.Json.Nodes;
using Dustweave;
using LiveEntry = liveUtility::Dustweave.Connection.LiveEntry;

namespace MayBD2Sidecar;

internal sealed class SidecarPracticeSession(
    IDisposable lease, DailyCommandDriver driver, DailyManagedBusiness business, DailyWorkflow workflow,
    DailyTalentPractice field, DailyBargainTraining bargain, Action<Action<DailyBargainProgress>> setProgress,
    string account, string player) : TalentPracticeController.IPracticeSession
{
    public string Account => account;
    public string Player => player;

    public static async Task<TalentPracticeController.IPracticeSession> OpenAsync(string ipcRoot, Func<bool> stopRequested,
        Action<string> report, CancellationToken token)
    {
        var lease = DailyToolControl.Acquire(ipcRoot);
        DailyCommandDriver? driver = null;
        DailyManagedBusiness? business = null;
        try
        {
            var host = new DailyGameHost(ipcRoot);
            using var accounts = new AccountSessions(host);
            await CurrentGameObservation.ConnectAsync(accounts, host, report, token);
            var game = host.Find() ?? throw new IOException("游戏已退出，请重新连接。");
            var identity = host.ReadSnapshot(game) ?? throw new IOException("无法读取当前游戏账号。");
            if (!DailyProfiles.ValidKey(identity.AccountKey) || !DailyProfiles.ValidKey(identity.PlayerKey))
                throw new IOException("无法识别当前游戏账号或角色。");

            await DailySuite.ActivateAsync(host, ipcRoot, "daily", report, token);
            await LiveEntry.RunAsync(["ready"], configureConsole: false,
                invokeUtility: args => LiveEntry.RunAsync(args, configureConsole: false, cancellation: token),
                evidenceSpec: "talent-practice-evidence-spec.json", cancellation: token);

            DailyTalentPractice? field = null;
            DailyBargainTraining? bargain = null;
            // The trainers stop admitting new uses immediately. The workflow
            // remains available to read receipts and close any owned preview.
            bool StopWorkflow() => stopRequested() && field?.Settling != true && bargain?.Settling != true;
            var observation = DailyStageObservation.Attach(ipcRoot, identity.AccountKey, StopWorkflow);
            var observed = await observation.ReadFrameAsync();
            if (observed.Daily is not { } current || current.ProcessId != game.ProcessId ||
                current.ProcessStartTicks != game.StartTicks || current.AccountKey != identity.AccountKey ||
                current.PlayerKey != identity.PlayerKey)
                throw new IOException("游戏进程、账号或角色已变化，请重新连接。");

            token.ThrowIfCancellationRequested();
            var mailbox = new DailyPipeMailbox(ipcRoot, game);
            if (mailbox.Read("live", "command.json") is not null)
                throw new IOException("上一条游戏指令仍在处理，请稍后重试。");
            var commandDriver = new DailyCommandDriver(ipcRoot, mailbox, observation.ReadFrameAsync, StopWorkflow);
            driver = commandDriver;
            driver.Bind(observed.Context);
            driver.Acquire("live");
            token.ThrowIfCancellationRequested();
            mailbox.Delete("live", "pause");

            DailyBusinessProof[] proofs = [DailyTalentPracticeProof.Definition, DailyBargainProof.Definition];
            business = new DailyManagedBusiness(ipcRoot, driver, proofs, StopWorkflow);
            var navigation = new DailyStageNavigation(observation.ReadFrameAsync, StopWorkflow);
            Task<JsonObject> Relay(string operation, string? _, JsonObject? args) => operation switch
            {
                "home_recovery" => commandDriver.HomeRecoveryAsync(DailyData.S(args?["kind"])),
                "navigation_step" => commandDriver.NavigationAsync(args!["action"]!.AsObject()),
                _ => throw new InvalidOperationException($"不支持的导航操作 {operation}。")
            };
            var workflow = new DailyWorkflow(ipcRoot, AppContext.BaseDirectory, observed.Context,
                driver, business, navigation, proofs, StopWorkflow, Relay, report);
            Action<DailyBargainProgress> callback = _ => { };
            field = new(workflow, stopRequested, report, value => callback(value));
            bargain = new(workflow, stopRequested, report, value => callback(value));
            return new SidecarPracticeSession(lease, driver, business, workflow, field, bargain,
                value => callback = value, identity.AccountKey,
                string.IsNullOrWhiteSpace(identity.PlayerName) ? identity.PlayerKey : identity.PlayerName);
        }
        catch
        {
            DisposeResources(lease, driver, business);
            throw;
        }
    }

    public Task<DailyPracticeSnapshot> ReadAsync() => DailyTalentPractice.ReadSnapshot(workflow);

    public Task<string> RunMerchantAsync(DailyBargainCharacter character, DailyPracticeAchievement? goal,
        Action<DailyBargainProgress> progress)
    {
        setProgress(progress);
        return bargain.Run(character, goal);
    }

    public Task<string> RunFieldAsync(DailyBargainCharacter character, DailyPracticeAchievement? goal, bool reset,
        Action<DailyBargainProgress> progress)
    {
        setProgress(progress);
        return field.RunRound(character, goal, reset);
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
