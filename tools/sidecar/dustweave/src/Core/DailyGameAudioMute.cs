using System.Diagnostics;
using System.Runtime.InteropServices;

namespace Dustweave;

// Scoped per-process Windows Core Audio (WASAPI) mute for scheduled game launches.
// Never changes system master volume, never fails automation when no audio device
// exists, and records an opt-in receipt so a later normal launch restores volume
// only when Dustweave itself applied the mute.
public static class DailyGameAudioMute
{
    private sealed record MuteReceipt(bool AutoMuted, DateTimeOffset AtUtc);
    public sealed record AudioMuteAttempt(bool FoundSession, bool WasAlreadyMuted, bool Applied);

    private static readonly object ReceiptGate = new();
    private const int EDataFlowRender = 0;
    private const uint DeviceStateActive = 0x00000001;
    private const uint ClsCtxAll = 23;
    private static readonly Guid ClsidMmDeviceEnumerator = new("BCDE0395-E52F-467C-8E3D-C4579291692E");
    private static readonly Guid IidAudioSessionManager2 = new("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F");

    internal static string ReceiptPath(string root) => Path.Combine(root, "schedule-audio-mute.json");

    public static bool HasAutoMuteReceipt(string root)
    {
        if (string.IsNullOrWhiteSpace(root)) return false;
        lock (ReceiptGate)
            return DailyJson.TryRead<MuteReceipt>(ReceiptPath(root))?.AutoMuted == true;
    }

    internal static void RecordAutoMuted(string root)
    {
        if (string.IsNullOrWhiteSpace(root)) return;
        lock (ReceiptGate)
        {
            try { DailyJson.Write(ReceiptPath(root), new MuteReceipt(true, DateTimeOffset.UtcNow)); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException) { }
        }
    }

    internal static void ClearAutoMuted(string root)
    {
        if (string.IsNullOrWhiteSpace(root)) return;
        lock (ReceiptGate)
        {
            try
            {
                string path = ReceiptPath(root);
                if (File.Exists(path)) File.Delete(path);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException) { }
        }
    }

    public static AudioMuteAttempt TrySetProcessMute(int processId, bool mute)
    {
        if (!OperatingSystem.IsWindows() || processId <= 0)
            return new(false, false, false);

        object? enumeratorObj = null;
        IMMDeviceCollection? devices = null;
        bool found = false;
        bool allAlreadyTarget = true;
        bool applied = false;
        try
        {
            var type = Type.GetTypeFromCLSID(ClsidMmDeviceEnumerator);
            if (type == null) return new(false, false, false);
            enumeratorObj = Activator.CreateInstance(type);
            if (enumeratorObj is not IMMDeviceEnumerator enumerator) return new(false, false, false);
            if (enumerator.EnumAudioEndpoints(EDataFlowRender, DeviceStateActive, out devices) != 0 || devices == null)
                return new(false, false, false);
            if (devices.GetCount(out uint deviceCount) != 0) return new(false, false, false);

            for (uint d = 0; d < deviceCount; d++)
            {
                IMMDevice? device = null;
                object? managerObj = null;
                IAudioSessionEnumerator? sessionEnum = null;
                try
                {
                    if (devices.Item(d, out device) != 0 || device == null) continue;
                    Guid iid = IidAudioSessionManager2;
                    if (device.Activate(ref iid, ClsCtxAll, IntPtr.Zero, out managerObj) != 0 || managerObj is not IAudioSessionManager2 manager)
                        continue;
                    if (manager.GetSessionEnumerator(out sessionEnum) != 0 || sessionEnum == null) continue;
                    if (sessionEnum.GetCount(out int sessionCount) != 0) continue;

                    for (int s = 0; s < sessionCount; s++)
                    {
                        IAudioSessionControl? control = null;
                        try
                        {
                            if (sessionEnum.GetSession(s, out control) != 0 || control == null) continue;
                            if (control is not IAudioSessionControl2 control2) continue;
                            if (control2.GetProcessId(out uint pid) != 0 || pid != (uint)processId) continue;
                            if (control is not ISimpleAudioVolume volume) continue;
                            found = true;
                            bool wasMuted = false;
                            if (volume.GetMute(out wasMuted) != 0) continue;
                            if (wasMuted != mute)
                            {
                                allAlreadyTarget = false;
                                if (volume.SetMute(mute, Guid.Empty) == 0) applied = true;
                            }
                        }
                        finally { ReleaseCom(control); }
                    }
                }
                finally
                {
                    ReleaseCom(sessionEnum);
                    ReleaseCom(managerObj);
                    ReleaseCom(device);
                }
            }
            return new(found, found && allAlreadyTarget, applied);
        }
        catch (Exception error) when (error is COMException or InvalidCastException or PlatformNotSupportedException or UnauthorizedAccessException)
        {
            return new(found, found && allAlreadyTarget, applied);
        }
        finally
        {
            ReleaseCom(devices);
            ReleaseCom(enumeratorObj);
        }
    }

