using System.Diagnostics;
using Dustweave.Accounts;

namespace Dustweave;

// Retry observations only. Never put launching, switching, injection or game
// commands in this loop. Unknown scope is neither an absent nor an ordinary game.
public static class DailyProcessObservation
{
    public static Task<GameInstance?> FindAsync(IGameHost host, CancellationToken token,
        Action<string>? progress = null, string? root = null, bool waitForStart = false,
        TimeSpan? timeout = null, TimeSpan? interval = null) =>
        ReadAsync(host.Find, token, progress, root, timeout, interval,
            value => !waitForStart || value != null);

    internal static async Task<T> ReadAsync<T>(Func<T> read, CancellationToken token,
        Action<string>? progress = null, string? root = null, TimeSpan? timeout = null,
        TimeSpan? interval = null, Func<T, bool>? ready = null, string timeoutMessage = "connection.process_start_timeout")
    {
        var elapsed = Stopwatch.StartNew();
        TimeSpan limit = timeout ?? TimeSpan.FromSeconds(30), poll = interval ?? TimeSpan.FromMilliseconds(250);
        if (limit < TimeSpan.Zero || poll <= TimeSpan.Zero) throw new ArgumentOutOfRangeException(nameof(timeout));
        ProcessScopePendingException? pending = null;
        int attempts = 0;
        bool waiting = false;
        bool timedOut = false;
        void Record(string state)
        {
            if (root == null) return;
            try
            {
                DailyJson.Write(Path.Combine(root, "process-observation.json"), new {
                    atUtc = DateTimeOffset.UtcNow, state, attempts, elapsedMs = elapsed.ElapsedMilliseconds,
                    processId = pending?.ProcessId, reason = pending?.Reason, error = pending?.ToString()
                });
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException) { }
        }
        try
        {
            while (true)
            {
                token.ThrowIfCancellationRequested();
                attempts++;
                try
                {
                    T value = read();
                    token.ThrowIfCancellationRequested();
                    if (ready == null || ready(value)) { if (waiting) Record("ready"); return value; }
                    pending = null; // Fresh enumeration has no game, not an old scope failure.
                }
                catch (ProcessScopePendingException error) { pending = error; }
                if (!waiting)
                {
                    waiting = true;
                    progress?.Invoke("connection.process_waiting");
                    Record("waiting");
                }
                if (elapsed.Elapsed >= limit)
                {
                    timedOut = true; Record("timeout");
                    if (pending != null) throw pending;
                    throw new TimeoutException(timeoutMessage);
                }
                TimeSpan left = limit - elapsed.Elapsed;
                if (left > TimeSpan.Zero) await Task.Delay(left < poll ? left : poll, token);
            }
        }
        catch (OperationCanceledException) { if (waiting) Record("cancelled"); throw; }
        catch { if (waiting && !timedOut) Record("failed"); throw; }
    }
}
