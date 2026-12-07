using System.Diagnostics;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;

namespace Dustweave;

/// <summary>
/// Separate OS process, no game IPC, dispatcher, account lock or file IO in the
/// deadline loop. Holds exact process handles to exclude PID reuse. Only the
/// scheduling UI creates this private, random, current-user shared memory.
/// </summary>
public sealed class DailyMirrorDeadline : IDisposable
{
    public const string Switch = "--mirror-deadline";
    const int Size = 128;
    readonly MemoryMappedFile memory;
    readonly MemoryMappedViewAccessor view;
    Process? guardian;
    int revision;
    public string Name { get; }
    // Layout: sequence 0, pid 4, process ticks 8, acknowledged 16,
    // absolute deadline 24, monotonic deadline 32, request 40 (1 restart, 2 final),
    // close state 44 (0 active, 1 closing, 2 closed, 3 failed), reason 48,
    // ready 52, release 56. No shared strings or filesystem reads.
    public DailyMirrorDeadline()
    {
        Name = "Local\\Dustweave.Mirror." + Guid.NewGuid().ToString("N");
        memory = MemoryMappedFile.CreateNew(Name, Size);
        view = memory.CreateViewAccessor();
    }
    public void Start(string executable)
    {
        using var owner = Process.GetCurrentProcess();
        var start = new ProcessStartInfo(executable) { UseShellExecute = false, CreateNoWindow = true, WindowStyle = ProcessWindowStyle.Hidden };
        start.ArgumentList.Add(Switch); start.ArgumentList.Add(Name);
        start.ArgumentList.Add(owner.Id.ToString()); start.ArgumentList.Add(owner.StartTime.ToUniversalTime().Ticks.ToString());
        guardian = Process.Start(start) ?? throw new IOException("Deadline monitor did not start");
        var watch = Stopwatch.StartNew();
        while (view.ReadInt32(52) != 1)
        {
            if (guardian.HasExited || watch.Elapsed > TimeSpan.FromSeconds(10)) throw new IOException("Deadline monitor is unavailable");
            Thread.Sleep(20);
        }
    }
    public bool Alive => guardian is { HasExited: false };
    public int State => view.ReadInt32(44);
    public bool DeadlineReached => view.ReadInt32(48) == 1;
    public bool FinalRequested => view.ReadInt32(40) == 2 || DeadlineReached;
    public void Arm(DateTimeOffset? absolute, TimeSpan? duration)
    {
        view.Write(24, absolute?.UtcTicks ?? 0L);
        view.Write(32, duration == null ? 0L : checked(Environment.TickCount64 + (long)duration.Value.TotalMilliseconds));
    }
    public async Task PinAsync(GameInstance game, CancellationToken token)
    {
        if (!Alive) throw new IOException("Deadline monitor stopped");
        int next = checked(revision + 2);
        view.Write(0, next - 1); view.Write(4, game.ProcessId); view.Write(8, game.StartTicks); view.Write(0, next); revision = next;
        var elapsed = Stopwatch.StartNew();
        while (view.ReadInt32(16) != next)
        {
            token.ThrowIfCancellationRequested();
            if (!Alive || elapsed.Elapsed > TimeSpan.FromSeconds(5)) throw new IOException("Deadline monitor could not bind the game");
            await Task.Delay(20, token);
        }
        if (State == 3) throw new IOException("Deadline monitor could not open the game process");
    }
    public void Close(bool final = true) { view.Write(44, 0); view.Write(40, final ? 2 : 1); }
    public async Task WaitClosedAsync(CancellationToken token)
    {
        while (State < 2) { if (!Alive) throw new IOException("Deadline monitor stopped before closing the game"); await Task.Delay(100, token); }
        if (State == 3) throw new IOException("Windows could not close the bound game process");
    }
    public void ContinueAfterRestart()
    {
        if (FinalRequested) throw new OperationCanceledException();
        view.Write(40, 0); view.Write(44, 0);
    }
    public void Dispose()
    {
        // Never cancel a pending shutdown when a caller fails or exits.
        if (State >= 2 || revision == 0) view.Write(56, 1);
        guardian?.Dispose(); view.Dispose(); memory.Dispose();
    }
    static Process? Open(int pid, long ticks)
    {
        try
        {
            var p = Process.GetProcessById(pid);
            _ = p.Handle; // Hold the original kernel object, not just the PID.
            if (!p.HasExited && p.StartTime.ToUniversalTime().Ticks == ticks) return p;
            p.Dispose();
        }
        catch (Exception e) when (e is ArgumentException or InvalidOperationException or System.ComponentModel.Win32Exception) { }
        return null;
    }
    [DllImport("user32.dll", SetLastError = true)] static extern bool PostMessage(IntPtr hWnd, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint flags);
    public static int Run(string name, int ownerPid, long ownerTicks, int graceMilliseconds = 60000)
    {
        using var memory = MemoryMappedFile.OpenExisting(name);
        using var v = memory.CreateViewAccessor();
        using var owner = Open(ownerPid, ownerTicks);
        Process? game = null; int bound = 0; long closingSince = 0; bool final = false;
        SetThreadExecutionState(0x80000001); // Keep the system awake; allow the display to turn off.
        v.Write(52, 1);
        try
        {
            while (true)
            {
                long utc = v.ReadInt64(24), mono = v.ReadInt64(32);
                if (utc > 0 && DateTime.UtcNow.Ticks >= utc || mono > 0 && Environment.TickCount64 >= mono)
                { final = true; v.Write(48, 1); }
                if (owner == null || owner.HasExited || v.ReadInt32(40) == 2) final = true;
                int seq = v.ReadInt32(0);
                if (seq > 0 && seq % 2 == 0 && seq != bound)
                {
                    int pid = v.ReadInt32(4); long ticks = v.ReadInt64(8);
                    if (v.ReadInt32(0) == seq)
                    {
                        // Replacement is allowed only after the previous exact process exited.
                        if (game is { HasExited: false }) { v.Write(44, 3); final = true; }
                        else
                        {
                            game?.Dispose(); game = Open(pid, ticks); bound = seq; closingSince = 0;
                            v.Write(44, game == null ? 3 : 0); v.Write(16, seq);
                        }
                    }
                }
                if (final || v.ReadInt32(40) == 1)
                {
                    if (game == null || game.HasExited)
                    {
                        game?.Dispose(); game = null;
                        v.Write(44, 2);
                    }
                    else
                    {
                        if (closingSince == 0)
                        {
                            closingSince = Environment.TickCount64; v.Write(44, 1);
                            // Window enumeration is intentionally off the deadline loop.
                            var closingGame = game;
                            _ = Task.Run(() => { try { var hwnd = closingGame.MainWindowHandle; if (hwnd != IntPtr.Zero) PostMessage(hwnd, 0x0010, IntPtr.Zero, IntPtr.Zero); } catch { } });
                        }
                        if (Environment.TickCount64 - closingSince >= graceMilliseconds)
                        {
                            try { game.Kill(entireProcessTree: false); }
                            catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception) { v.Write(44, 3); }
                            if (game.HasExited)
                            {
                                game.Dispose(); game = null;
                                v.Write(44, 2);
                            }
                        }
                    }
                }
                else closingSince = 0;
                if ((owner == null || owner.HasExited || v.ReadInt32(56) == 1) && (game == null || game.HasExited)) return 0;
                Thread.Sleep(50);
            }
        }
        finally { SetThreadExecutionState(0x80000000); game?.Dispose(); }
    }
}
