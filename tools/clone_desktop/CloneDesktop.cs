// 桌面分身 (child session) viewer for bd2-auto.
//
// Opens this Windows user's child session: a second, independent desktop with
// its own mouse and keyboard, shown here in a window (1920x1080, scaled to
// fit). The game and the tool run inside it, so they never touch the real
// cursor. Minimising keeps it on the taskbar like any window (Leo, 2026-10-03),
// or, with the tool's 设置「最小化到托盘」 on (tray-minimize.txt, player
// 2026-12-04), only in the icon at the bottom right: one click opens it. The
// window stays minimised either way, so the session and its display keep
// running (setup.ps1 sets RemoteDesktop_SuppressWhenMinimized). Closing
// requests sign-out only for this viewer's verified login. 切回主桌面
// waits for Windows to confirm the clone is gone before opening the game.
//
// Sign-in: Windows' own sign-in box asks for the account password (a PIN
// cannot sign in to the clone). Ticking its 「记住」 box keeps the password in
// Windows Credential Manager (encrypted for this Windows user, target
// bd2-auto/clone-desktop), and later opens sign in with it (Leo chose this,
// 2026-10-03). A saved password that stops working is deleted. Nothing is
// written anywhere else.
//
// Adapted from ChildStream (https://github.com/mattxslv/childstream,
// src/ChildStream.cs, commit d41693e), MIT License, Copyright (c) 2026
// mattxslv. See LICENSE-childstream.txt in this folder.
//
// Build and one-time setup: tools/clone_desktop/setup.ps1.
//   CloneDesktop.exe              open the clone desktop
//   CloneDesktop.exe -user NAME   pre-fill NAME in Windows' sign-in box
//   CloneDesktop.exe -move URI    on close, offer 搬回桌面: end the clone, then
//                                 open URI (the game) on the user's desktop
//   CloneDesktop.exe -launch EXE -args ARGS -cwd DIR
//                                 after sign-in, start EXE inside the clone
//                                 once (skipped when it already runs there);
//                                 the result goes to launch-result.txt
//   CloneDesktop.exe -check       exit code 0 when child sessions are enabled
//   CloneDesktop.exe -enable      enable child sessions (needs Administrator)
//   CloneDesktop.exe -disable     disable child sessions (needs Administrator)
// Everything is logged to %LOCALAPPDATA%\bd2-auto\clone-desktop\viewer.log.
//
// C# 5 only: it is compiled by the csc.exe that ships with .NET Framework 4.

using System;
using System.Drawing;
using MayBD2;
using System.Diagnostics.Eventing.Reader;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;

