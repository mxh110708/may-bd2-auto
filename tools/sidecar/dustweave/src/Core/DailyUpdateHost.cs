using System.Diagnostics;
using System.Reflection;
using Dustweave.Accounts;
namespace Dustweave;

// Shared by the application and the independent updater. These identities are
// deliberately identical to the existing account and automation ownership locks.
public static class DailyUpdateHost
{
    public static bool SelfUpdating => System.Reflection.Assembly.GetEntryAssembly()?.GetCustomAttributes<System.Reflection.AssemblyMetadataAttribute>()
        .Any(a => a.Key == "Dustweave.SelfUpdate" && a.Value == "true") == true;
    public static string InstallRoot => Path.GetDirectoryName(DailyApplication.ResolveLongPath(Environment.ProcessPath) ?? Environment.ProcessPath!)!;
    public static string DataRoot => DailyStoragePath.ResolveRoot(Environment.GetEnvironmentVariable("BD2_DAILY_DATA_ROOT") ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "BD2DailyAssistant"));
    // This is the explicitly selected update-cache boundary, not an install or
    // extraction descendant. Persist physical paths in jobs so the helper and
    // restarted host use the same cache. Never relax descendant/target checks.
    public static string UpdatesRoot(string root) => DailyStoragePath.ResolveRoot(Path.Combine(DailyStoragePath.ResolveRoot(root), "updates"));
    public static object DescribeUpdates(string root)
    {
        string path = Path.Combine(Path.GetFullPath(root), "updates");
        string? attributes = null, linkTarget = null, resolved = null, error = null;
        bool exists = false;
        try
        {
            try
            {
                var flags = File.GetAttributes(path); attributes = flags.ToString(); exists = true;
                if ((flags & FileAttributes.ReparsePoint) != 0) linkTarget = new DirectoryInfo(path).LinkTarget;
            }
            catch (FileNotFoundException) { }
            catch (DirectoryNotFoundException) { }
            resolved = UpdatesRoot(root);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or ArgumentException or System.Security.SecurityException)
        { error = e.Message; }
        return new { path, exists, attributes, linkTarget, resolved, error };
    }
    public static object DescribeExecutable(string? path = null)
    {
        string? raw = path ?? Environment.ProcessPath;
        string? resolved = DailyApplication.ResolveLongPath(raw);
        return new
        {
            fileName = string.IsNullOrWhiteSpace(raw) ? null : Path.GetFileName(raw),
            resolvedFileName = string.IsNullOrWhiteSpace(resolved) ? null : Path.GetFileName(resolved),
            matchesExpected = DailyApplication.IsExecutable(raw)
        };
    }
    public static void RecordError(string root, string operation, Exception error)
    {
        // A broken update-cache link must not also hide its own failure. This
        // bounded diagnostic is optional and lives outside the affected cache.
        try
        {
            string detail = error.ToString();
            DailyUpdateJson.Write(Path.Combine(DailyStoragePath.ResolveRoot(root), "update-error.json"),
                new { atUtc = DateTimeOffset.UtcNow, operation, errorType = error.GetType().FullName,
                    error = detail[..Math.Min(detail.Length, 65536)], executable = DescribeExecutable(), storage = DescribeUpdates(root) });
        }
        catch (Exception e) when (e is IOException or InvalidDataException or UnauthorizedAccessException or ArgumentException or System.Security.SecurityException) { }
    }
    public static void RecordDiagnostic<T>(string root, string path, T value)
    {
        try { DailyUpdateJson.Write(path, value); }
        catch (Exception error) when (error is IOException or InvalidDataException or UnauthorizedAccessException or System.Security.SecurityException)
        { RecordError(root, "diagnostic:" + Path.GetFileName(path), error); }
    }
    // Shared with cache maintenance; hold across downloads and the whole update/recovery transaction.
    public static IDisposable AcquireStorage(string root, bool exclusive = false)
    {
        root = DailyStoragePath.ResolveRoot(root);
        string path = Path.Combine(root, "cache-storage.lock");
        DailyStoragePath.RequireNoLinks(path);
        Directory.CreateDirectory(root);
        return new FileStream(path, FileMode.OpenOrCreate, FileAccess.Read, exclusive ? FileShare.None : FileShare.Read);
    }
    public static void RequireHost()
    {
        if (SandboxProcessScope.CurrentBox.Length != 0) throw new InvalidOperationException("updates.isolated_open");
    }
    public static bool HasIsolatedWindows()
    {
        RequireHost();
        var processes = Process.GetProcessesByName("Dustweave");
        try { return HasIsolatedWindows(processes, SandboxProcessScope.BoxOf); }
        finally { foreach (var process in processes) process.Dispose(); }
    }
    private static bool ProcessExited(Process process)
    {
        try { return process.HasExited; }
        catch (InvalidOperationException) { return true; }
        catch (System.ComponentModel.Win32Exception) { return false; }
    }
    internal static bool HasIsolatedWindows(IEnumerable<Process> processes, Func<int, string> boxOf)
    {
        foreach (var process in processes)
        {
            try
            {
                if (ProcessExited(process)) continue;
                if (boxOf(process.Id).Length != 0) return true;
            }
            // The outgoing host or plugin probe child can disappear after enumeration
            // or during the fallback module query. Ignore inspection errors only when
            // this process has exited; unreadable live windows still block updating.
            catch (Exception error) when (
                (error is ArgumentException or InvalidOperationException or IOException or System.ComponentModel.Win32Exception)
                && ProcessExited(process)) { }
        }
        return false;
    }
    public static IDisposable AcquireControl(string root)
    {
        string folder = Path.Combine(root, "tools"); Directory.CreateDirectory(folder);
        try { return new FileStream(Path.Combine(folder, "control.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
        catch (IOException error) { throw new InvalidOperationException("其他自动化正在运行或等待结算，请先停止该功能；无需关闭窗口。", error); }
    }
}
