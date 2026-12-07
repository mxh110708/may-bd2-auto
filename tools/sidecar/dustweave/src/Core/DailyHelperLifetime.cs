using System.Diagnostics;
namespace Dustweave;

/// <summary>Bounds a helper we launched and keeps stop/account checks live while it works.</summary>
public static class DailyHelperLifetime
{
    // WinExe grandchildren do not reliably inherit the outer helper's pipes.
    // Own both pipes explicitly so a preparation failure keeps its real cause.
    public static async Task RunPreparationAsync(ProcessStartInfo start, string step, Action<string> report,
        CancellationToken cancellation = default, TimeSpan? timeout = null)
    {
        cancellation.ThrowIfCancellationRequested();
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.WindowStyle = ProcessWindowStyle.Hidden;
        start.RedirectStandardOutput = start.RedirectStandardError = true;
        using var process = Process.Start(start) ?? throw new IOException("Cannot start preparation helper");
        DailyHelperFailure? failure = null;
        var errorTail = new System.Text.StringBuilder();
        var outputGate = new object();
        async Task Drain(StreamReader reader, bool error)
        {
            while (await reader.ReadLineAsync().ConfigureAwait(false) is { } line)
            {
                lock (outputGate)
                {
                    if (DailyHelperFailure.Read(line) is { } structured) failure = structured;
                    if (error)
                    {
                        errorTail.AppendLine(line);
                        if (errorTail.Length > 4096) errorTail.Remove(0, errorTail.Length - 4096);
                    }
                    report(line);
                }
            }
        }
        var drains = Task.WhenAll(Drain(process.StandardOutput, false), Drain(process.StandardError, true));
        int exitCode;
        try
        {
            exitCode = await WaitAsync(process, () => { cancellation.ThrowIfCancellationRequested(); return Task.CompletedTask; },
                timeout ?? TimeSpan.FromSeconds(120)).ConfigureAwait(false);
        }
        finally { await drains.WaitAsync(TimeSpan.FromSeconds(5)).ConfigureAwait(false); }
        if (exitCode == 0) return;
        if (failure != null) throw failure.ToException();
        throw new IOException("Connection preparation failed: " + step +
            (errorTail.Length == 0 ? " (exit " + exitCode + ")" : Environment.NewLine + errorTail.ToString().Trim()));
    }

    public static async Task<int> WaitAsync(Process helper, Func<Task> checkpoint, TimeSpan timeout)
    {
        var clock = Stopwatch.StartNew();
        var exited = helper.WaitForExitAsync();
        try
        {
            while (!helper.HasExited)
            {
                await checkpoint().ConfigureAwait(false);
                if (clock.Elapsed >= timeout)
                    throw new TimeoutException("连接助手准备超过时限；本次助手已停止，未启动自动操作。");
                await Task.WhenAny(exited, Task.Delay(100)).ConfigureAwait(false);
            }
            // Stop or an account switch at the exit boundary must not start automation.
            await checkpoint().ConfigureAwait(false);
            return helper.ExitCode;
        }
        finally
        {
            if (!helper.HasExited)
            {
                try
                {
                    helper.Kill(entireProcessTree: true);
                    await helper.WaitForExitAsync().WaitAsync(TimeSpan.FromSeconds(5)).ConfigureAwait(false);
                }
                catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception or TimeoutException) { }
            }
        }
    }
}