// IDesktopWallpaper, in native vtable order. No setters for files or slideshow settings.
[ComImport, Guid("B92B56A9-8B55-4E14-9A89-0199BBB6F93B"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IWallpaperStatus
{
    void Slot03();
    [PreserveSig] int GetWallpaper([MarshalAs(UnmanagedType.LPWStr)] string monitor,
        [MarshalAs(UnmanagedType.LPWStr)] out string image);
    void GetMonitorDevicePathAt(uint index, [MarshalAs(UnmanagedType.LPWStr)] out string monitor);
    void GetMonitorDevicePathCount(out uint count);
    void Slot07(); void Slot08(); void Slot09(); void Slot10();
    void Slot11(); void Slot12(); void Slot13(); void Slot14();
    void GetSlideshowOptions(out uint options, out uint interval);
    [PreserveSig] int AdvanceSlideshow([MarshalAs(UnmanagedType.LPWStr)] string monitor, int direction);
    void GetStatus(out uint flags);
}

[ComImport, Guid("C2CF3110-460E-4FC1-B9D0-8A1C0C9CC4BD")]
class DesktopWallpaperClass { }

// Windows' taskbar buttons (shobjidl.h): 最小化到托盘 takes the window's
// button off while it is minimised, without hiding the window.
[ComImport, Guid("56FDF342-FD6D-11d0-958A-006097C9A090"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface ITaskbarList
{
    void HrInit();
    void AddTab(IntPtr hwnd);
    void DeleteTab(IntPtr hwnd);
    void ActivateTab(IntPtr hwnd);
    void SetActiveAlt(IntPtr hwnd);
}

[ComImport, Guid("56FDF344-FD6D-11d0-958A-006097C9A090")]
class TaskbarListClass { }

[ComImport, Guid("302D8188-0052-4807-806A-362B628F9AC5"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IMsRdpExtendedSettings
{
    void put_Property([MarshalAs(UnmanagedType.BStr)] string name, ref object value);
    void get_Property([MarshalAs(UnmanagedType.BStr)] string name, out object value);
}

// Events of the RDP control (DIID_IMsTscAxEvents), only the ones logged here.
[ComImport, Guid("336D5562-EFA8-482E-8CB3-C5C0FC7A7DB6"), InterfaceType(ComInterfaceType.InterfaceIsIDispatch)]
public interface IMsTscAxEvents
{
    [DispId(1)] void OnConnecting();
    [DispId(2)] void OnConnected();
    [DispId(3)] void OnLoginComplete();
    [DispId(4)] void OnDisconnected(int discReason);
    [DispId(10)] void OnFatalError(int errorCode);
    [DispId(11)] void OnWarning(int warningCode);
    [DispId(22)] void OnLogonError(int lError);
}

[ClassInterface(ClassInterfaceType.None)]
public class RdpEvents : IMsTscAxEvents
{
    public int DisconnectReason = -1;
    public DateTime LoginTime = DateTime.MinValue;
    public void OnConnecting() { Program.Log("event: connecting"); }
    public void OnConnected() { Program.Log("event: connected"); }
    internal Func<bool> Confirm;
    internal Action Disconnected;
    public void OnLoginComplete()
    {
        if (Confirm != null && Confirm())
        {
            LoginTime = DateTime.Now;
            Program.Log("event: login complete");
        }
    }
    public void OnDisconnected(int discReason) { DisconnectReason = discReason; if (Disconnected != null) Disconnected(); Program.Log("event: disconnected, reason " + discReason); }
    public void OnFatalError(int errorCode)
    {
        if (Disconnected != null) Disconnected();
        Program.Log("event: fatal error " + errorCode);
    }
    public void OnWarning(int warningCode) { Program.Log("event: warning " + warningCode); }
    public void OnLogonError(int lError) { Program.Log("event: logon error " + lError); }
}

// Microsoft RDP Client Control (MsTscAx).
public class RdpBox : AxHost
{
    public readonly RdpEvents Sink = new RdpEvents();
    ConnectionPointCookie cookie;

    public RdpBox() : base("8B918B82-7985-4C24-89DF-C33AD2BBFBCD") { }
    public object Ocx { get { return GetOcx(); } }
    public bool ReceivesEvents { get { return cookie != null; } }

    protected override void CreateSink()
    {
        try { cookie = new ConnectionPointCookie(GetOcx(), Sink, typeof(IMsTscAxEvents)); }
        catch (Exception ex) { Program.Log("event sink failed: " + ex.Message); }
    }

    protected override void DetachSink()
    {
        try { if (cookie != null) cookie.Disconnect(); }
        catch { }
        cookie = null;
    }
}

static class Program
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct CredUiInfo
    {
        public int cbSize;
        public IntPtr hwndParent;
        public string pszMessageText;
        public string pszCaptionText;
        public IntPtr hbmBanner;
    }

    [DllImport("credui.dll", CharSet = CharSet.Unicode)]
    static extern int CredUIPromptForWindowsCredentials(ref CredUiInfo info, int authError, ref uint authPackage,
        IntPtr inBuffer, uint inBufferSize, out IntPtr outBuffer, out uint outBufferSize, ref bool save, int flags);
    [DllImport("credui.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CredPackAuthenticationBuffer(int flags, string userName, string password, IntPtr packed, ref int packedSize);
    [DllImport("credui.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CredUnPackAuthenticationBuffer(int flags, IntPtr buffer, uint bufferSize, StringBuilder userName,
        ref int userNameSize, StringBuilder domain, ref int domainSize, StringBuilder password, ref int passwordSize);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct Credential
    {
        public int Flags;
        public int Type;
        public string TargetName;
        public string Comment;
        public long LastWritten;
        public int CredentialBlobSize;
        public IntPtr CredentialBlob;
        public int Persist;
        public int AttributeCount;
        public IntPtr Attributes;
        public string TargetAlias;
        public string UserName;
    }

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CredWrite(ref Credential credential, int flags);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CredRead(string target, int type, int flags, out IntPtr credential);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CredDelete(string target, int type, int flags);
    [DllImport("advapi32.dll")]
    static extern void CredFree(IntPtr buffer);

    const int CreduiwinGeneric = 0x1, CreduiwinCheckbox = 0x2, CredPackGenericCredentials = 0x4;
    const int CredTypeGeneric = 1, CredPersistLocalMachine = 2;
    const string SavedTarget = "bd2-auto/clone-desktop";

    [DllImport("wtsapi32.dll", SetLastError = true)]
    static extern bool WTSEnableChildSessions(bool enable);
    [DllImport("wtsapi32.dll")]
    static extern bool WTSIsChildSessionsEnabled(out bool enabled);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool LogonUser(string user, string domain, string password, int logonType, int provider, out IntPtr token);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);
    delegate bool EnumWindowsProc(IntPtr window, IntPtr data);
    [DllImport("user32.dll")]
    static extern bool EnumWindows(EnumWindowsProc callback, IntPtr data);
    [DllImport("user32.dll")]
    static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);
    [DllImport("user32.dll")]
    static extern bool EnumChildWindows(IntPtr parent, EnumWindowsProc callback, IntPtr data);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetClassName(IntPtr window, StringBuilder name, int size);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int GetWindowText(IntPtr window, StringBuilder text, int size);
    [DllImport("user32.dll")]
    static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")]
    static extern bool PostMessage(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr SendMessage(IntPtr hWnd, uint msg, IntPtr wParam, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr LoadImage(IntPtr hInst, string name, uint type, int cx, int cy, uint fuLoad);
    [DllImport("user32.dll")]
    static extern int GetSystemMetrics(int nIndex);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SystemParametersInfo(uint uiAction, uint uiParam, string pvParam, uint fWinIni);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SystemParametersInfo(uint uiAction, uint uiParam, StringBuilder pvParam, uint fWinIni);
    [DllImport("user32.dll")]
    static extern IntPtr GetShellWindow();
    [DllImport("user32.dll")]
    static extern bool RedrawWindow(IntPtr window, IntPtr rect, IntPtr region, uint flags);

    // Only the parent viewer observes the desktop. Never write HKCU, change
    // the user's wallpaper choice, or reapply a single picture to multiple displays.
    sealed class WallpaperGuard
    {
        const uint SpiGetDeskWallpaper = 0x0073, SpiSetDeskWallpaper = 0x0014, SpifSendChange = 0x0002;
        string original, preference, lastState;
        DateTime nextCheck, nextRepair, cacheTime;
        bool redraw, managed;
        readonly RotationCheck rotation = new RotationCheck();
        string lastBinding;
        DateTime nextBindingCheck;
        static readonly string Cache = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
            @"Microsoft\Windows\Themes\TranscodedWallpaper");

        static int BackgroundType()
        {
            using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(
                @"Software\Microsoft\Windows\CurrentVersion\Explorer\Wallpapers"))
                return key == null ? -1 : Convert.ToInt32(key.GetValue("BackgroundType", -1));
        }

        static int SlideshowStatus()
        {
            try
            {
                var desktop = (IWallpaperStatus)new DesktopWallpaperClass();
                try { uint flags; desktop.GetStatus(out flags); return (int)flags; }
                finally { Marshal.ReleaseComObject(desktop); }
            }
            catch (COMException) { return -1; }
        }

        // Only one attempt per observed gap. A cache replacement, user setting
        // change or transient missing binding invalidates the first observation.
        internal sealed class RotationCheck
        {
            DateTime missingSince, missingStamp, lastAttempt;
            bool attempted;

            public bool ShouldAdvance(DateTime now, DateTime stamp, bool eligible, bool bound)
            {
                if (bound) attempted = false;
                if (!eligible || bound || attempted)
                {
                    missingSince = DateTime.MinValue;
                    return false;
                }
                if (missingSince == DateTime.MinValue || missingStamp != stamp)
                {
                    missingSince = now;
                    missingStamp = stamp;
                    return false;
                }
                if ((now - missingSince).TotalSeconds < 10 || (now - lastAttempt).TotalMinutes < 5)
                    return false;
                attempted = true;
                lastAttempt = now;
                return true;
            }
        }

        static bool LenovoRotation()
        {
            // The user's OLED preset delegates rotation to Windows. The cache
            // metadata names the real source after the 24-byte header.
            using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Control Panel\Desktop"))
            {
                var bytes = key == null ? null : key.GetValue("TranscodedImageCache") as byte[];
                if (bytes == null || bytes.Length <= 24) return false;
                string file = Encoding.Unicode.GetString(bytes, 24, bytes.Length - 24).Split('\0')[0];
                string folder = Path.Combine(Environment.GetFolderPath(
                    Environment.SpecialFolder.CommonApplicationData), @"Lenovo\Themes");
                return String.Equals(Path.GetDirectoryName(file), folder, StringComparison.OrdinalIgnoreCase)
                    && Path.GetFileName(file).StartsWith("lenovo", StringComparison.OrdinalIgnoreCase)
                    && String.Equals(Path.GetExtension(file), ".png", StringComparison.OrdinalIgnoreCase)
                    && File.Exists(file);
            }
        }

        void CheckRotation(DateTime now, DateTime stamp, string live, int mode)
        {
            if (now < nextBindingCheck) return;
            nextBindingCheck = now.AddSeconds(10);
            if (mode != 2 || SystemInformation.HighContrast ||
                !String.Equals(live, Cache, StringComparison.OrdinalIgnoreCase) ||
                !File.Exists(Cache) || new FileInfo(Cache).Length == 0 || !LenovoRotation())
            {
                rotation.ShouldAdvance(now, stamp, false, false);
                return;
            }
            var desktop = (IWallpaperStatus)new DesktopWallpaperClass();
            try
            {
                uint flags, count, options, interval;
                desktop.GetStatus(out flags);
                desktop.GetMonitorDevicePathCount(out count);
                desktop.GetSlideshowOptions(out options, out interval);
                if (flags != 3 || count != 1 || interval != 1800000)
                {
                    rotation.ShouldAdvance(now, stamp, false, false);
                    return;
                }
                string monitor, image;
                desktop.GetMonitorDevicePathAt(0, out monitor);
                bool valid = !String.IsNullOrEmpty(monitor);
                image = null;
                valid = valid && desktop.GetWallpaper(monitor, out image) == 0;
                string binding = !valid ? "unknown" : String.IsNullOrEmpty(image) ? "empty" : "bound";
                if (binding != lastBinding) Log("wallpaper: Lenovo slideshow monitor=" + binding);
                lastBinding = binding;
                if (!rotation.ShouldAdvance(now, stamp, valid, binding == "bound")) return;
                // A specific monitor returns E_NOTIMPL for the span layout.
                // Let Windows advance the active slideshow without replacing it.
                int result = desktop.AdvanceSlideshow(null, 0);
                Log("wallpaper: persistent empty binding, advance result=0x" + result.ToString("X8"));
            }
            finally { Marshal.ReleaseComObject(desktop); }
        }

        // A slideshow (including Lenovo OLED protection) owns a rotating cache.
        // Never reapply a cached file to a managed or changing background.
        public static bool IsStatic(int mode, int flags, string live, string configured)
        {
            return mode == 0 && flags >= 0 && (flags & 6) == 0
                && !String.IsNullOrWhiteSpace(live)
                && String.Equals(live, configured, StringComparison.OrdinalIgnoreCase)
                && !String.Equals(Path.GetFileName(live), "TranscodedWallpaper", StringComparison.OrdinalIgnoreCase);
        }

        static string ConfiguredPath()
        {
            using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Control Panel\Desktop"))
                return key == null ? null : Convert.ToString(key.GetValue("WallPaper"));
        }

        static string LivePath()
        {
            var path = new StringBuilder(261);
            return SystemParametersInfo(SpiGetDeskWallpaper, (uint)path.Capacity, path, 0)
                ? path.ToString() : null;
        }

        public WallpaperGuard()
        {
            try
            {
                preference = ConfiguredPath();
                original = LivePath();
                int mode = BackgroundType(), flags = SlideshowStatus();
                managed = !IsStatic(mode, flags, original, preference) || !File.Exists(original);
                cacheTime = File.GetLastWriteTimeUtc(Cache);
                Log("wallpaper before connection: mode=" + mode + ", slideshow=" + flags + ", noStaticRestore=" + managed);
            }
            catch (Exception ex) { managed = true; Log("wallpaper snapshot: " + ex.GetType().Name); }
        }

        public void RequestRedraw()
        {
            redraw = true;
            nextCheck = DateTime.MinValue;
        }

        public void Check(bool closing)
        {
            DateTime now = DateTime.UtcNow;
            if (!closing && now < nextCheck) return;
            nextCheck = now.AddSeconds(10);
            try
            {
                string live = LivePath();
                int mode = BackgroundType();
                DateTime stamp = File.GetLastWriteTimeUtc(Cache);
                bool rotated = stamp != cacheTime;
                cacheTime = stamp;
                string state = "mode=" + mode + ", live=" + (live == null ? "unknown" : live.Length == 0 ? "blank" : "set")
                    + ", cache=" + (File.Exists(Cache) ? new FileInfo(Cache).Length : -1);
                if (rotated || state != lastState || closing)
                {
                    int flags = SlideshowStatus();
                    if (mode != 0 || flags < 0 || (flags & 6) != 0) managed = true;
                    Log("wallpaper: " + state + ", slideshow=" + flags + ", rotated=" + rotated + ", noStaticRestore=" + managed);
                    lastState = state;
                }
                // Invalidate the parent shell after the rotating cache changes.
                // No setting broadcasts, slideshow restart or pinning a cached image.
                if (redraw || closing || rotated)
                {
                    redraw = false;
                    IntPtr shell = GetShellWindow();
                    if (shell != IntPtr.Zero) RedrawWindow(shell, IntPtr.Zero, IntPtr.Zero, 0x85);
                }
                if (!closing && mode == 2) CheckRotation(now, stamp, live, mode);
                else rotation.ShouldAdvance(now, stamp, false, false);
                if (managed || live == null || (!closing && now < nextRepair)) return;
                if (live.Length != 0)
                {
                    if (!String.Equals(original, live, StringComparison.OrdinalIgnoreCase))
                        managed = true;
                    return;
                }
                if (!IsStatic(BackgroundType(), SlideshowStatus(), original, ConfiguredPath()))
                {
                    managed = true;
                    return;
                }
                if (SystemInformation.HighContrast || Screen.AllScreens.Length != 1 || !File.Exists(original)) return;
                nextRepair = now.AddMinutes(2);
                bool ok = SystemParametersInfo(SpiSetDeskWallpaper, 0, original, SpifSendChange);
                Log("wallpaper guard: blank desktop, restore=" + ok + ", closing=" + closing);
            }
            catch (Exception ex)
            {
                rotation.ShouldAdvance(now, cacheTime, false, false);
                nextBindingCheck = now.AddMinutes(2);
                Log("wallpaper guard: " + ex.GetType().Name);
            }
        }
    }

    const uint WmSetIcon = 0x0080;
    const uint ImageIcon = 1;
    const uint LrLoadFromFile = 0x0010;
    const int SmCxIcon = 11, SmCyIcon = 12, SmCxSmIcon = 49, SmCySmIcon = 50;

    static Icon LoadAppIcon(string iconPath)
    {
        if (!string.IsNullOrEmpty(iconPath) && File.Exists(iconPath))
        {
            try { return new Icon(iconPath); } catch { }
        }
        try
        {
            Icon extracted = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            if (extracted != null) return extracted;
        }
        catch { }
        return SystemIcons.Application;
    }

    static void ApplyWindowIcons(Form form, string iconPath)
    {
        if (form == null || string.IsNullOrEmpty(iconPath) || !File.Exists(iconPath)) return;
        try
        {
            IntPtr hwnd = form.Handle;
            IntPtr big = LoadImage(IntPtr.Zero, iconPath, ImageIcon, GetSystemMetrics(SmCxIcon), GetSystemMetrics(SmCyIcon), LrLoadFromFile);
            if (big != IntPtr.Zero) SendMessage(hwnd, WmSetIcon, (IntPtr)1, big);
            IntPtr small = LoadImage(IntPtr.Zero, iconPath, ImageIcon, GetSystemMetrics(SmCxSmIcon), GetSystemMetrics(SmCySmIcon), LrLoadFromFile);
            if (small != IntPtr.Zero) SendMessage(hwnd, WmSetIcon, IntPtr.Zero, small);
        }
        catch { }
    }

    const string Title = "桌面分身";
    const string WindowTitlePrefix = "May BD2 Auto · 桌面分身";
    // Wrong passwords typed in the sign-in box before giving up (Windows 11
    // locks an account after 10 by default).
    const int MaxPasswordTries = 3;

    static readonly string dataDir = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "bd2-auto", "clone-desktop");
    static readonly string logPath = Path.Combine(dataDir, "viewer.log");
    // Read by the tool outside: "started", "running PID" or "failed WHY".
    static readonly string launchResultPath = Path.Combine(dataDir, "launch-result.txt");
    static readonly string endpointPath = Path.Combine(dataDir, "session-owner.txt");
    static readonly CloneGuard lease = new CloneGuard();
    static string launchNonce = "";

    static void PrepareSignIn()
    {
        if (launchNonce.Length == 0) return;
        lease.CheckNew();
        string ready = Path.Combine(dataDir, "prepared-" + lease.Token + ".txt");
        bool created;
        using (var marker = new System.Threading.Mutex(false,
            CloneGuard.Shared + ".BD2.Preparing." + lease.Token, out created))
        {
            if (!created) throw new InvalidOperationException(CloneGuard.Unknown);
            WriteLaunchResult("prepare " + lease.Token);
            DateTime until = DateTime.UtcNow.AddSeconds(30);
            while (!File.Exists(ready))
            {
                if (DateTime.UtcNow >= until) throw new InvalidOperationException(CloneGuard.Unknown);
                System.Threading.Thread.Sleep(100);
            }
            File.Delete(ready);
        }
        lease.CheckNew();
    }

    // The random endpoint routes requests only. Only this viewer can authorize an action.
    static string RequestPath(string token) { return Path.Combine(dataDir, "request-" + token + ".txt"); }

    static bool ForwardLaunch()
    {
        try
        {
            string[] parts = File.ReadAllText(endpointPath).Trim().Split(' ');
            Guid token;
            uint parent, session;
            long logon;
            using (var process = System.Diagnostics.Process.GetCurrentProcess())
                parent = (uint)process.SessionId;
            if (parts.Length != 4 || parts[1] != parent.ToString() ||
                !uint.TryParse(parts[2], out session) || !long.TryParse(parts[3], out logon) ||
                CloneGuard.Current() != session || CloneGuard.ReadLogon(session) != logon ||
                !CloneGuard.Present(CloneGuard.Legacy) || !Guid.TryParseExact(parts[0], "N", out token) ||
                !CloneGuard.Present(CloneGuard.Shared) || !CloneGuard.Present(CloneGuard.Shared + ".BD2") ||
                CloneGuard.Present(CloneGuard.Shared + ".AP") ||
                !CloneGuard.Present(CloneGuard.Shared + ".BD2.Owner." + parts[0] + "." + session + "." + logon) ||
                !CloneGuard.Present(CloneGuard.Shared + ".BD2.Live." + parts[0])) return false;
            string file = RequestPath(parts[0]);
            string temp = file + "." + Guid.NewGuid().ToString("N");
            if (launchNonce.Length == 0) return false;
            File.WriteAllText(temp, "launch " + launchNonce + " " +
                DateTimeOffset.UtcNow.AddSeconds(15).ToFileTime());
            try { File.Move(temp, file); }
            finally { if (File.Exists(temp)) File.Delete(temp); }
            return true;
        }
        catch { return false; }
    }

    static readonly object logLock = new object();
    // 登录账号和异常信息都可能带邮箱，只对写入日志的副本脱敏。
    static readonly System.Text.RegularExpressions.Regex Email =
        new System.Text.RegularExpressions.Regex(@"[^\s\\<>()，。；,;]+@[^\s\\<>()，。；,;]+");

    internal static string HideAccount(string text)
    {
        return string.IsNullOrEmpty(text) || text.IndexOf('@') < 0
            ? text : Email.Replace(text, "[邮箱已隐藏]");
    }

    internal static void Log(string message)
    {
        try { lock (logLock) File.AppendAllText(logPath, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + HideAccount(message) + Environment.NewLine); }
        catch { }
    }

    // Pin the first graphics negotiation after Connect. Later encoder events
    // must belong to that activity. Never log the event XML or server name.
    internal sealed class EncoderTrace
    {
        Guid? activity;
        string previous;
        public string Observe(int id, Guid? current, string hardware, string name)
        {
            if (!current.HasValue || current == Guid.Empty) return null;
            if (id == 162 && !activity.HasValue) activity = current;
            if (id != 170 || activity != current || String.IsNullOrEmpty(name)) return null;
            string value = "hardware=" + hardware + ", encoder=" + name;
            if (previous == value) return null;
            previous = value;
            return "RDP AVC " + value;
        }
    }

    static EventLogWatcher WatchEncoder()
    {
        EventLogWatcher watcher = null;
        try
        {
            var trace = new EncoderTrace();
            watcher = new EventLogWatcher(new EventLogQuery(
                "Microsoft-Windows-RemoteDesktopServices-RdpCoreTS/Operational",
                PathType.LogName, "*[System[(EventID=162 or EventID=170)]]"));
            watcher.EventRecordWritten += (sender, args) =>
            {
                try
                {
                    using (var record = args.EventRecord)
                    {
                        if (record == null) { Log("RDP encoder events unavailable"); return; }
                        var fields = record.Properties;
                        string entry = trace.Observe(record.Id, record.ActivityId,
                            fields.Count > 0 ? Convert.ToString(fields[0].Value) : null,
                            fields.Count > 1 ? Convert.ToString(fields[1].Value) : null);
                        if (entry != null) Log(entry);
                    }
                }
                catch (Exception ex) { Log("RDP encoder event: " + ex.GetType().Name); }
            };
            watcher.Enabled = true;
            return watcher;
        }
        catch (Exception ex)
        {
            Log("RDP encoder monitoring unavailable: " + ex.GetType().Name);
            StopEncoderWatch(watcher);
            return null;
        }
    }

    static void StopEncoderWatch(EventLogWatcher watcher)
    {
        try { if (watcher != null) watcher.Dispose(); }
        catch (Exception ex) { Log("RDP encoder monitor cleanup: " + ex.GetType().Name); }
    }

    public static Size FitDisplay(Size desktop, Size available, bool native)
    {
        double scale = Math.Min((double)available.Width / desktop.Width,
                                (double)available.Height / desktop.Height);
        if (native) scale = Math.Min(1.0, scale);
        return new Size(Math.Max(1, (int)Math.Round(desktop.Width * scale)),
                        Math.Max(1, (int)Math.Round(desktop.Height * scale)));
    }

    static string PolicyValue(string path, string name)
    {
        try
        {
            return Convert.ToString(Microsoft.Win32.Registry.GetValue(
                @"HKEY_LOCAL_MACHINE\" + path, name, "unset") ?? "unset");
        }
        catch { return "unknown"; }
    }

    // Current UI language written by the tool (zh_CN or en_US).
    static readonly string languagePath = Path.Combine(dataDir, "language.txt");

    // 设置「最小化到托盘」, written by the tool (src/utils/tray_mode.py): there
    // while it is on. Read every poll, so a change reaches an open window.
    static readonly string trayPath = Path.Combine(dataDir, "tray-minimize.txt");
    // The first time only, the icon says where the window went.
    static readonly string trayTipPath = Path.Combine(dataDir, "tray-tip-shown.txt");
    static ITaskbarList taskbar;

    // false when Windows refused (the button then simply stays).
    static bool TaskbarButton(IntPtr hwnd, bool show)
    {
        try
        {
            if (taskbar == null)
            {
                var list = (ITaskbarList)new TaskbarListClass();
                list.HrInit();
                taskbar = list;
            }
            if (show) taskbar.AddTab(hwnd); else taskbar.DeleteTab(hwnd);
            return true;
        }
        catch (Exception ex) { Log("taskbar button failed: " + ex.Message); return false; }
    }

    // The clone's own message box.
    static void Tell(string text, MessageBoxIcon icon = MessageBoxIcon.Warning)
    {
        MessageBox.Show(text, Title, MessageBoxButtons.OK, icon);
    }

    static bool Enabled()
    {
        bool enabled;
        return WTSIsChildSessionsEnabled(out enabled) && enabled;
    }

    // The port the Remote Desktop listener uses (BetterGI reads it the same way).
    static int RdpPort()
    {
        try
        {
            using (var key = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp"))
            {
                object value = key == null ? null : key.GetValue("PortNumber");
                if (value is int && (int)value > 0) return (int)value;
            }
        }
        catch (Exception ex) { Log("rdp port: " + ex.Message); }
        return 3389;
    }

    // The account the clone signs in to: a Microsoft account signs in as
    // MicrosoftAccount\<email>, a local one as MACHINE\user.
    static string DefaultAccount()
    {
        try
        {
            using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\IdentityCRL\UserExtendedProperties"))
            {
                if (key != null)
                    foreach (string name in key.GetSubKeyNames())
                        if (name.Contains("@")) return "MicrosoftAccount\\" + name;
            }
        }
        catch { }
        // A company or school (domain) account is DOMAIN\\user; the PC name
        // only works for a local account.
        string domain = Environment.UserDomainName;
        return (string.IsNullOrEmpty(domain) ? Environment.MachineName : domain) + "\\" + Environment.UserName;
    }

    // What the player typed in the sign-in box, in the form Remote Desktop
    // understands. A bare e-mail on a PC that is not in a company domain is a
    // Microsoft account: sent without 「MicrosoftAccount\\」 Windows looks for
    // a company server for that e-mail and shows 「无法连接到本地安全机构」.
    // 「.\\user」 and a bare 「user」 are this PC's own account.
    internal static string NormalizeAccount(string account)
    {
        if (string.IsNullOrEmpty(account)) return account;
        account = account.Trim();
        bool inDomain = !string.Equals(Environment.UserDomainName, Environment.MachineName, StringComparison.OrdinalIgnoreCase);
        if (account.StartsWith(".\\")) return Environment.MachineName + account.Substring(1);
        if (account.IndexOf('\\') >= 0) return account;
        if (account.IndexOf('@') >= 0) return inDomain ? account : "MicrosoftAccount\\" + account;
        return (inDomain ? Environment.UserDomainName : Environment.MachineName) + "\\" + account;
    }

    // Windows' own answer for this account and password, asked only after the
    // clone refused the sign-in: Remote Desktop shows one vague box
    // (「出现身分验证错误。无法连接到本地安全机构…」, player 2026-11-13) for
    // several different causes. 0 = Windows accepts them.
    internal static int CheckSignIn(string account, string password)
    {
        string domain = null, user = account ?? "";
        int slash = user.IndexOf('\\');
        if (slash >= 0) { domain = user.Substring(0, slash); user = user.Substring(slash + 1); }
        // A Microsoft account is checked by its e-mail alone.
        if (domain != null && domain.Equals("MicrosoftAccount", StringComparison.OrdinalIgnoreCase)) domain = null;
        IntPtr token;
        // 3 = network sign-in, the kind the clone does; 0 = default provider.
        if (LogonUser(user, domain, password, 3, 0, out token)) { CloseHandle(token); return 0; }
        return Marshal.GetLastWin32Error();
    }

    internal static bool IsMicrosoftAccount(string account)
    {
        return account != null && account.StartsWith("MicrosoftAccount\\", StringComparison.OrdinalIgnoreCase);
    }

    // A Microsoft account that only ever signs in to Windows with a PIN or
    // face has no password Windows can check on its own, and the clone's
    // sign-in (network level authentication, no PIN) is then refused with
    // Windows' 「你的凭据不工作」「登录没有成功」 box even though the
    // password is right (player 2026-11-30). Microsoft's own fix is
    // 「runas /u:MicrosoftAccount\<e-mail> winver」 with the password once:
    // an ordinary (interactive) sign-in that has Windows check the password
    // with Microsoft and keep it. This is the same sign-in, with the password
    // the player already gave the clone. 0 = Windows accepted it.
    internal static int RefreshMicrosoftPassword(string account, string password)
    {
        string user = account.Substring(account.IndexOf('\\') + 1);
        IntPtr token;
        // 2 = interactive sign-in, what runas does; same domain form as runas.
        if (LogonUser(user, "MicrosoftAccount", password, 2, 0, out token)) { CloseHandle(token); return 0; }
        int code = Marshal.GetLastWin32Error();
        // 1326 = wrong password: one try only, so a typo never locks the account.
        if (code == 1326) return code;
        if (LogonUser(user, null, password, 2, 0, out token)) { CloseHandle(token); return 0; }
        return Marshal.GetLastWin32Error();
    }

    // CheckSignIn's code in player words; null = no clear answer.
    internal static string SignInProblem(int code)
    {
        switch (code)
        {
            case 1326: return null;  // wrong account or password: the usual text
            case 1330: return "这个 Windows 账号的密码已经过期。\n请按 Ctrl+Alt+Del，选择「更改密码」设置新密码后，再打开桌面分身。";
            case 1907: return "Windows 要求这个账号先更改密码才能登录。\n请按 Ctrl+Alt+Del，选择「更改密码」设置新密码后，再打开桌面分身。";
            case 1327: return "Windows 不允许这个账号使用密码从分身登录（常见原因是账号未设置密码）。\n请前往「设置 > 账户 > 登录选项 > 密码」设置密码后，再打开桌面分身。";
            case 1331: return "这个 Windows 账号已被停用，无法登录分身。";
            case 1793: return "这个 Windows 账号已经过期，无法登录分身。";
            case 1909: return "密码输错次数过多，Windows 已暂时锁定这个账号。\n请等待 10 到 30 分钟后再打开桌面分身，并输入正确密码。";
            case 1311:
            case 1786:
            case 1787:
            case 1789:
                return "这台电脑使用公司或学校账号登录，Windows 需要连接公司或学校服务器验证密码，当前无法连接。\n" +
                       "请先连接公司或学校网络（或 VPN）再打开桌面分身；如无法连接请改用普通模式。";
            case 1385:
                return "Windows 安全设置不允许这个账号从分身登录（常见于公司或学校管理的电脑，或使用过安全优化工具）。\n这台电脑无法使用桌面分身，请改用普通模式。";
            default: return null;
        }
    }

    // Windows' answer for the typed password BEFORE the clone opens (player
    // 2026-12-03: 「输啥都是直接进去然后就报错」 — the box took any password,
    // the clone window opened and only then failed). A Microsoft account is
    // checked like runas (see RefreshMicrosoftPassword), any other one with
    // the network sign-in the clone itself does. 0 = Windows accepts them.
    internal static int CheckBeforeSignIn(string account, string password)
    {
        int code = IsMicrosoftAccount(account) ? RefreshMicrosoftPassword(account, password) : CheckSignIn(account, password);
        Log("password check before sign-in" + (IsMicrosoftAccount(account) ? " (as runas)" : "") + ": " +
            (code == 0 ? "accepted" : "error " + code));
        return code;
    }

    // A local account with no password at all: every typed password is
    // "wrong", and the old message only said 「帐号或密码不对」. Windows
    // answers an empty password with 0, or 1327 when it lets an empty
    // password sign in only at the PC itself. Asked once, after Windows
    // refused the typed password.
    internal static bool HasNoPassword(string account)
    {
        // This PC's own accounts only: a Microsoft account has no empty
        // password to try, and a company server may lock after few tries.
        if (!account.StartsWith(Environment.MachineName + "\\", StringComparison.OrdinalIgnoreCase)) return false;
        int code = CheckSignIn(account, "");
        Log("empty password check: " + (code == 0 ? "accepted" : "error " + code));
        return code == 0 || code == 1327;
    }

    // Answers that already say the clone cannot sign in, so it is not opened:
    // the account itself is the problem, whatever Remote Desktop would do.
    // A Microsoft account's 1326 comes from the runas-style check, which is
    // not the clone's own sign-in: after the last try the clone still tries
    // it, as before (#653), so a right password Windows misjudged still works.
    internal static bool StopsBeforeSignIn(string account, int code)
    {
        switch (code)
        {
            case 1326: return !IsMicrosoftAccount(account);
            case 1330: case 1907: case 1331: case 1793: case 1909: return true;
            default: return false;
        }
    }

    internal const string NoPasswordText =
        "这个 Windows 账号没有设置密码，桌面分身无法登录（Windows 不允许无密码账号从分身登录）。\n" +
        "请前往「设置 > 账户 > 登录选项 > 密码」设置密码，再打开桌面分身并在登录框中输入新密码。";

    // Windows said the account or password is wrong.
    internal static string WrongPasswordText(string account, bool fromSaved, string why = null)
    {
        return "登录桌面分身失败：账号或密码错误。\n账号：" + account +
               (why != null ? "\n\nWindows 说明：" + why : "") +
               "\n\n登录框中需输入 Windows 账号密码（使用 Microsoft 账号的请输入微软账号密码），而不是 PIN；" +
               "\n如果该账号设置为仅限 Windows Hello 登录，可前往「设置 > 账户 > 登录选项」关闭「仅允许 Windows Hello 登录」。" +
               (IsMicrosoftAccount(account)
                   ? "\n微软账号需输入登录 account.microsoft.com 的密码，且电脑需保持联网；若开启了「无密码账户」，请先在 account.microsoft.com 的「安全性」中重新添加密码。"
                   : "\n本地账号请输入开机登录时使用的密码。") +
               (fromSaved ? "\n已记住的密码已失效（可能更改过密码），现已清除，下次将重新询问。" : "") +
               "\n修改完成后请重新打开桌面分身。";
    }

    // Credential boxes already open before the clone tried to sign in; any
    // other is the one Remote Desktop opened.
    internal static readonly System.Collections.Generic.HashSet<IntPtr> CredentialBoxesBefore =
        new System.Collections.Generic.HashSet<IntPtr>();

    static bool IsCredentialBox(IntPtr window, uint process, out string title)
    {
        title = null;
        var name = new StringBuilder(64);
        GetClassName(window, name, name.Capacity);
        if (name.ToString() != "Credential Dialog Xaml Host" || !IsWindowVisible(window)) return false;
        try
        {
            using (var broker = System.Diagnostics.Process.GetProcessById((int)process))
            {
                if (!broker.ProcessName.Equals("CredentialUIBroker", StringComparison.OrdinalIgnoreCase)) return false;
                if (broker.SessionId != System.Diagnostics.Process.GetCurrentProcess().SessionId) return false;
            }
        }
        catch { return false; }
        var text = new StringBuilder(256);
        GetWindowText(window, text, text.Capacity);
        title = text.ToString();
        return true;
    }

    internal static void NoteCredentialBoxes()
    {
        CredentialBoxesBefore.Clear();
        EnumWindows(delegate (IntPtr window, IntPtr data)
        {
            uint process;
            GetWindowThreadProcessId(window, out process);
            string title;
            if (IsCredentialBox(window, process, out title)) CredentialBoxesBefore.Add(window);
            return true;
        }, IntPtr.Zero);
    }

    // Remote Desktop's own error box (「远端桌面连线」) stops everything until
    // it is closed and tells the player nothing they can act on. Its text goes
    // to the log, the box is closed, and the clone's own message says why.
    static string CloseRdpDialogs(IntPtr form, bool signingIn)
    {
        string found = null;
        uint self = (uint)System.Diagnostics.Process.GetCurrentProcess().Id;
        EnumWindows(delegate (IntPtr window, IntPtr data)
        {
            uint owner;
            GetWindowThreadProcessId(window, out owner);
            string boxTitle;
            if (signingIn && owner != self && !CredentialBoxesBefore.Contains(window) && IsCredentialBox(window, owner, out boxTitle))
            {
                // Windows' 「您的认证无效」 box, asking again for the password
                // over the clone window (live 2026-11-13): it belongs to
                // CredentialUIBroker, ignores WM_CLOSE and waits forever. Its
                // broker is stopped, which cancels it; the clone's message
                // then says what is wrong with the account.
                try
                {
                    using (var broker = System.Diagnostics.Process.GetProcessById((int)owner))
                    {
                        if (broker.ProcessName.Equals("CredentialUIBroker", StringComparison.OrdinalIgnoreCase))
                        {
                            Log("closed Windows sign-in box over the clone: " + boxTitle);
                            broker.Kill();
                            if (found == null) found = "Windows 提示登录账号或密码无效";
                        }
                    }
                }
                catch (Exception ex) { Log("Windows sign-in box not closed: " + ex.Message); }
                return true;
            }
            if (owner != self || window == form || !IsWindowVisible(window)) return true;
            var name = new StringBuilder(64);
            GetClassName(window, name, name.Capacity);
            if (name.ToString() != "#32770") return true;
            var caption = new StringBuilder(256);
            GetWindowText(window, caption, caption.Capacity);
            if (caption.ToString() == Title) return true;  // the clone's own message
            var text = new StringBuilder();
            EnumChildWindows(window, delegate (IntPtr child, IntPtr unused)
            {
                var childClass = new StringBuilder(64);
                GetClassName(child, childClass, childClass.Capacity);
                if (childClass.ToString() != "Static") return true;
                var line = new StringBuilder(1024);
                GetWindowText(child, line, line.Capacity);
                if (line.Length > 0) text.Append(text.Length > 0 ? " " : "").Append(line.ToString().Replace("\r", "").Replace("\n", " "));
                return true;
            }, IntPtr.Zero);
            string said = caption + "：" + text;
            Log("closed Remote Desktop box: " + said);
            if (found == null) found = text.ToString();
            PostMessage(window, 0x0010, IntPtr.Zero, IntPtr.Zero);  // WM_CLOSE
            return true;
        }, IntPtr.Zero);
        return found;
    }

    static bool ReadSaved(out string account, out string password)
    {
        account = password = null;
        IntPtr pointer;
        if (!CredRead(SavedTarget, CredTypeGeneric, 0, out pointer)) return false;
        try
        {
            var credential = (Credential)Marshal.PtrToStructure(pointer, typeof(Credential));
            if (credential.CredentialBlobSize <= 0 || string.IsNullOrEmpty(credential.UserName)) return false;
            account = credential.UserName;
            password = Marshal.PtrToStringUni(credential.CredentialBlob, credential.CredentialBlobSize / 2);
            return true;
        }
        finally { CredFree(pointer); }
    }

    static void Save(string account, string password)
    {
        IntPtr blob = Marshal.StringToCoTaskMemUni(password);
        try
        {
            var credential = new Credential
            {
                Type = CredTypeGeneric,
                TargetName = SavedTarget,
                Comment = "bd2-auto 桌面分身登录密码",
                CredentialBlobSize = password.Length * 2,
                CredentialBlob = blob,
                Persist = CredPersistLocalMachine,
                UserName = account,
            };
            Log(CredWrite(ref credential, 0) ? "password saved in Credential Manager" : "saving password failed, error " + Marshal.GetLastWin32Error());
        }
        finally { Marshal.ZeroFreeCoTaskMemUnicode(blob); }
    }

    internal static void ForgetSaved()
    {
        if (CredDelete(SavedTarget, CredTypeGeneric, 0)) Log("saved password deleted");
    }

    // What the sign-in box says above the password: which password it wants
    // for this account (players asked 「是电脑密码还是什么密码？」, 2026-12-03).
    internal static string PasswordHint(string account)
    {
        if (IsMicrosoftAccount(NormalizeAccount(account)))
            return "这台电脑使用 Microsoft 账号登录：请输入微软账号密码（登录 account.microsoft.com 的密码），而不是开机 PIN。";
        return "请输入该 Windows 账号的登录密码（开机登录密码），而不是 PIN。若电脑未设置密码，需先设置密码后才能使用分身。";
    }

    // Windows' own sign-in box, plain user name and password (no PIN tile),
    // with a 「记住」 box. False when cancelled. authError 1326 asks again
    // after Windows said the password is wrong, with Windows' own red text.
    static bool PromptCredentials(IntPtr parent, ref string account, out string password, out bool save,
        int authError = 0, string note = null)
    {
        password = null;
        save = false;
        var info = new CredUiInfo
        {
            hwndParent = parent,
            pszCaptionText = Title,
            pszMessageText = (note != null ? note + "\n" : "") + PasswordHint(account) +
                             "\n勾选「记住」后，下次打开分身无需再次输入。",
        };
        info.cbSize = Marshal.SizeOf(typeof(CredUiInfo));
        int inSize = 0;
        IntPtr inBuffer = IntPtr.Zero;
        CredPackAuthenticationBuffer(CredPackGenericCredentials, account, "", IntPtr.Zero, ref inSize);
        if (inSize > 0)
        {
            inBuffer = Marshal.AllocCoTaskMem(inSize);
            if (!CredPackAuthenticationBuffer(CredPackGenericCredentials, account, "", inBuffer, ref inSize))
            {
                Marshal.FreeCoTaskMem(inBuffer);
                inBuffer = IntPtr.Zero;
                inSize = 0;
            }
        }
        uint package = 0;
        IntPtr outBuffer;
        uint outSize;
        bool saveBox = true;
        int result = CredUIPromptForWindowsCredentials(ref info, authError, ref package, inBuffer, (uint)inSize,
            out outBuffer, out outSize, ref saveBox, CreduiwinGeneric | CreduiwinCheckbox);
        if (inBuffer != IntPtr.Zero) Marshal.FreeCoTaskMem(inBuffer);
        if (result != 0)
        {
            Log("sign-in box closed, result " + result);  // 1223 = cancelled
            return false;
        }
        try
        {
            var user = new StringBuilder(1024);
            var domain = new StringBuilder(1024);
            var secret = new StringBuilder(1024);
            int userSize = user.Capacity, domainSize = domain.Capacity, secretSize = secret.Capacity;
            if (!CredUnPackAuthenticationBuffer(0, outBuffer, outSize, user, ref userSize, domain, ref domainSize, secret, ref secretSize))
            {
                Log("sign-in box: unpack failed, error " + Marshal.GetLastWin32Error());
                return false;
            }
            if (user.Length > 0)
                account = domain.Length > 0 ? domain + "\\" + user : user.ToString();
            password = secret.ToString();
            save = saveBox;
            if (password.Length == 0)
            {
                // Windows never lets an account without a password sign in to the clone.
                Log("sign-in box: empty password");
                Tell("桌面分身需要使用 Windows 账号密码登录，本次未输入密码。\n" +
                     "如果该账号尚未设置密码，请先前往「设置 > 账户 > 登录选项 > 密码」添加密码，再使用桌面分身。");
            }
            return password.Length > 0;
        }
        finally
        {
            Marshal.Copy(new byte[outSize], 0, outBuffer, (int)outSize);
            Marshal.FreeCoTaskMem(outBuffer);
        }
    }

    static bool SignOutChild(bool move, string moveUri)
    {
        System.Threading.Interlocked.Increment(ref sweepGeneration);
        if (!lease.SignOut()) return false;
        Log("requested sign-out of verified child " + lease.Session);
        if (move && moveUri != null)
        {
            // A successful asynchronous request is not evidence that Windows is idle.
            DateTime until = DateTime.UtcNow.AddSeconds(60);
            while (DateTime.UtcNow < until)
            {
                uint? current = CloneGuard.Current();
                if (!current.HasValue)
                {
                    using (var moveGate = CloneGuard.Maintenance())
                    {
                        moveGate.CheckIdle();
                        OpenOnDesktop(moveUri);
                    }
                    return true;
                }
                if (current != lease.Session) break;
                System.Threading.Thread.Sleep(250);
            }
            Log("move cancelled: child session not clear");
            return false;
        }
        return true;
    }

    // 搬回桌面: the game in the clone is gone after sign-out; open it again on
    // the user's desktop through Explorer, so it starts as a normal user even
    // when this viewer runs as Administrator.
    static void OpenOnDesktop(string uri)
    {
        System.Threading.Thread.Sleep(3000);
        Log("opening on the desktop: " + uri);
        System.Diagnostics.Process.Start("explorer.exe", "\"" + uri + "\"");
    }

    // X asks how to end the clone: 直接关闭 or 切回主桌面.
    static string AskClose(Form owner, bool canMove)
    {
        string result = "cancel";
        using (var box = new Form
        {
            Text = "关闭桌面分身",
            FormBorderStyle = FormBorderStyle.FixedDialog,
            StartPosition = FormStartPosition.CenterParent,
            MinimizeBox = false,
            MaximizeBox = false,
            ShowInTaskbar = false,
            AutoScaleMode = AutoScaleMode.Font,
            AutoSize = true,
            AutoSizeMode = AutoSizeMode.GrowAndShrink,
            Font = new Font("Microsoft YaHei UI", 9.5f, FontStyle.Regular),
            Icon = owner != null && owner.Icon != null ? owner.Icon : SystemIcons.Application,
        })
        {
            float dpiScale = 1.0f;
            try
            {
                using (Graphics g = box.CreateGraphics())
                    dpiScale = Math.Max(1.0f, g.DpiX / 96.0f);
            }
            catch { }
            Func<int, int> px = v => (int)Math.Round(v * dpiScale);

            var root = new TableLayoutPanel
            {
                AutoSize = true,
                AutoSizeMode = AutoSizeMode.GrowAndShrink,
                ColumnCount = 1,
                RowCount = 2,
                Padding = new Padding(px(20), px(18), px(20), px(16)),
                Dock = DockStyle.Fill,
            };

            string body = canMove
                ? "确定要关闭桌面分身吗？\n\n" +
                  "· 直接关闭：同时退出分身内的游戏与脚本。\n" +
                  "· 切回主桌面：关闭分身并在当前桌面重新启动游戏。"
                : "确定要关闭桌面分身吗？\n\n关闭后将同时退出分身内的游戏与脚本。";

            var message = new Label
            {
                Text = body,
                AutoSize = true,
                MaximumSize = new Size(px(420), 0),
                Margin = new Padding(0, 0, 0, px(16)),
            };
            root.Controls.Add(message, 0, 0);

            var buttons = new FlowLayoutPanel
            {
                AutoSize = true,
                AutoSizeMode = AutoSizeMode.GrowAndShrink,
                FlowDirection = FlowDirection.RightToLeft,
                WrapContents = false,
                Dock = DockStyle.Fill,
                Margin = new Padding(0),
            };

            Button cancelBtn = null;
            Action<string, string, bool> add = (label, value, isCancel) =>
            {
                Size textSize = TextRenderer.MeasureText(label, box.Font);
                var button = new Button
                {
                    Text = label,
                    Size = new Size(Math.Max(px(96), textSize.Width + px(28)), Math.Max(px(32), textSize.Height + px(12))),
                    Margin = new Padding(px(8), 0, 0, 0),
                    UseVisualStyleBackColor = true,
                };
                button.Click += delegate { result = value; box.Close(); };
                buttons.Controls.Add(button);
                if (isCancel) cancelBtn = button;
            };

            // FlowDirection.RightToLeft places the first added button on the far right.
            add("取消", "cancel", true);
            if (canMove) add("切回主桌面", "move", false);
            add("直接关闭", "end", false);

            root.Controls.Add(buttons, 0, 1);
            box.Controls.Add(root);
            if (cancelBtn != null) box.CancelButton = cancelBtn;
            box.ShowDialog(owner);
        }
        Log("close asked: " + result);
        return result;
    }

    static bool IsElevated()
    {
        using (var identity = System.Security.Principal.WindowsIdentity.GetCurrent())
            return new System.Security.Principal.WindowsPrincipal(identity).IsInRole(
                System.Security.Principal.WindowsBuiltInRole.Administrator);
    }

    static void WriteLaunchResult(string text, string request = null)
    {
        Log(text.StartsWith("prepare ") ? "launch: preparing" : "launch: " + text);
        string nonce = request ?? launchNonce;
        if (nonce.Length != 0) text = nonce + " " + text;
        try { File.WriteAllText(launchResultPath, text, new UTF8Encoding(false)); }
        catch (Exception ex) { Log("launch result not written: " + ex.Message); }
    }

    // Starts EXE on the clone desktop as this same user, with no password,
    // through a one-off Task Scheduler task (BetterGI does the same in
    // Service/ChildSession/ChildSessionProcessLauncher.cs).
    static string LaunchInClone(string exe, string arguments, string directory)
    {
        if (!lease.Verify(true)) return "failed guard";
        uint id = lease.Session;
        foreach (var process in System.Diagnostics.Process.GetProcessesByName(Path.GetFileNameWithoutExtension(exe)))
        {
            using (process)
            {
                // Only this same program counts: another Python program open
                // in the clone is also pythonw. A path this viewer may not
                // read (an elevated tool seen from a non-elevated viewer)
                // still counts so a second copy is not started.
                try
                {
                    if (process.SessionId != (int)id) continue;
                    string path = null;
                    try { path = process.MainModule.FileName; }
                    catch { }
                    if (path == null ||
                        string.Equals(Path.GetFullPath(path), Path.GetFullPath(exe), StringComparison.OrdinalIgnoreCase))
                        return "running " + process.Id;
                }
                catch { }
            }
        }
        Type type = Type.GetTypeFromProgID("Schedule.Service");
        if (type == null) return "failed 此电脑的任务计划程序不可用";
        // Verify the new process in the target session. Keep arguments out of
        // a command shell and retry only the same executable at normal privilege.
        bool elevated = IsElevated();
        string name = Path.GetFileNameWithoutExtension(exe);
        if (StartInSession(type, exe, arguments, directory, id, elevated, name))
            return "started";
        if (elevated && lease.Verify(true))
        {
            Log("launch: retrying with normal privileges");
            if (StartInSession(type, exe, arguments, directory, id, false, name))
                return "started";
        }
        Log("launch: " + name + " never showed in the clone");
        return "failed 桌面分身内的程序未能启动";
    }

    // How long a start may take to show up as a process in the clone (Task
    // Scheduler starts it in well under a second when it works).
    const int ToolAppearSeconds = 15;

    // A process named NAME in session ID that started after SINCE.
    static bool ToolAppeared(string name, string expectedPath, uint id, DateTime since, int seconds)
    {
        DateTime until = DateTime.Now.AddSeconds(seconds);
        while (true)
        {
            foreach (var process in System.Diagnostics.Process.GetProcessesByName(name))
            {
                using (process)
                {
                    try
                    {
                        if (process.SessionId != (int)id) continue;
                        if (process.StartTime < since) continue;
                        string path = process.MainModule.FileName;
                        if (!String.Equals(Path.GetFullPath(path), Path.GetFullPath(expectedPath),
                            StringComparison.OrdinalIgnoreCase)) continue;
                        Log("launch: up in the clone, pid " + process.Id);
                        return true;
                    }
                    catch { }
                }
            }
            if (DateTime.Now >= until) return false;
            System.Threading.Thread.Sleep(250);
        }
    }

    // One start of EXE in session ID through a one-off Task Scheduler task;
    // true when a process named TOOL showed there.  The task is kept until
    // then (or the wait is over) and deleted after; when nothing showed, its
    // state and last result go to viewer.log.
    static bool StartInSession(Type type, string exe, string arguments, string directory, uint id, bool elevated, string tool)
    {
        string taskName = "bd2-auto-clone-desktop-launch-" + Guid.NewGuid().ToString("N");
        string user;
        using (var identity = System.Security.Principal.WindowsIdentity.GetCurrent())
            user = identity.Name;
        dynamic scheduler = Activator.CreateInstance(type);
        scheduler.Connect();
        dynamic folder = scheduler.GetFolder("\\");
        dynamic task = scheduler.NewTask(0);
        task.RegistrationInfo.Author = "bd2-auto";
        task.RegistrationInfo.Description = "桌面分身：在分身里打开工具（开完就删）";
        task.Settings.Enabled = true;
        task.Settings.Hidden = true;
        task.Settings.AllowDemandStart = true;
        task.Settings.DisallowStartIfOnBatteries = false;
        task.Settings.StopIfGoingOnBatteries = false;
        task.Settings.ExecutionTimeLimit = "PT0S";
        // Task Scheduler starts programs below normal priority unless told otherwise.
        task.Settings.Priority = 4;
        task.Principal.UserId = user;
        task.Principal.LogonType = 3;  // TASK_LOGON_INTERACTIVE_TOKEN
        // The tool needs Administrator to start the game, and "Run as
        // administrator" does not work inside the clone, so an elevated viewer
        // starts it elevated (TASK_RUNLEVEL_HIGHEST) first.
        task.Principal.RunLevel = elevated ? 1 : 0;
        // The tool also says in its own log whether it got Administrator (#110).
        Log("launch: run level " + (elevated ? "highest" : "limited") + ", " + Path.GetFileName(exe));
        dynamic action = task.Actions.Create(0);  // TASK_ACTION_EXEC
        action.Path = exe;
        action.Arguments = arguments ?? "";
        if (!string.IsNullOrEmpty(directory)) action.WorkingDirectory = directory;
        dynamic registeredTask = folder.RegisterTaskDefinition(taskName, task, 2, user, null, 3, null);  // TASK_CREATE
        try
        {
            DateTime since = DateTime.Now.AddSeconds(-1);
            if (!lease.Verify(true) || id != lease.Session) return false;
            registeredTask.RunEx(null, 4, (int)id, null);  // TASK_RUN_USE_SESSION_ID
            // Not deleted at once: kept until the start showed (or not).
            if (ToolAppeared(tool, exe, id, since, ToolAppearSeconds)) return lease.Verify(true);
            try
            {
                Log("launch task: state " + registeredTask.State + ", last result 0x" +
                    ((int)registeredTask.LastTaskResult).ToString("X"));
            }
            catch { }
            return false;
        }
        finally
        {
            try { folder.DeleteTask(taskName, 0); }
            catch (Exception ex) { Log("launch task not deleted: " + ex.Message); }
        }
    }

    // Windows starts the user's startup programs on the clone at sign-in (it
    // ignores a Remote Desktop start program for a child session, live
    // 2026-10-03).  Close them in that session only, from the moment of
    // sign-in, for 2 minutes: Windows tells us each process start, so nothing
    // polls (Leo picked this over changing a Windows setting and found
    // frequent polling too much).  The list (Run keys and Startup folders) is
    // written by the tool.
    static readonly string StartupListFile = Path.Combine(dataDir, "startup-programs.txt");
    static readonly string StartupTaskListFile = Path.Combine(dataDir, "startup-tasks.txt");
    static int sweepGeneration;

    static void StartStartupSweep(uint session)
    {
        var programs = new System.Collections.Generic.HashSet<string>(StringComparer.OrdinalIgnoreCase);
        try
        {
            foreach (string line in File.ReadAllLines(StartupListFile))
                if (line.Trim().Length > 0) programs.Add(line.Trim());
        }
        catch (Exception ex) { Log("startup sweep: no list (" + ex.Message + ")"); return; }
        // Started by Task Scheduler at sign-in (e.g. Google Play Games Notifier,
        // which only shows error SE102 on the clone): their parent is svchost.
        var taskPrograms = new System.Collections.Generic.HashSet<string>(StringComparer.OrdinalIgnoreCase);
        try
        {
            foreach (string line in File.ReadAllLines(StartupTaskListFile))
                if (line.Trim().Length > 0) taskPrograms.Add(line.Trim());
        }
        catch { }
        if (programs.Count == 0 && taskPrograms.Count == 0) return;
        int generation = System.Threading.Interlocked.Increment(ref sweepGeneration);
        // Only what the sign-in started: a browser the game's launcher opens
        // (e.g. a Google login) is also on the list but must stay.  Children
        // of a closed one go too (Discord's updater starts Discord itself).
        var closed = new System.Collections.Generic.HashSet<int>();
        Func<int, int> parentOf = delegate (int pid)
        {
            try
            {
                using (var searcher = new System.Management.ManagementObjectSearcher(
                    "SELECT ParentProcessId FROM Win32_Process WHERE ProcessId=" + pid))
                    foreach (System.Management.ManagementObject row in searcher.Get())
                        return Convert.ToInt32(row["ParentProcessId"]);
            }
            catch { }
            return -1;
        };
        Func<int, string> commandLineOf = delegate (int pid)
        {
            try
            {
                using (var searcher = new System.Management.ManagementObjectSearcher(
                    "SELECT CommandLine FROM Win32_Process WHERE ProcessId=" + pid))
                    foreach (System.Management.ManagementObject row in searcher.Get())
                        return Convert.ToString(row["CommandLine"]) ?? "";
            }
            catch { }
            return "";
        };
        Func<int, bool, bool> startedBySignIn =delegate (int parent, bool fromTask)
        {
            if (parent <= 0) return false;
            lock (closed) if (closed.Contains(parent)) return true;
            try
            {
                using (var p = System.Diagnostics.Process.GetProcessById(parent))
                {
                    string name = p.ProcessName.ToLowerInvariant();
                    if (name == "explorer" || name == "userinit") return true;
                    return fromTask && (name == "svchost" || name == "taskhostw");
                }
            }
            catch { return false; }
        };
        Action<int, int> check = delegate (int pid, int parent)
        {
            try
            {
                using (var process = System.Diagnostics.Process.GetProcessById(pid))
                {
                    if (process.SessionId != (int)session) return;
                    bool child;
                    lock (closed) child = closed.Contains(parent);
                    string path = process.MainModule.FileName;
                    bool fromTask = taskPrograms.Contains(path);
                    if (!child && !programs.Contains(path) && !fromTask) return;
                    if (parent < 0) parent = parentOf(pid);
                    if (!startedBySignIn(parent, fromTask)) return;
                    // The game's own start (Play Games' bootstrapper with a
                    // googleplaygames:// link) is the same exe as its sign-in task.
                    if (fromTask && commandLineOf(pid).Contains("://")) return;
                    if (generation != sweepGeneration || !lease.Verify(true) || lease.Session != session) return;
                    lock (closed) closed.Add(pid);
                    Log("startup sweep: closing " + Path.GetFileName(path) + " in session " + session);
                    var kill = new System.Diagnostics.ProcessStartInfo("taskkill", "/T /F /PID " + pid)
                    { UseShellExecute = false, CreateNoWindow = true };
                    System.Diagnostics.Process.Start(kill);
                }
            }
            catch { }
        };
        var thread = new System.Threading.Thread(delegate ()
        {
            // Win32_ProcessStartTrace is instant but needs admin; a column list
            // there is rejected ("Invalid parameter", live 2026-10-04), so SELECT *.
            // Without admin, Win32_Process creation events (polled each second).
            System.Management.ManagementEventWatcher watcher = null;
            try
            {
                watcher = new System.Management.ManagementEventWatcher(
                    new System.Management.WqlEventQuery("SELECT * FROM Win32_ProcessStartTrace"));
                watcher.EventArrived += delegate (object sender, System.Management.EventArrivedEventArgs e)
                {
                    try
                    {
                        if (Convert.ToInt32(e.NewEvent["SessionID"]) == (int)session)
                            check(Convert.ToInt32(e.NewEvent["ProcessID"]),
                                  Convert.ToInt32(e.NewEvent["ParentProcessID"]));
                    }
                    catch { }
                };
                watcher.Start();
            }
            catch (Exception ex)
            {
                if (watcher != null) { try { watcher.Dispose(); } catch { } }
                watcher = null;
                Log("startup sweep: start trace unavailable (" + ex.Message + "), polling creations");
                try
                {
                    watcher = new System.Management.ManagementEventWatcher(
                        new System.Management.WqlEventQuery(
                            "SELECT * FROM __InstanceCreationEvent WITHIN 1 WHERE TargetInstance ISA 'Win32_Process'"));
                    watcher.EventArrived += delegate (object sender, System.Management.EventArrivedEventArgs e)
                    {
                        try
                        {
                            var target = (System.Management.ManagementBaseObject)e.NewEvent["TargetInstance"];
                            if (Convert.ToInt32(target["SessionId"]) == (int)session)
                                check(Convert.ToInt32(target["ProcessId"]),
                                      Convert.ToInt32(target["ParentProcessId"]));
                        }
                        catch { }
                    };
                    watcher.Start();
                }
                catch (Exception ex2)
                {
                    watcher = null;
                    Log("startup sweep: no process-start events (" + ex2.Message + ")");
                }
            }
            // Whatever started before the watcher was listening.
            foreach (var process in System.Diagnostics.Process.GetProcesses())
            {
                int pid = process.Id;
                process.Dispose();
                check(pid, -1);
            }
            DateTime start = DateTime.Now;
            while (generation == sweepGeneration && lease.Active && (DateTime.Now - start).TotalSeconds < 300)
                System.Threading.Thread.Sleep(1000);
            if (watcher != null)
            {
                try { watcher.Stop(); watcher.Dispose(); } catch { }
            }
            Log("startup sweep: done");
        });
        thread.IsBackground = true;
        thread.Start();
    }

    static void LaunchOnce(string exe, string arguments, string directory, NotifyIcon tray, string request = null)
    {
        string result;
        try { result = LaunchInClone(exe, arguments, directory); }
        catch (Exception ex) { result = "failed " + ex.Message; }
        WriteLaunchResult(result, request);
        if (result.StartsWith("failed") && tray != null)
            tray.ShowBalloonTip(8000, Title, "无法在分身内自动启动程序，请在分身窗口中手动打开。", ToolTipIcon.Warning);
    }

    // Disconnect codes that mean the clone could not be reached at all, so no
    // sign-in was tried and the password is not the problem: 260 / 1288 name
    // lookup, 264 timeout, 516 connect failed, 520 host not found, 772 / 1028 /
    // 2308 connection dropped. Same list as CONNECT_FAILURES in clone_desktop.py.
    // A player got 516 with Windows' text about remote access being off and the
    // PC being off (B站 2026-10-14), and the old message only talked about the
    // password.
    static readonly int[] ConnectFailures = { 260, 264, 516, 520, 772, 1028, 1288, 2308 };

    internal static bool IsConnectFailure(int reason)
    {
        return Array.IndexOf(ConnectFailures, reason) >= 0;
    }

    // The clone is a Remote Desktop session of this PC to itself, so it needs
    // Windows' 「远端桌面服务」 (TermService). Optimisers and trimmed Windows
    // builds stop, disable or remove it. Started here when it is only stopped
    // (the viewer runs as Administrator; this lets no other PC in, Remote
    // Desktop itself stays off). Returns what to tell the player, or null.
    static string CheckRemoteDesktopService()
    {
        try
        {
            using (var service = new System.Management.ManagementObject("Win32_Service.Name='TermService'"))
            {
                service.Get();
                string mode = Convert.ToString(service["StartMode"]);
                string state = Convert.ToString(service["State"]);
                Log("remote desktop service: " + mode + ", " + state);
                if (mode == "Disabled")
                    return "Windows 的「远程桌面服务」已被禁用，桌面分身需要依赖它开启第二桌面。\n" +
                           "请返回程序点击「桌面分身运行」，再点击「帮我开启」。";
                if (state != "Running")
                {
                    lease.CheckNew();
                    object code = service.InvokeMethod("StartService", null);
                    Log("start remote desktop service => " + code);
                    for (int i = 0; i < 20; i++)
                    {
                        System.Threading.Thread.Sleep(500);
                        service.Get();
                        if (Convert.ToString(service["State"]) == "Running") break;
                    }
                    Log("remote desktop service now " + service["State"]);
                }
            }
        }
        catch (System.Management.ManagementException ex)
        {
            Log("remote desktop service: " + ex.ErrorCode + " " + ex.Message);
            if (ex.ErrorCode == System.Management.ManagementStatus.NotFound)
                return "这台电脑缺少 Windows 的「远程桌面服务」，无法使用桌面分身。\n" +
                       "常见于精简版 Windows 或使用过系统优化精简工具。请改用普通模式。";
        }
        catch (InvalidOperationException) { throw; }
        catch (Exception ex) { Log("remote desktop service check failed: " + ex.Message); }
        return null;
    }

    // Windows' own words for the last disconnect, for the log and the
    // first-logon error message.
    static string Describe(dynamic ocx, int reason)
    {
        if (reason < 0) return "（未返回原因）";
        uint extended = 0;
        try { extended = (uint)(int)ocx.ExtendedDisconnectReason; } catch { }
        try
        {
            string text = ocx.GetErrorDescription((uint)reason, extended);
            return text + "（代码 " + reason + "/" + extended + "）";
        }
        catch (Exception ex) { return "代码 " + reason + "/" + extended + "（" + ex.Message + "）"; }
    }

    [STAThread]
    static int Main(string[] args)
    {
        Directory.CreateDirectory(dataDir);
        string command = args.Length > 0 ? args[0] : "";
        if (command == "-check")
        {
            bool enabled = Enabled();
            Log("check: child sessions enabled = " + enabled);
            return enabled ? 0 : 1;
        }
        if (command == "-enable" || command == "-disable")
        {
            try
            {
                using (var guard = CloneGuard.Maintenance())
                {
                    bool want = command == "-enable";
                    guard.CheckIdle();
                    if (!WTSEnableChildSessions(want)) return 1;
                    bool enabled;
                    return WTSIsChildSessionsEnabled(out enabled) && enabled == want ? 0 : 1;
                }
            }
            catch (Exception ex) { Log("maintenance refused: " + ex.Message); return 1; }
        }
        string account = null, launchExe = null, launchArgs = "", launchDir = null, moveUri = null, iconPath = null;
        for (int i = 0; i < args.Length; i += 2)
        {
            if (i + 1 >= args.Length)
            {
                MessageBox.Show("参数缺少值：" + args[i], Title);
                return 2;
            }
            if (args[i] == "-user") account = args[i + 1];
            else if (args[i] == "-launch") launchExe = args[i + 1];
            else if (args[i] == "-args") launchArgs = args[i + 1];
            else if (args[i] == "-cwd") launchDir = args[i + 1];
            else if (args[i] == "-move") moveUri = args[i + 1];
            else if (args[i] == "-prepare")
            {
                Guid request;
                if (!Guid.TryParseExact(args[i + 1], "N", out request)) return 2;
                launchNonce = request.ToString("N");
            }
            else if (args[i] == "-icon") iconPath = args[i + 1];
            else
            {
                MessageBox.Show("无法识别的参数：" + args[i], Title);
                return 2;
            }
        }

        try
        {
            using (lease)
            {
                try { lease.Reserve(CloneGuard.Legacy); }
                catch (InvalidOperationException ex)
                {
                    if (ex.Message == CloneGuard.Busy && launchExe != null && ForwardLaunch()) return 0;
                    throw;
                }
                lease.CheckNew();
                // A modal password dialog can outlive the caller's ten-minute job.
                using (var expiry = new System.Threading.Timer(
                    _ => lease.ExpireUnconfirmed(), null, 600000, System.Threading.Timeout.Infinite))
                    return Run(account, launchExe, launchArgs, launchDir, moveUri, iconPath);
            }
        }
        catch (Exception ex)
        {
            string why = ex is InvalidOperationException ? ex.Message : CloneGuard.Unknown;
            Log("viewer refused: " + why);
            if (launchExe != null) WriteLaunchResult("failed guard " + why);
            else Tell(why);
            return 1;
        }
    }

    static int Run(string account, string launchExe, string launchArgs, string launchDir, string moveUri, string iconPath)
    {
        if (!Enabled())
        {
            if (launchExe != null) WriteLaunchResult("failed guard " + CloneGuard.Unknown);
            lease.Dispose();
            MessageBox.Show("桌面分身尚未启用。\n请先运行一次 tools\\clone_desktop\\setup.ps1。", Title);
            return 1;
        }
        Application.EnableVisualStyles();
        string serviceProblem = CheckRemoteDesktopService();
        if (serviceProblem != null)
        {
            if (launchExe != null) WriteLaunchResult("failed 远程桌面服务不可用");
            lease.Dispose();
            Tell(serviceProblem);
            return 1;
        }
        string password = null;
        bool fromSaved = false, saveAfterLogin = false, savedRefused = false, noPassword = false;
        string savedAccount, savedPassword;
        // Windows' answer for the password, asked before the clone opens.
        int preCheck = -1;
        if (ReadSaved(out savedAccount, out savedPassword))
        {
            if (account == null) account = savedAccount;
            preCheck = CheckBeforeSignIn(NormalizeAccount(account), savedPassword);
            if (preCheck == 1326 && !IsMicrosoftAccount(NormalizeAccount(account)))
            {
                // Changed since it was saved: ask again instead of failing.
                Log("saved password refused by Windows, asking again");
                ForgetSaved();
                savedRefused = true;
            }
            else
            {
                fromSaved = true;
                password = savedPassword;
            }
        }
        if (password == null)
        {
            if (account == null) account = DefaultAccount();
            int authError = 0;
            string note = savedRefused ? "记住的密码已失效（可能更改过密码），请重新输入。" : null;
            for (int tries = 1; ; tries++)
            {
                lease.CheckNew();
                if (!PromptCredentials(IntPtr.Zero, ref account, out password, out saveAfterLogin, authError, note))
                {
                    if (launchExe != null) WriteLaunchResult("failed 未输入密码");
                    return 1;
                }
                lease.CheckNew();
                string target = NormalizeAccount(account);
                preCheck = CheckBeforeSignIn(target, password);
                if (preCheck != 1326) break;
                // Every password is wrong for an account without one.
                if (tries == 1 && HasNoPassword(target)) { noPassword = true; break; }
                // A few tries only: wrong passwords can lock the account.
                if (tries >= MaxPasswordTries) break;
                authError = 1326;
                note = "密码错误，请重新输入（第 " + (tries + 1) + " 次，共 " + MaxPasswordTries + " 次）。";
            }
        }
        lease.CheckNew();
        string typed = account;
        account = NormalizeAccount(account);
        Log("viewer start, account=" + (IsMicrosoftAccount(account) ? "Microsoft" : "Windows") +
            (typed != account ? " (normalized)" : "") + (fromSaved ? " (saved password)" : ""));
        if (noPassword || StopsBeforeSignIn(account, preCheck))
        {
            // Windows already said the clone cannot sign in with these: say
            // why now, without opening a clone window that only fails.
            Log("not opening the clone, sign-in check error " + preCheck + (noPassword ? " (account has no password)" : ""));
            if (launchExe != null) WriteLaunchResult("failed 未能登录分身");
            lease.Dispose();
            Tell(noPassword ? NoPasswordText
                 : preCheck == 1326 ? WrongPasswordText(account, false)
                 : "登录桌面分身失败。\n\n" + SignInProblem(preCheck) + "\n账号：" + account);
            return 1;
        }
        PrepareSignIn();
        Size desktopSize = new Size(1920, 1080);
        bool native = true;
        int fps = 60;
        try
        {
            string[] display = File.ReadAllText(Path.Combine(dataDir, "display.txt")).Trim().Split(' ');
            if (display.Length == 3)
            {
                if (display[0] == "1440") desktopSize = new Size(2560, 1440);
                if (display[0] == "1080") desktopSize = new Size(1920, 1080);
                native = display[1] != "fit";
                int value;
                if (int.TryParse(display[2], out value) &&
                    (value == 30 || value == 60 || value == 90 || value == 120)) fps = value;
            }
        }
        catch (IOException) { Log("display settings unavailable, using defaults"); }
        catch (UnauthorizedAccessException) { Log("display settings inaccessible"); }
        Rectangle area = Screen.PrimaryScreen.WorkingArea;
        Size limit = new Size(Math.Max(640, area.Width - 36), Math.Max(360, area.Height - 64));
        Size clientSize = FitDisplay(desktopSize, limit, true);
        var form = new Form { Text = WindowTitlePrefix + "（正在连接...）", ClientSize = clientSize, ShowIcon = true };
        Log("viewer desktop=" + desktopSize.Width + "x" + desktopSize.Height + ", client=" + clientSize.Width + "x" + clientSize.Height);
        Icon icon = LoadAppIcon(iconPath);
        form.Icon = icon;
        ApplyWindowIcons(form, iconPath);
        form.Show();
        form.Activate();
        var tray = new NotifyIcon { Icon = icon, Visible = true, Text = Title };

        form.BackColor = Color.Black;
        var rdp = new RdpBox { Size = clientSize };
        form.Controls.Add(rdp);
        rdp.CreateControl();
        dynamic ocx = rdp.Ocx;
        Action layoutViewer = delegate
        {
            if (form.WindowState == FormWindowState.Minimized || form.ClientSize.Width <= 0 ||
                form.ClientSize.Height <= 0) return;
            Size available = form.ClientSize;
            Size size = FitDisplay(desktopSize, available, native);
            rdp.Bounds = new Rectangle((available.Width - size.Width) / 2,
                (available.Height - size.Height) / 2, size.Width, size.Height);
            try { ocx.AdvancedSettings2.SmartSizing = size != desktopSize; }
            catch (Exception ex) { Log("SmartSizing: " + ex.GetType().Name); }
        };
        int viewerPid = System.Diagnostics.Process.GetCurrentProcess().Id;
        string lastDisplay = null;
        Action logDisplay = delegate
        {
            try
            {
                int state = ocx.Connected;
                int width = state == 1 ? (int)ocx.DesktopWidth : 0;
                int height = state == 1 ? (int)ocx.DesktopHeight : 0;
                int depth = state == 1 ? (int)ocx.ColorDepth : 0;
                int dpi;
                using (Graphics g = form.CreateGraphics()) dpi = (int)g.DpiX;
                string snapshot = string.Join(" ", new int[] { viewerPid, state, width, height,
                    form.ClientSize.Width, form.ClientSize.Height, rdp.Width, rdp.Height,
                    dpi, depth, native ? 1 : 0, fps, desktopSize.Height });
                if (lastDisplay == snapshot) return;
                File.WriteAllText(Path.Combine(dataDir, "display-status.txt"), snapshot);
                lastDisplay = snapshot;
                Log("display state=" + state + ", mode=" + (native ? "native" : "fit") +
                    ", session=" + width + "x" + height + ", depth=" + depth +
                    ", client=" + form.ClientSize + ", viewport=" + rdp.Size + ", dpi=" + dpi +
                    ", scale=" + (width > 0 ? ((double)rdp.Width / width).ToString("P1") : "unknown"));
            }
            catch (Exception ex) { Log("display probe: " + ex.GetType().Name); }
        };
        form.ClientSizeChanged += delegate { layoutViewer(); };
        form.ResizeEnd += delegate { logDisplay(); };
        FormWindowState lastWindowState = form.WindowState;
        form.Resize += delegate
        {
            if (lastWindowState == form.WindowState) return;
            lastWindowState = form.WindowState;
            if (lastWindowState == FormWindowState.Minimized) return;
            layoutViewer();
            logDisplay();
        };

        bool closingForReal = false, askingClose = false;
        bool loginRejected = false, lost = false;
        string failure = null;
        Action<string> abandon = reason =>
        {
            failure = reason;
            closingForReal = true;
            lease.Dispose();
            form.Close();
        };
        bool everConnected = false;
        bool launchPending = launchExe != null;
        DateTime connectedSince = DateTime.MaxValue;
        bool sweepStarted = false;
        int last = -1;
        DateTime? signInStarted = null;
        string rdpBoxText = null;
        // A Microsoft account was checked like runas just above: retry that
        // once after a refused sign-in only when it was accepted.
        bool microsoftRetried = !(IsMicrosoftAccount(account) && preCheck == 0);
        int microsoftCheck = IsMicrosoftAccount(account) ? preCheck : -1;
        var timer = new Timer { Interval = 2000 };
        var wallpaper = new WallpaperGuard();

        EventLogWatcher encoderWatch = null;
        Action connect = delegate
        {
            lease.CheckNew();
            signInStarted = DateTime.Now;
            NoteCredentialBoxes();
            try
            {
                ocx.Server = "localhost";
                ocx.UserName = account;
                ocx.AdvancedSettings2.ClearTextPassword = password;
                try { ocx.AdvancedSettings2.RDPPort = RdpPort(); } catch { }
                ocx.DesktopWidth = desktopSize.Width;
                ocx.DesktopHeight = desktopSize.Height;
                layoutViewer();
                const string policies = @"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services";
                Log("RDP policy targetFPS=" + fps + ", intervalMs=" +
                    PolicyValue(@"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations", "DWMFRAMEINTERVAL") +
                    ", hardwarePreferred=" + PolicyValue(policies, "AVCHardwareEncodePreferred") +
                    ", AVC444Preferred=" + PolicyValue(policies, "AVC444ModePreferred"));
                try { ocx.AdvancedSettings2.GrabFocusOnConnect = false; } catch { }
                try { ocx.ColorDepth = 32; } catch { }
                // Loopback needs no CPU compression.
                try { ocx.AdvancedSettings2.Compress = 0; } catch { }
                try { ocx.AdvancedSettings2.BitmapPeristence = 1; } catch { }
                try { ocx.AdvancedSettings7.VideoPlaybackMode = 1; } catch { }
                try { ocx.AdvancedSettings8.NetworkConnectionType = 6; } catch { }
                // 只影响本次分身连接。断线后保留窗口和日志，由用户决定何时关闭。
                try { ocx.AdvancedSettings3.EnableAutoReconnect = false; }
                catch (Exception ex) { Log("RDP auto-reconnect setting unavailable: " + ex.GetType().Name); }
                // Alt+Tab and other Windows keys go into the clone while its window has focus (as BetterGI).
                try { ocx.SecuredSettings2.KeyboardHookMode = 1; } catch { }
                try { ocx.AdvancedSettings7.EnableCredSspSupport = true; } catch { }
                object yes = true;
                ((IMsRdpExtendedSettings)rdp.Ocx).put_Property("ConnectToChildSession", ref yes);
                try
                {
                    object hw = true;
                    ((IMsRdpExtendedSettings)rdp.Ocx).put_Property("EnableHardwareMode", ref hw);
                }
                catch { }
                // Apply after the connection preset. Never request TS_PERF_DISABLE_WALLPAPER.
                try
                {
                    int flags = 0x00000180;
                    ocx.AdvancedSettings2.PerformanceFlags = flags & ~1;
                    Log("RDP performance flags applied: " + (int)ocx.AdvancedSettings2.PerformanceFlags);
                }
                catch (Exception ex) { Log("RDP performance flags: " + ex.GetType().Name); }
                Log("connecting");
                StopEncoderWatch(encoderWatch);
                encoderWatch = WatchEncoder();
                var source = rdp;
                if (!source.ReceivesEvents) throw new InvalidOperationException(CloneGuard.Unknown);
                object ticket = lease.Arm();
                source.Sink.Confirm = delegate
                {
                    if (source != rdp || closingForReal || source.Sink.LoginTime != DateTime.MinValue)
                        return false;
                    if (!signInStarted.HasValue || (DateTime.Now - signInStarted.Value).TotalSeconds >= 120
                        || !lease.Confirm(ticket))
                    {
                        loginRejected = true;
                        return false;
                    }
                    return true;
                };
                source.Sink.Disconnected = delegate
                {
                    lease.Disconnected(ticket);
                    if (source == rdp && lease.Confirmed) lost = true;
                };
                ocx.Connect();
            }
            catch (Exception ex)
            {
                Log("connect failed: " + ex.Message);
                failure = ex is InvalidOperationException ? ex.Message : CloneGuard.Unknown;
                lease.Dispose();
                loginRejected = true;
            }
        };

        Action show = delegate { form.Show(); form.WindowState = FormWindowState.Normal; form.Activate(); };
        // 最小化到托盘: no taskbar button while minimised with the setting on.
        bool tabHidden = false;
        Action followTray = delegate
        {
            if (form.WindowState == FormWindowState.Minimized && File.Exists(trayPath))
            {
                if (!TaskbarButton(form.Handle, false)) return;
                if (!tabHidden)
                {
                    tabHidden = true;
                    Log("window minimised to the tray");
                    if (!File.Exists(trayTipPath))
                    {
                        try { File.WriteAllText(trayTipPath, "1"); } catch { }
                        tray.ShowBalloonTip(5000, Title, "桌面分身已最小化至系统托盘并在后台继续运行，点击托盘图标可恢复窗口。", ToolTipIcon.Info);
                    }
                }
            }
            else if (tabHidden)
            {
                tabHidden = false;
                TaskbarButton(form.Handle, true);
                Log("window back on the taskbar");
            }
        };
        form.Deactivate += delegate { wallpaper.RequestRedraw(); };
        form.Resize += delegate
        {
            if (form.WindowState == FormWindowState.Minimized) wallpaper.RequestRedraw();
            try { followTray(); } catch (Exception ex) { Log("tray failed: " + ex.Message); }
        };
        var menu = new ContextMenuStrip();
        menu.Items.Add("显示窗口", null, delegate { show(); });
        menu.Items.Add("关闭桌面分身（退出游戏与工具）", null, delegate { form.Close(); });
        tray.ContextMenuStrip = menu;
        tray.DoubleClick += delegate { show(); };
        // One click opens it too (it may have no taskbar button, 最小化到托盘).
        tray.MouseClick += (sender, e) => { if (e.Button == MouseButtons.Left) show(); };
        tray.BalloonTipClicked += delegate { show(); };

        string acknowledgement = null;
        bool moveRequested = false;
        form.FormClosing += (sender, e) =>
        {
            if (askingClose) { e.Cancel = true; return; }
            if (!closingForReal)
            {
                askingClose = true;
                string answer;
                try { answer = e.CloseReason == CloseReason.UserClosing ? AskClose(form, moveUri != null) : "end"; }
                finally { askingClose = false; }
                if (answer == "cancel") { e.Cancel = true; return; }
                moveRequested = answer == "move";
            }
            closingForReal = true;
            timer.Stop();
            bool ended = false;
            if (lease.Confirmed)
            {
                try { ended = SignOutChild(moveRequested, moveUri); }
                catch (Exception ex) { Log("close failed: " + ex.Message); }
                if (!ended) failure = CloneGuard.Unknown;
            }
            lease.Dispose();
            if (acknowledgement != null)
            {
                try { File.WriteAllText(acknowledgement, ended ? "ok" : "refused"); }
                catch (Exception ex) { Log("close result: " + ex.Message); }
            }
            wallpaper.Check(true);
            tray.Visible = false;
            if (launchPending)
            {
                launchPending = false;
                WriteLaunchResult(failure == null ? "failed 分身窗口在登录前已关闭" : "failed guard " + failure);
            }
            Log("viewer closing (" + e.CloseReason + ")");
        };

        bool published = false;
        timer.Tick += delegate
        {
            if (closingForReal || askingClose) return;
            try
            {
                if (loginRejected || (!lease.Confirmed && signInStarted.HasValue &&
                    (DateTime.Now - signInStarted.Value).TotalSeconds >= 120))
                {
                    abandon(failure ?? CloneGuard.Unknown);
                    return;
                }
                if ((published || lease.Confirmed) && !lease.Verify(false))
                {
                    abandon(CloneGuard.Unknown);
                    return;
                }
                if (lease.Confirmed && lease.Active && !published)
                {
                    File.WriteAllText(endpointPath, lease.Endpoint());
                    published = true;
                    last = -1;
                }
                if (published)
                {
                    string nonce;
                    string action = lease.TakeRequest(dataDir, out nonce);
                    if (action == "end" || action == "move")
                    {
                        acknowledgement = Path.Combine(dataDir, "ack-" + nonce + ".txt");
                        moveRequested = action == "move";
                        closingForReal = true;
                        form.Close();
                        return;
                    }
                    if (action == "launch")
                    {
                        if (!launchPending && launchExe != null && lease.Verify(true))
                            LaunchOnce(launchExe, launchArgs, launchDir, tray, nonce);
                        else WriteLaunchResult("failed guard " + CloneGuard.Busy, nonce);
                    }
                }
                // While the first sign-in is still going (state 2), Windows
                // may ask again for the password in its own box. Elevated,
                // that box has no owner (live 2026-11-13), so it is found by
                // its class, process and session, and only if it is new.
                // Again every poll: the setting may have changed, and Windows
                // puts every button back when Explorer restarts.
                followTray();
                // 登录完成和断开可能落在两次轮询之间，不能再按首次登录失败处理。
                if (lease.Confirmed) everConnected = true;
                string boxText = CloseRdpDialogs(form.Handle, !everConnected && last == 2);
                if (boxText != null) rdpBoxText = boxText;
                int state = lost ? 0 : (int)ocx.Connected;  // 0 disconnected, 1 connected, 2 connecting
                logDisplay();
                if (state != last)
                {
                    string extra = "";
                    if (state == 0)
                        extra = " " + Describe(ocx, rdp.Sink.DisconnectReason);
                    if (state == 1)
                    {
                        if (published) extra = " child_session=" + lease.Session;
                    }
                    if (published || everConnected) wallpaper.RequestRedraw();
                    Log("state " + last + " -> " + state + extra);
                    last = state;
                    form.Text = WindowTitlePrefix + (state == 1 && published ? "（后台运行中，最小化不中断）" :
                        state != 0 ? "（正在连接...）" : everConnected ? "（连接已断开）" : "（未连接）");
                }
                if (state == 0 && lease.Active) { lease.Suspend(); lost = true; }
                if (lost && !lease.Verify(false)) { abandon(CloneGuard.Unknown); return; }
                if (state == 1 && !published) return;
                if (state == 1 && !lease.Verify(true)) { abandon(CloneGuard.Unknown); return; }
                if (state == 1 || everConnected) wallpaper.Check(false);
                if (state == 1)
                {
                    // The ticket was confirmed by LoginComplete and verified again above.
                    everConnected = true;
                    if (saveAfterLogin)
                    {
                        // Only a password that worked is kept.
                        saveAfterLogin = false;
                        Save(account, password);
                    }
                    if (connectedSince == DateTime.MaxValue)
                    {
                        connectedSince = DateTime.Now;
                        sweepStarted = false;
                    }
                    // Windows can name the clone's session a moment after it
                    // says connected (2K viewer.log 2026-12-04: 3 of 4 sign-ins
                    // logged no child_session and no sweep), so look again on
                    // each tick of the first minute instead of only once.
                    if (!sweepStarted && (DateTime.Now - connectedSince).TotalSeconds < 60)
                    {
                        uint sweepSession = lease.Session;
                        if (lease.Verify(true))
                        {
                            sweepStarted = true;
                            Log("startup sweep: start, session " + sweepSession);
                            StartStartupSweep(sweepSession);
                        }
                    }
                    // Give the clone's desktop a few seconds after sign-in before starting the tool.
                    DateTime login = rdp.Sink.LoginTime;
                    if (launchPending && login != DateTime.MinValue && (DateTime.Now - login).TotalSeconds >= 3)
                    {
                        launchPending = false;
                        LaunchOnce(launchExe, launchArgs, launchDir, tray);
                    }
                }
                else connectedSince = DateTime.MaxValue;
                if (state != 0) return;
                if (everConnected)
                {
                    // 只结束未交付的启动请求，不注销会话，也不重复启动已运行的程序。
                    if (launchPending)
                    {
                        launchPending = false;
                        WriteLaunchResult("failed disconnected");
                    }
                    return;
                }
                if (signInStarted.HasValue && (DateTime.Now - signInStarted.Value).TotalSeconds >= 5)
                {
                    // 对话框运行期间计时器仍可能触发，每次登录失败只处理一次。
                    signInStarted = null;
                    lease.CancelAttempt();
                    int reason = rdp.Sink.DisconnectReason;
                    string why = Describe(ocx, reason);
                    Log("first logon failed, not retrying: " + why);
                    if (IsConnectFailure(reason))
                    {
                        // Never reached the sign-in: keep a saved password.
                        if (launchPending) { launchPending = false; WriteLaunchResult("failed noconnect " + reason); }
                        lease.Dispose();
                        closingForReal = true;
                        // The folder path is shown as it is, never converted.
                        MessageBox.Show(
                            "无法连接桌面分身（并非密码问题）。\n\nWindows 说明：" + why +
                            "\n\n请依次尝试：" +
                            "\n1. 关闭当前窗口与程序，重新打开程序后再点击「桌面分身运行」。" +
                            "\n2. 重启电脑后再试（首次配置完成后通常需要重启生效）。" +
                            "\n3. 若使用过系统优化精简工具或安装过 RDP Wrapper，Windows 的「远程桌面服务」可能受损导致无法开启分身。" +
                            "\n\n如仍无法解决，请提供以下文件夹中的 viewer.log：\n" + dataDir,
                            Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                        closingForReal = true;
                        form.Close();
                        return;
                    }
                    if (!microsoftRetried && IsMicrosoftAccount(account))
                    {
                        // Once: have Windows check the Microsoft account
                        // password like runas, then sign in to the clone again.
                        microsoftRetried = true;
                        microsoftCheck = RefreshMicrosoftPassword(account, password);
                        Log("Microsoft account password check (as runas): " + (microsoftCheck == 0 ? "accepted, retrying the clone once" : "error " + microsoftCheck));
                        if (microsoftCheck == 0)
                        {
                            rdpBoxText = null;
                            // Give this attempt its own sink. Never accept events from the previous control.
                            rdp.Sink.Confirm = null;
                            rdp.Sink.Disconnected = null;
                            form.Controls.Remove(rdp);
                            rdp.Dispose();
                            rdp = new RdpBox { Size = clientSize };
                            form.Controls.Add(rdp);
                            rdp.CreateControl();
                            ocx = rdp.Ocx;
                            connect();
                            return;
                        }
                    }
                    int check = CheckSignIn(account, password);
                    // Windows checked the Microsoft account password itself: its answer counts.
                    if (microsoftCheck == 1326) check = 1326;
                    string problem = SignInProblem(check);
                    if (microsoftCheck == 0 && problem == null)
                        problem = "Windows 已向微软确认该密码正确，但桌面分身仍无法登录。\n" +
                                  "请按 Win+L 锁屏，在「登录选项」中选择钥匙图标，使用微软账号密码（非 PIN）登录一次电脑；" +
                                  "如仍不行请重启电脑后再打开桌面分身。";
                    Log("sign-in check: " + (check == 0 ? "Windows accepts this account and password" : "error " + check));
                    if (rdpBoxText != null) why = rdpBoxText + (why.StartsWith("（") ? why : "（" + why + "）");
                    // Only a password Windows itself rejects is forgotten.
                    if (fromSaved && check != 0 && problem == null) ForgetSaved();
                    if (launchPending) { launchPending = false; WriteLaunchResult("failed 未能登录分身"); }
                    lease.Dispose();
                    closingForReal = true;
                    if (problem != null || check == 0)
                    {
                        if (problem == null)
                            problem = "账号和密码均正确，但 Windows 不允许桌面分身使用此账号登录。\n" +
                                      "常见于公司或学校管理的电脑（使用公司或学校账号登录 Windows），此类电脑无法使用桌面分身，请改用普通模式。";
                        Tell("登录桌面分身失败。\n\n" + problem + "\n\nWindows 说明：" + why + "\n账号：" + account);
                        closingForReal = true;
                        form.Close();
                        return;
                    }
                    Tell(WrongPasswordText(account, fromSaved, why));
                    closingForReal = true;
                    form.Close();
                    return;
                }
            }
            catch (Exception ex)
            {
                Log("poll failed: " + ex.Message);
                abandon(CloneGuard.Unknown);
            }
        };
        timer.Start();

        // The Microsoft account password was already checked like runas
        // before this (CheckBeforeSignIn), so the player never sees Windows'
        // 「你的凭据不工作」 box (Leo 2026-11-30 「不能直接修好？」).
        connect();
        try { Application.Run(form); }
        finally
        {
            lease.Dispose();
            StopEncoderWatch(encoderWatch);
            tray.Visible = false;
            Log("viewer exit");
        }
        if (failure != null) { Tell(failure); return 1; }
        return 0;
    }
}
