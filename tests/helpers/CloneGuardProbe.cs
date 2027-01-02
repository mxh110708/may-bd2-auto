// Compile alongside the production guard. Session reads and logoff are always fake.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using MayBD2;

class CloneGuardProbe
{
    static string key;
    static uint? child;
    static long time = 98765432101234567L;
    static int calls;
    static bool readable = true, allow = true, software = true;

    static CloneGuard Guard()
    {
        return new CloneGuard(key,
            () => { if (!readable) throw new InvalidOperationException(); return child; },
            id => time,
            id => { Assert(id == 42); calls++; return allow; },
            () => software);
    }

    static void Assert(bool success)
    {
        if (!success) throw new Exception("Protocol check failed");
    }

    static void Blocked(Action action)
    {
        try { action(); }
        catch (InvalidOperationException) { return; }
        catch (WaitHandleCannotBeOpenedException) { return; }
        throw new Exception("Expected refusal");
    }

    static void Empty()
    {
        Assert(!CloneGuard.Present(key) && !CloneGuard.Present(key + ".BD2"));
    }

    static CloneGuard SignedIn()
    {
        child = null;
        time = 98765432101234567L;
        var guard = Guard();
        guard.Reserve(null);
        var ticket = guard.Arm();
        child = 42;
        Assert(guard.Confirm(ticket));
        Assert(!guard.Confirm(ticket) && guard.Verify(true));
        return guard;
    }

    static void Test()
    {
        Assert(CloneGuard.DecodeChild(false, 1168, 42, 1) == null);
        Assert(CloneGuard.DecodeChild(true, 0, uint.MaxValue, 1) == null);
        Blocked(() => CloneGuard.DecodeChild(false, 5, 42, 1));
        Blocked(() => CloneGuard.DecodeChild(false, 0, uint.MaxValue, 1));
        Blocked(() => CloneGuard.DecodeChild(true, 0, 1, 1));
        Blocked(() => CloneGuard.DecodeChild(true, 0, 0, 1));
        const long original = 98765432101234567L;
        IntPtr buf = Marshal.AllocHGlobal(216);
        try
        {
            Marshal.WriteInt32(buf, 4, 42);
            Marshal.WriteInt64(buf, 200, original);
            Assert(CloneGuard.DecodeInfo(42, buf, 216) == original);
            Blocked(() => CloneGuard.DecodeInfo(43, buf, 216));
            Blocked(() => CloneGuard.DecodeInfo(42, buf, 215));
            Blocked(() => CloneGuard.DecodeInfo(42, IntPtr.Zero, 216));
            Marshal.WriteInt64(buf, 200, 0);
            Blocked(() => CloneGuard.DecodeInfo(42, buf, 216));
        }
        finally { Marshal.FreeHGlobal(buf); }

        using (var marker = new Mutex(false, key + ".BD2")) Blocked(() => Guard().Reserve(null));
        Empty();
        using (var other = new EventWaitHandle(false, EventResetMode.ManualReset, key))
            Blocked(() => Guard().Reserve(null));
        Empty();
        using (var other = new Mutex(false, key + ".AP")) Blocked(() => Guard().Reserve(null));
        using (var legacy = new Mutex(false, key + ".legacy")) Blocked(() => Guard().Reserve(key + ".legacy"));
        Empty();
        child = 42;
        Blocked(() => Guard().Reserve(null));
        Empty();
        child = null;
        var guard = Guard();
        guard.Reserve(null);
        child = 42;
        Blocked(() => guard.Arm());
        Empty();
        child = null;
        guard = Guard();
        guard.Reserve(null);
        software = false;
        Blocked(() => guard.Arm());
        software = true;
        Empty();
        guard = Guard();
        guard.Reserve(null);
        using (var marker = new Mutex(false, key + ".AP"))
            Blocked(() => guard.Arm());
        Empty();
        guard = Guard();
        guard.Reserve(null);
        object first = guard.Arm();
        guard.CancelAttempt();
        object next = guard.Arm();
        child = 42;
        Assert(!guard.Confirm(first));
        guard.Disconnected(first);
        Assert(!guard.Confirmed && guard.Confirm(next));
        guard.Disconnected(next);
        Assert(!guard.Verify(true) && guard.Verify(false));
        Assert(!CloneGuard.Present(key + ".BD2.Live." + guard.Token));
        Assert(!guard.Confirm(next));
        guard.Dispose();
        Assert(!guard.SignOut());
        Empty();
        child = null;
        guard = Guard();
        guard.Reserve(null);
        first = guard.Arm();
        guard.ExpireUnconfirmed();
        Empty();
        child = 42;
        Assert(!guard.Confirm(first) && !guard.SignOut());
        child = null;
        guard = Guard();
        guard.Reserve(null);
        first = guard.Arm();
        Assert(!guard.Confirm(first) && !guard.SignOut());
        guard = Guard();
        guard.Reserve(null);
        first = guard.Arm();
        child = 42;
        Assert(!guard.SignOut() && !guard.Confirm(first));
        Empty();
        guard = SignedIn();
        time++;
        Assert(!guard.SignOut());
        Empty();
        guard = SignedIn();
        child = 43;
        Assert(!guard.SignOut());
        guard = SignedIn();
        readable = false;
        Assert(!guard.SignOut());
        readable = true;
        guard = SignedIn();
        using (var other = new Mutex(false, key + ".AP")) Assert(!guard.SignOut());
        guard = SignedIn();
        child = null;
        Assert(!guard.Verify(false) && !guard.SignOut());
        Assert(calls == 0);
        guard = SignedIn();
        guard.ExpireUnconfirmed();
        Assert(guard.Verify(true));
        guard.Suspend();
        Assert(guard.SignOut() && !guard.SignOut() && calls == 1);
        Empty();
        // Logoff is asynchronous; the old session still blocks a new attempt.
        Blocked(() => Guard().Reserve(null));
        guard = SignedIn();
        allow = false;
        Assert(!guard.SignOut() && !guard.SignOut() && calls == 2);
        Empty();
        Console.WriteLine("OK");
    }