    public static void MuteProcessInBackground(string root, int processId, CancellationToken token = default)
    {
        if (!OperatingSystem.IsWindows() || processId <= 0) return;
        _ = Task.Run(async () =>
        {
            try { await WatchProcessMuteAsync(root, processId, mute: true, TimeSpan.FromSeconds(90), token).ConfigureAwait(false); }
            catch (OperationCanceledException) { }
        }, CancellationToken.None);
    }

    public static void RestoreIfScheduledMuted(string root, int processId, CancellationToken token = default)
    {
        if (!OperatingSystem.IsWindows() || processId <= 0 || !HasAutoMuteReceipt(root)) return;
        _ = Task.Run(async () =>
        {
            try { await WatchProcessMuteAsync(root, processId, mute: false, TimeSpan.FromSeconds(30), token).ConfigureAwait(false); }
            catch (OperationCanceledException) { }
        }, CancellationToken.None);
    }

    internal static async Task WatchProcessMuteAsync(string root, int processId, bool mute, TimeSpan limit, CancellationToken token, Func<int, bool, AudioMuteAttempt>? setter = null)
    {
        setter ??= TrySetProcessMute;
        var deadline = DateTimeOffset.UtcNow.Add(limit);
        bool sawSession = false;
        int followUpsLeft = 0;
        while (!token.IsCancellationRequested && DateTimeOffset.UtcNow < deadline)
        {
            if (!ProcessAlive(processId)) break;
            var attempt = setter(processId, mute);
            if (attempt.FoundSession)
            {
                if (mute && attempt.Applied && !attempt.WasAlreadyMuted) RecordAutoMuted(root);
                if (!mute)
                {
                    ClearAutoMuted(root);
                    return;
                }
                if (!sawSession)
                {
                    sawSession = true;
                    followUpsLeft = 3;
                }
                else if (--followUpsLeft <= 0)
                {
                    return;
                }
                await Task.Delay(followUpsLeft == 2 ? 1000 : 2500, token).ConfigureAwait(false);
                continue;
            }
            await Task.Delay(150, token).ConfigureAwait(false);
        }
    }

    public static IDisposable BeginScheduledLaunchScope(string root, bool enabled)
    {
        if (!enabled || !OperatingSystem.IsWindows()) return NoopScope.Instance;
        return new LaunchScope(root);
    }

    private sealed class NoopScope : IDisposable
    {
        public static readonly NoopScope Instance = new();
        public void Dispose() { }
    }

    private sealed class LaunchScope : IDisposable
    {
        private readonly CancellationTokenSource stop = new();
        private readonly HashSet<int> tracked = [];
        private readonly string root;

        public LaunchScope(string root)
        {
            this.root = root;
            foreach (int pid in CurrentGamePids()) tracked.Add(pid);
            _ = Task.Run(MonitorAsync, CancellationToken.None);
        }

        private async Task MonitorAsync()
        {
            while (!stop.IsCancellationRequested)
            {
                foreach (int pid in CurrentGamePids())
                {
                    if (tracked.Add(pid))
                        MuteProcessInBackground(root, pid, stop.Token);
                }
                try { await Task.Delay(150, stop.Token).ConfigureAwait(false); }
                catch (OperationCanceledException) { break; }
            }
        }

        private static int[] CurrentGamePids()
        {
            Process[] processes;
            try { processes = Process.GetProcessesByName("BrownDust II"); }
            catch { return []; }
            var ids = new List<int>(processes.Length);
            foreach (var p in processes)
            {
                try { if (!p.HasExited) ids.Add(p.Id); }
                catch { }
                finally { p.Dispose(); }
            }
            return ids.ToArray();
        }

        public void Dispose()
        {
            stop.Cancel();
            stop.Dispose();
        }
    }

    private static bool ProcessAlive(int processId)
    {
        try
        {
            using var process = Process.GetProcessById(processId);
            return !process.HasExited;
        }
        catch (ArgumentException) { return false; }
        catch (InvalidOperationException) { return false; }
    }

