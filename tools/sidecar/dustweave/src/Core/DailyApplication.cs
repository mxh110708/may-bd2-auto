using System.Runtime.InteropServices;

namespace Dustweave;

/// <summary>Product filenames change independently from persisted/shared ownership identities.</summary>
public static class DailyApplication
{
    public const string ExecutableName = "Dustweave.exe";
    // Shared with already installed versions; changing these would permit competing owners.
    public const string InstanceMutex = @"Local\BD2DailyAssistant-v1";
    public const string AccountMutex = @"Local\BD2AccountSessionManager-v1";
    public const string ElevationPipePrefix = "BD2Daily.Connect.";

    /// <summary>Expands Windows 8.3 short path components (e.g. DUSTWE~1.EXE -> Dustweave.exe)
    /// without dereferencing symlinks or directory junctions.</summary>
    public static string? ResolveLongPath(string? path)
    {
        if (string.IsNullOrWhiteSpace(path) || !OperatingSystem.IsWindows())
            return path;
        char[] buffer = new char[Math.Max(path.Length + 64, 512)];
        uint length = GetLongPathNameW(path, buffer, (uint)buffer.Length);
        if (length == 0)
            return path;
        if (length >= buffer.Length)
        {
            buffer = new char[length];
            length = GetLongPathNameW(path, buffer, (uint)buffer.Length);
            if (length == 0 || length >= buffer.Length)
                return path;
        }
        return new string(buffer, 0, (int)length);
    }

    public static bool IsExecutable(string? path)
    {
        if (string.IsNullOrWhiteSpace(path))
            return false;
        if (Path.GetFileName(path).Equals(ExecutableName, StringComparison.OrdinalIgnoreCase))
            return true;
        string? resolved = ResolveLongPath(path);
        return !string.IsNullOrWhiteSpace(resolved)
            && Path.GetFileName(resolved).Equals(ExecutableName, StringComparison.OrdinalIgnoreCase);
    }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern uint GetLongPathNameW(string lpszShortPath, [Out] char[] lpszLongPath, uint cchBuffer);
}