    public static int Main(string[] args)
    {
        key = args[0];
        Guid suffix;
        if (!key.StartsWith(@"Global\MayAuto.Test.") ||
            !Guid.TryParseExact(key.Substring(key.LastIndexOf('.') + 1), "N", out suffix)) return 2;
        if (args[1] == "receive")
        {
            using (var viewer = SignedIn())
            {
                string dir = Path.GetDirectoryName(typeof(CloneGuardProbe).Assembly.Location);
                string file = Path.Combine(dir, "request-" + viewer.Token + ".txt");
                string nonce;
                foreach (string text in new [] {
                    "end", "cancel", "move bad 0", "end " + viewer.Token + " 1",
                    "move " + viewer.Token + " " + long.MaxValue })
                {
                    File.WriteAllText(file, text);
                    Assert(viewer.TakeRequest(dir, out nonce) == null && calls == 0);
                }
                Console.WriteLine(viewer.Token);
                DateTime until = DateTime.UtcNow.AddSeconds(10);
                while (DateTime.UtcNow < until)
                {
                    string command = viewer.TakeRequest(dir, out nonce);
                    if (command == null) { Thread.Sleep(20); continue; }
                    Assert(command == args[2] && viewer.SignOut() && !viewer.SignOut() && calls == 1);
                    File.WriteAllText(Path.Combine(dir, "ack-" + nonce + ".txt"), "ok");
                    Empty();
                    return 0;
                }
                return 4;
            }
        }
        if (args[1] == "test")
        {
            try { Test(); return 0; }
            catch (Exception exc)
            {
                Console.Error.WriteLine(exc.GetType().Name + ": " + exc.Message);
                Console.Error.WriteLine(exc.StackTrace);
                return 3;
            }
        }
        using (var guard = Guard())
        {
            if (args[1] == "race") { Console.WriteLine("ready"); Console.ReadLine(); }
            try { guard.Reserve(null); }
            catch (InvalidOperationException ex)
            {
                Console.WriteLine(ex.Message == CloneGuard.Peer ? "AP" : "busy");
                return 0;
            }
            Console.WriteLine("BD2");
            Console.ReadLine();
        }
        return 0;
    }
}
