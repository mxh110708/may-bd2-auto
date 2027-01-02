// Shared by CloneDesktop.exe and setup.ps1. No mutex is ever owned by a thread.
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;

namespace MayBD2
{
    public sealed class CloneGuard : IDisposable
    {
        public const string Shared = @"Global\MayAuto.DesktopClone.v1";
        public const string Legacy = @"Local\bd2-auto-clone-desktop";
        public const string Busy = "已有桌面分身或分身正在注销。请先结束原分身，等待 Windows 完成注销。";
        public const string Peer = "May AP Auto 正在使用桌面分身，请先在该程序中结束分身。";
        public const string Unknown = "无法确认桌面分身归属，已停止操作。请检查原分身及 Windows 登录状态。";
        public const string Hardware = "请先关闭 RDP 硬件编码。无法读取编码策略时不能启动分身。";

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        static extern SafeWaitHandle OpenMutexW(uint access, bool inherit, string name);
        [DllImport("kernel32.dll", EntryPoint = "SetLastError")]
        static extern void ClearError(uint value);
        [DllImport("wtsapi32.dll", SetLastError = true)]
        static extern bool WTSGetChildSessionId(out uint id);
        [DllImport("wtsapi32.dll", SetLastError = true, ExactSpelling = true)]
        static extern bool WTSQuerySessionInformationW(IntPtr server, uint id, int field,
                                                       out IntPtr buffer, out uint size);
        [DllImport("wtsapi32.dll")]
        static extern void WTSFreeMemory(IntPtr buffer);
        [DllImport("wtsapi32.dll", SetLastError = true)]
        static extern bool WTSLogoffSession(IntPtr server, uint id, bool wait);

        // WTSINFOW: eight DWORDs, WCHAR arrays of 32, 17 and 21, alignment, five LARGE_INTEGERs.
        [StructLayout(LayoutKind.Explicit, Size = 216)]
        internal struct Info
        {
            [FieldOffset(4)] public uint Session;
            [FieldOffset(200)] public long LogonTime;
        }

        internal static uint? DecodeChild(bool ok, int error, uint child, uint parent)
        {
            if (!ok && error == 1168 || ok && child == uint.MaxValue) return null;
            if (!ok || child == 0 || child == parent) throw new InvalidOperationException(Unknown);
            return child;
        }

        internal static uint? Current()
        {
            uint child;
            ClearError(0);
            bool ok = WTSGetChildSessionId(out child);
            int error = Marshal.GetLastWin32Error();
            return DecodeChild(ok, error, child, Parent);
        }

        static uint Parent
        {
            get { using (var p = Process.GetCurrentProcess()) return (uint)p.SessionId; }
        }

        internal static long DecodeInfo(uint id, IntPtr buffer, uint size)
        {
            if (buffer == IntPtr.Zero || size < Marshal.SizeOf(typeof(Info)))
                throw new InvalidOperationException(Unknown);
            var info = (Info)Marshal.PtrToStructure(buffer, typeof(Info));
            if (info.Session != id || info.LogonTime <= 0) throw new InvalidOperationException(Unknown);
            return info.LogonTime;
        }

        internal static long ReadLogon(uint id)
        {
            IntPtr buffer;
            uint size;
            if (!WTSQuerySessionInformationW(IntPtr.Zero, id, 24, out buffer, out size))
                throw new InvalidOperationException(Unknown);
            try { return DecodeInfo(id, buffer, size); }
            finally { if (buffer != IntPtr.Zero) WTSFreeMemory(buffer); }
        }

        static bool Software()
        {
            using (var key = Registry.LocalMachine.OpenSubKey(
                @"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"))
            {
                if (key == null) return true; // Windows default
                object value = key.GetValue("AVCHardwareEncodePreferred", 0);
                return value is int && (int)value == 0;
            }
        }

        internal static bool Present(string name)
        {
            using (var handle = OpenMutexW(0x100000, false, name))
            {
                if (!handle.IsInvalid) return true;
                if (Marshal.GetLastWin32Error() == 2) return false;
                throw new InvalidOperationException(Unknown);
            }
        }

        static Mutex Create(string name)
        {
            bool created;
            var value = new Mutex(false, name, out created);
            if (created) return value;
            value.Dispose();
            throw new InvalidOperationException(Busy);
        }

        readonly string name;
        readonly Func<uint?> child;
        readonly Func<uint, long> logon;
        readonly Func<uint, bool> logout;
        readonly Func<bool> software;
        readonly object gate = new object();
        Mutex local, shared, role, owner, live;
        object attempt;
        bool closed;
        uint session;
        long time;
        internal readonly string Token = Guid.NewGuid().ToString("N");
        internal uint Session { get { return session; } }
        internal bool Confirmed { get { lock (gate) return owner != null; } }
        internal bool Active { get { lock (gate) return live != null; } }

