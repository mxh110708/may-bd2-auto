using System.Diagnostics;
using System.Text.Json.Nodes;
namespace Dustweave;

/// <summary>One shipped executable; helper modes still execute in separately bounded processes.</summary>
public static class DailyTools
{
    public const int Protocol = 1;
    public const string Marker = "utility-host.json";
    internal const string SidecarExecutableName = "MayBD2Sidecar.exe";
    public const string MissingAppFolderCode = "package.missing_app_folder";
    public const string MissingAppFolderMessage = "缺少程序同目录下的 app 文件夹（可能只将 Dustweave.exe 单独移到了桌面或其他目录）。请将 Dustweave.exe 放回完整解压目录中运行；如需桌面图标，请右键创建快捷方式。";
    public static bool IsPackagedHost()
    {
        var attributes = System.Reflection.Assembly.GetEntryAssembly()?
            .GetCustomAttributes(typeof(System.Reflection.AssemblyMetadataAttribute), false)
            .OfType<System.Reflection.AssemblyMetadataAttribute>();
        return attributes?.Any(a =>
            (a.Key == "Dustweave.SelfUpdate" && a.Value == "true") ||
            (a.Key == "Dustweave.PackageFlavor" && a.Value is "Portable" or "Lite")) == true;
    }
    internal static bool IsCurrentPackagedDirectory(string directory)
        => IsPackagedHost() && !string.IsNullOrWhiteSpace(directory) &&
           string.Equals(
               Path.TrimEndingDirectorySeparator(Path.GetFullPath(directory)),
               Path.TrimEndingDirectorySeparator(Path.GetFullPath(AppContext.BaseDirectory)),
               StringComparison.OrdinalIgnoreCase);
    public static bool MissingAppFolder(string directory) => MissingAppFolder(directory, knownPackagedHost: false);
    public static bool MissingAppFolder(string directory, bool knownPackagedHost)
    {
        if (string.IsNullOrWhiteSpace(directory)) return false;
        var current = Path.TrimEndingDirectorySeparator(Path.GetFullPath(directory));
        static bool HasMarker(string root) =>
            File.Exists(Path.Combine(root, "app", Marker)) || File.Exists(Path.Combine(root, Marker));
        if (HasMarker(current)) return false;
        var parent = Directory.GetParent(current);
        if (parent != null && HasMarker(parent.FullName)) return false;
        if (File.Exists(Path.Combine(current, "Dustweave.Core.dll")) ||
            File.Exists(Path.Combine(current, "flows", "collection-catalog.json")) ||
            DevelopmentExecutables.Values.Any(relative =>
                File.Exists(Path.Combine(current, relative)) ||
                File.Exists(Path.Combine(current, Path.GetFileName(relative)))))
            return false;
        return knownPackagedHost || File.Exists(Path.Combine(current, DailyApplication.ExecutableName));
    }
    public static FileNotFoundException MissingAppFolderException(string directory)
        => new(MissingAppFolderMessage, Path.Combine(Path.TrimEndingDirectorySeparator(Path.GetFullPath(directory)), "app", Marker));
    public static string RequirePackageFile(string directory, params string[] segments)
    {
        string package = PackageDirectory(directory);
        string path = Path.Combine([package, .. segments]);
        if (!File.Exists(path) && MissingAppFolder(package, IsCurrentPackagedDirectory(package)))
            throw MissingAppFolderException(package);
        return path;
    }
    public static string ExecutablePath(string package)
    {
        var directory = Path.TrimEndingDirectorySeparator(Path.GetFullPath(package));
        // The nested distribution has one launchable file at the installation root.
        if (Path.GetFileName(directory).Equals("app", StringComparison.OrdinalIgnoreCase) &&
            File.Exists(Path.Combine(directory, Marker)) && Directory.GetParent(directory) is { } parent)
            directory = parent.FullName;
        var sidecar = Path.Combine(directory, SidecarExecutableName);
        return File.Exists(sidecar) ? sidecar : Path.Combine(directory, DailyApplication.ExecutableName);
    }
    private static readonly IReadOnlyDictionary<string, string> DevelopmentExecutables = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["live"] = "connection/Dustweave.Connection.exe",
        ["minigame"] = "fishing-helper/Dustweave.ToolHost.exe",
        ["exporter"] = "trade-data/Dustweave.TableExporter.exe",
        ["diagnostics"] = "diagnostics/Dustweave.RuntimeCheck.exe"
    };
    public static bool Unified(string package)
    {
        string marker = Path.Combine(package, Marker);
        if (!File.Exists(marker))
            return false;
        var value = DailyJson.TryRead<JsonObject>(marker);
        if (value?["protocol"]?.GetValue<int>() != Protocol || !File.Exists(ExecutablePath(package)))
            throw new InvalidDataException("日常组件目录不完整，请重新完整解压新版工具。");
        return true;
    }
    public static bool Available(string package, string tool)
    {
        package = PackageDirectory(package);
        if (!DevelopmentExecutables.TryGetValue(tool, out var relative))
            throw new ArgumentException("Unknown daily utility: " + tool);
        return Unified(package) || File.Exists(Path.Combine(package, relative)) || File.Exists(Path.Combine(package, Path.GetFileName(relative)));
    }
    public static string PackageDirectory(string directory)
    {
        var current = Path.GetFullPath(directory);
        string? Resolve(string root)
        {
            // Installing over an older flat package can leave its marker and
            // specifications beside the executable. The current app payload
            // must win, including when called from an old connection directory.
            string payload = Path.Combine(root, "app");
            if (Unified(payload)) return payload;
            return Unified(root) ? root : null;
        }
        if (Resolve(current) is { } found)
            return found;
        var parent = Directory.GetParent(Path.TrimEndingDirectorySeparator(current));
        if (parent != null && Resolve(parent.FullName) is { } inherited)
            return inherited;
        return current;
    }
    public static ProcessStartInfo StartInfo(string package, string tool)
    {
        package = PackageDirectory(package);
        if (!DevelopmentExecutables.TryGetValue(tool, out var relative))
            throw new ArgumentException("Unknown daily utility: " + tool);
        var start = new ProcessStartInfo { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = package, RedirectStandardOutput = true, RedirectStandardError = true };
        if (Unified(package))
        {
            start.FileName = ExecutablePath(package);
            start.ArgumentList.Add("--utility");
            start.ArgumentList.Add(tool);
        }
        else
        {
            start.FileName = Path.Combine(package, relative);
            if (!File.Exists(start.FileName))
                start.FileName = Path.Combine(package, Path.GetFileName(relative));
            if (!File.Exists(start.FileName))
            {
                if (MissingAppFolder(package, IsCurrentPackagedDirectory(package)))
                    throw MissingAppFolderException(package);
                throw new FileNotFoundException("缺少日常执行组件，请使用完整解压的新版工具。", start.FileName);
            }
        }
        // Plugin changes apply after the host restarts. Preparation helpers must
        // use that host's pinned selection, not re-read a newer disk selection
        // and reject the daily module the still-running host just activated.
        var plugin = DailyPlugin.Current;
        DailyPlugin.PinEnvironment(start,plugin);
        return start;
    }
    public static string EvidenceSpec(string directory, string name)
    {
        string package = PackageDirectory(directory);
        return Path.Combine(package, Unified(package) ? "connection/specs" : "specs", name);
    }
}
