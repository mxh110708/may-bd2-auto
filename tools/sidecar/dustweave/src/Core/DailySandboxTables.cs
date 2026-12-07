using System.Runtime.InteropServices;
using System.Security.Cryptography;
using Microsoft.Win32.SafeHandles;

namespace Dustweave;

/// <summary>Remove an idle sandbox's byte-identical Data/t design table overlay,
/// never the host table or manifest. Mirrors DailySandboxAudio's lease and SHA-256 checks.</summary>
internal static class DailySandboxTables
{
    internal const string RelativePrefix = "Data/t/";
    internal static readonly string RelativeRoot = Path.Combine("user", "current", "AppData", "LocalLow", "Gamfs", "BrownDust II", "Data", "t");
    internal static bool MatchesRelative(string relative) => relative.Replace('\\', '/').StartsWith(RelativePrefix, StringComparison.OrdinalIgnoreCase);
    internal static string TableFileName(string relative)
    {
        string normalized = relative.Replace('\\', '/');
        return normalized.StartsWith(RelativePrefix, StringComparison.OrdinalIgnoreCase) ? normalized[RelativePrefix.Length..] : "";
    }
    internal static DailySandboxAudio.Candidate[] Candidates(string overlay, CancellationToken token)
    {
        if (!Directory.Exists(overlay)) return [];
        int skipped = 0;
        return DailyCacheStorage.Files(overlay, token, ref skipped)
            .Select(f => (File: f, Rel: Path.GetRelativePath(overlay, f.Path).Replace('\\', '/')))
            .Where(x => !x.Rel.Contains('/') && DailySandboxGameData.TableName(x.Rel))
            .Select(x => new DailySandboxAudio.Candidate(RelativePrefix + x.Rel, x.File.Bytes, x.File.DiskBytes, x.File.Written))
            .OrderBy(c => c.Relative, StringComparer.Ordinal).ToArray();
    }

    [StructLayout(LayoutKind.Sequential)] struct Info
    {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Written;
        public uint Volume, SizeHigh, SizeLow, Links, IdHigh, IdLow;
    }
    [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern SafeFileHandle Open(string path, uint access, uint share, nint security, uint creation, uint flags, nint template);
    [DllImport("kernel32.dll", SetLastError = true)] [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle, out Info info);
    [DllImport("kernel32.dll", SetLastError = true)] [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool SetFileInformationByHandle(SafeFileHandle handle, int kind, ref uint value, uint size);

    static SafeFileHandle FileHandle(string path, bool remove)
    {
        DailyCacheStorage.NoLinks(path);
        var handle = Open(DailySandboxAudio.Native(path), 0x80000000u | (remove ? 0x10000u : 0), 1, 0, 3, 0x00200000 | 0x08000000, 0);
        if (handle.IsInvalid) { handle.Dispose(); throw new IOException("resource.file_busy"); }
        if (!GetFileInformationByHandle(handle, out var info) || info.Links != 1
            || (info.Attributes & (uint)(FileAttributes.Directory | FileAttributes.ReparsePoint | FileAttributes.Encrypted)) != 0)
        { handle.Dispose(); throw new IOException("resource.file_changed"); }
        return handle;
    }
    static byte[] Hash(FileStream file, CancellationToken token)
    {
        using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        byte[] buffer = new byte[128 * 1024]; int count;
        while ((count = file.Read(buffer)) > 0) { token.ThrowIfCancellationRequested(); hash.AppendData(buffer, 0, count); }
        return hash.GetHashAndReset();
    }
    static FileStream? ManifestLease(string source, string name)
    {
        string list = Path.Combine(source, ".gamedata_filelist");
        if (!File.Exists(list)) return null;
        var stream = new FileStream(FileHandle(list, false), FileAccess.Read);
        try
        {
            if (stream.Length > 4 * 1024 * 1024) { stream.Dispose(); return null; }
            using var reader = new StreamReader(stream, leaveOpen: true);
            while (reader.ReadLine() is { } line)
                if (line.Trim().Equals(name, StringComparison.OrdinalIgnoreCase)) return stream;
            stream.Dispose();
            return null;
        }
        catch { stream.Dispose(); throw; }
    }

    internal static long? Compare(string overlay, string source, DailySandboxAudio.Candidate candidate, bool remove, Func<bool> idle, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        string name = TableFileName(candidate.Relative);
        if (!OperatingSystem.IsWindows() || !DailySandboxGameData.TableName(name) || !idle()) return null;
        DailyCacheStorage.NoLinks(overlay); DailyCacheStorage.NoLinks(source);
        string localPath = Path.Combine(overlay, name), hostPath = Path.Combine(source, name);
        if (!File.Exists(localPath) || !File.Exists(hostPath) || !DailySandboxAudio.HostVisible(localPath)) return null;
        using var manifest = ManifestLease(source, name);
        if (manifest == null) return null;
        using var host = new FileStream(FileHandle(hostPath, false), FileAccess.Read);
        using var copy = new FileStream(FileHandle(localPath, remove), FileAccess.Read);
        if (host.Length == 0 || host.Length != candidate.Bytes || copy.Length != candidate.Bytes) return null;
        if (!Hash(host, token).AsSpan().SequenceEqual(Hash(copy, token))) return null;
        token.ThrowIfCancellationRequested();
        if (!idle() || !DailySandboxAudio.HostVisible(localPath)) return null;
        var current = new FileInfo(localPath);
        long stored = DailyStorageCompression.StoredBytes(current.FullName, current.Length, current.Attributes);
        if (!remove) return stored;
        uint disposition = 1;
        if (!SetFileInformationByHandle(copy.SafeFileHandle, 4, ref disposition, 4)) throw new IOException("resource.delete_deferred");
        return stored;
    }
}