    private static void ReleaseCom(object? value)
    {
        if (value != null && Marshal.IsComObject(value))
            Marshal.FinalReleaseComObject(value);
    }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceEnumerator
    {
        [PreserveSig] int EnumAudioEndpoints(int dataFlow, uint dwStateMask, out IMMDeviceCollection ppDevices);
        [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice ppEndpoint);
    }

    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceCollection
    {
        [PreserveSig] int GetCount(out uint pcDevices);
        [PreserveSig] int Item(uint nDevice, out IMMDevice ppDevice);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDevice
    {
        [PreserveSig] int Activate(ref Guid iid, uint dwClsCtx, IntPtr pActivationParams, [MarshalAs(UnmanagedType.IUnknown)] out object ppInterface);
    }

    [ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionManager2
    {
        [PreserveSig] int GetAudioSessionControl(IntPtr audioSessionGuid, uint streamFlags, out IntPtr sessionControl);
        [PreserveSig] int GetSimpleAudioVolume(IntPtr audioSessionGuid, uint streamFlags, out ISimpleAudioVolume audioVolume);
        [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator sessionEnum);
    }

    [ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DDE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionEnumerator
    {
        [PreserveSig] int GetCount(out int sessionCount);
        [PreserveSig] int GetSession(int sessionCount, out IAudioSessionControl session);
    }

    [ComImport, Guid("F4B1A599-7266-4319-A8CA-E70ACB11E8CD"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionControl
    {
        [PreserveSig] int GetState(out int retVal);
        [PreserveSig] int GetDisplayName([MarshalAs(UnmanagedType.LPWStr)] out string retVal);
        [PreserveSig] int SetDisplayName([MarshalAs(UnmanagedType.LPWStr)] string value, [MarshalAs(UnmanagedType.LPStruct)] Guid eventContext);
        [PreserveSig] int GetIconPath([MarshalAs(UnmanagedType.LPWStr)] out string retVal);
        [PreserveSig] int SetIconPath([MarshalAs(UnmanagedType.LPWStr)] string value, [MarshalAs(UnmanagedType.LPStruct)] Guid eventContext);
        [PreserveSig] int GetGroupingParam(out Guid retVal);
        [PreserveSig] int SetGroupingParam([MarshalAs(UnmanagedType.LPStruct)] Guid @override, [MarshalAs(UnmanagedType.LPStruct)] Guid eventContext);
        [PreserveSig] int RegisterAudioSessionNotification(IntPtr newNotifications);
        [PreserveSig] int UnregisterAudioSessionNotification(IntPtr newNotifications);
    }

    [ComImport, Guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IAudioSessionControl2
    {
        [PreserveSig] int GetState(out int retVal);
        [PreserveSig] int GetDisplayName([MarshalAs(UnmanagedType.LPWStr)] out string retVal);
        [PreserveSig] int SetDisplayName([MarshalAs(UnmanagedType.LPWStr)] string value, [MarshalAs(UnmanagedType.LPStruct)] Guid eventContext);
        [PreserveSig] int GetIconPath([MarshalAs(UnmanagedType.LPWStr)] out string retVal);
        [PreserveSig] int SetIconPath([MarshalAs(UnmanagedType.LPWStr)] string value, [MarshalAs(UnmanagedType.LPStruct)] Guid eventContext);
        [PreserveSig] int GetGroupingParam(out Guid retVal);
        [PreserveSig] int SetGroupingParam([MarshalAs(UnmanagedType.LPStruct)] Guid @override, [MarshalAs(UnmanagedType.LPStruct)] Guid eventContext);
        [PreserveSig] int RegisterAudioSessionNotification(IntPtr newNotifications);
        [PreserveSig] int UnregisterAudioSessionNotification(IntPtr newNotifications);
        [PreserveSig] int GetSessionIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string retVal);
        [PreserveSig] int GetSessionInstanceIdentifier([MarshalAs(UnmanagedType.LPWStr)] out string retVal);
        [PreserveSig] int GetProcessId(out uint retVal);
        [PreserveSig] int IsSystemSoundsSession();
        [PreserveSig] int SetDuckingPreference([MarshalAs(UnmanagedType.Bool)] bool optOut);
    }

    [ComImport, Guid("87CE5498-68D6-44E5-9215-6DA47EF883D8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface ISimpleAudioVolume
    {
        [PreserveSig] int SetMasterVolume(float level, [MarshalAs(UnmanagedType.LPStruct)] Guid eventContext);
        [PreserveSig] int GetMasterVolume(out float level);
        [PreserveSig] int SetMute([MarshalAs(UnmanagedType.Bool)] bool mute, [MarshalAs(UnmanagedType.LPStruct)] Guid eventContext);
        [PreserveSig] int GetMute([MarshalAs(UnmanagedType.Bool)] out bool mute);
    }
}
