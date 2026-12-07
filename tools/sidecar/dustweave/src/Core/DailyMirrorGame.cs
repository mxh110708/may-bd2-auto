using System.Text.Json;
using System.Text.Json.Nodes;
using Dustweave.Accounts;
using static Dustweave.DailyData;
namespace Dustweave;

public static class DailyMirrorGame
{
    // Windows can still enumerate the terminated process briefly after its
    // handle signals exit. Wait for that exact generation to disappear, never
    // mistake it for an account change or launch alongside a replacement.
    public static async Task WaitForRestartAsync(GameInstance previous, string account, Func<GameInstance?> find,
        Func<string> currentAccount, CancellationToken token, Func<TimeSpan, CancellationToken, Task>? delay = null)
    {
        delay ??= Task.Delay;
        for (int attempt = 0; attempt < 100; attempt++)
        {
            token.ThrowIfCancellationRequested();
            GameInstance? active;
            try { active = find(); }
            catch (Exception error) when (error is System.ComponentModel.Win32Exception or ArgumentException)
            {
                // Enumeration and QUERY_LIMITED_INFORMATION can race with
                // process teardown. An unreadable observation is not absence.
                await delay(TimeSpan.FromMilliseconds(100), token);
                continue;
            }
            var current = currentAccount();
            if (active != null && active != previous) throw new InvalidOperationException("mirror.timer.process_changed");
            if (current.Length > 0 && current != account) throw new InvalidOperationException("mirror.timer.account_changed");
            if (active == null && current == account) return;
            await delay(TimeSpan.FromMilliseconds(100), token);
        }
        throw new TimeoutException("Mirror restart is waiting for the original process to disappear and account identity to be available");
    }
    public static string Executable() => GameLauncher.ResolveExecutable();
    public static GameInstance Launch(string executable)
    {
        GameLauncher.ValidateLaunchContext(executable);
        return DailyConnectionAccess.Describe(GameLauncher.LaunchDirect(executable));
    }
    // The same restricted Touch to Start permit as talent practice. Never calls
    // SDK sign-in, restores a slot, dismisses an unknown dialog, or retries login.
    public static async Task EnterAsync(string root, string account, GameInstance game, JsonObject? previous, CancellationToken token)
    {
        DailySandbox.RequireBoundAccount(account);
        using var control = new DailyControlOwner(root); control.Acquire();
        var mailbox = new DailyPipeMailbox(root, game);
        string owner = "";
        void Permit(StartupPermit? value)
        {
            var bytes = mailbox.Read("daily", "startup-permit.json");
            var active = bytes == null ? null : JsonSerializer.Deserialize<StartupPermit>(bytes, DailyJson.Options);
            if (value != null)
            {
                token.ThrowIfCancellationRequested();
                if (active is { Owner.Length: > 0 } && active.Owner != owner && active.ExpiresUtcTicks > DateTime.UtcNow.Ticks)
                    throw new InvalidOperationException("Startup is owned by another operation");
                owner = value.Owner;
                mailbox.Write("daily", "startup-permit.json", JsonSerializer.SerializeToUtf8Bytes(value, DailyJson.Options));
            }
            else if (owner.Length > 0 && active?.Owner == owner)
                mailbox.Write("daily", "startup-permit.json", JsonSerializer.SerializeToUtf8Bytes(new StartupPermit(), DailyJson.Options));
        }
        var identity = previous ?? O(("actor", new JsonArray(game.ProcessId, game.StartTicks, "", account, "")), ("server", ""), ("cycle", ""));
        await DailyPracticeRestart.EnterAsync(identity, new DailyGameHost(root), game, _ => mailbox.Acquire("daily"), Permit, token);
    }
}