        public CloneGuard() : this(Shared, Current, ReadLogon,
            id => WTSLogoffSession(IntPtr.Zero, id, false), Software) {}

        internal CloneGuard(string key, Func<uint?> getChild, Func<uint, long> getTime,
                           Func<uint, bool> signOut, Func<bool> policy)
        {
            name = key; child = getChild; logon = getTime; logout = signOut; software = policy;
        }

        void CheckPeer()
        {
            if (Present(name + ".AP")) throw new InvalidOperationException(Peer);
        }

        public static CloneGuard Maintenance()
        {
            var guard = new CloneGuard();
            guard.Reserve(Legacy);
            return guard;
        }

        internal void Reserve(string localName)
        {
            lock (gate)
            {
                if (closed || shared != null) throw new InvalidOperationException(Busy);
                try
                {
                    CheckPeer();
                    if (localName != null) local = Create(localName);
                    shared = Create(name);
                    role = Create(name + ".BD2");
                    CheckIdle();
                }
                catch { Dispose(); throw; }
            }
        }

        public void CheckIdle()
        {
            lock (gate)
            {
                if (closed || role == null || owner != null) throw new InvalidOperationException(Unknown);
                CheckPeer();
                if (child().HasValue) throw new InvalidOperationException(Busy);
            }
        }

        internal void CheckNew()
        {
            CheckIdle();
            if (!software()) throw new InvalidOperationException(Hardware);
        }

        internal object Arm()
        {
            lock (gate)
            {
                if (attempt != null) throw new InvalidOperationException(Busy);
                try { CheckNew(); return attempt = new object(); }
                catch { Dispose(); throw; }
            }
        }

        // Each attempt has its own event sink. A delayed callback cannot promote the next one.
        internal bool Confirm(object ticket)
        {
            lock (gate)
            {
                if (closed || ticket == null || ticket != attempt || owner != null) return false;
                try
                {
                    CheckPeer();
                    uint? current = child();
                    if (!current.HasValue || !software()) throw new InvalidOperationException(Unknown);
                    session = current.Value;
                    time = logon(session);
                    if (time <= 0 || child() != session) throw new InvalidOperationException(Unknown);
                    owner = Create(name + ".BD2.Owner." + Token + "." + session + "." + time);
                    live = Create(name + ".BD2.Live." + Token);
                    return true;
                }
                catch { Dispose(); return false; }
            }
        }

        internal void ExpireUnconfirmed()
        {
            lock (gate)
            {
                if (owner == null) Dispose();
            }
        }

        internal void CancelAttempt()
        {
            lock (gate)
            {
                if (closed || owner != null) throw new InvalidOperationException(Unknown);
                attempt = null;
            }
        }

        internal void Suspend()
        {
            lock (gate) { attempt = null; Drop(ref live); }
        }

        internal void Disconnected(object ticket)
        {
            lock (gate)
            {
                if (ticket == null || ticket != attempt) return;
                attempt = null;
                Drop(ref live);
            }
        }

        internal bool Verify(bool requireLive)
        {
            lock (gate)
            {
                if (closed || owner == null || (requireLive && live == null)) return false;
                try
                {
                    CheckPeer();
                    if (child() == session && logon(session) == time) return true;
                }
                catch { }
                Dispose();
                return false;
            }
        }

        internal string Endpoint()
        {
            if (!Verify(true)) throw new InvalidOperationException(Unknown);
            return Token + " " + Parent + " " + session + " " + time;
        }

        internal string TakeRequest(string folder, out string nonce)
        {
            nonce = null;
            string path = Path.Combine(folder, "request-" + Token + ".txt");
            if (!File.Exists(path) || !Verify(false)) return null;
            string[] parts = File.ReadAllText(path).Trim().Split(' ');
            File.Delete(path);
            Guid request;
            long expires;
            long now = DateTime.UtcNow.ToFileTimeUtc();
            if (parts.Length != 3 || !Guid.TryParseExact(parts[1], "N", out request) ||
                !long.TryParse(parts[2], out expires) || expires <= now || expires > now + 600000000L)
                return null;
            if (parts[0] != "end" && parts[0] != "move" && parts[0] != "launch") return null;
            nonce = request.ToString("N");
            return parts[0];
        }

        internal bool SignOut()
        {
            lock (gate)
            {
                try
                {
                    if (!Verify(false)) return false;
                    Drop(ref live);
                    closed = true;
                    return logout(session);
                }
                catch { return false; }
                finally { Dispose(); }
            }
        }

        static void Drop(ref Mutex value)
        {
            if (value != null) { value.Dispose(); value = null; }
        }

        public void Dispose()
        {
            lock (gate)
            {
                closed = true;
                attempt = null;
                Drop(ref live);
                Drop(ref owner);
                Drop(ref local);
                Drop(ref role);
                Drop(ref shared);
            }
        }
    }
}
