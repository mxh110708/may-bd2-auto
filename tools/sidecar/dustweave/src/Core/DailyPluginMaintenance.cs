namespace Dustweave;

public sealed partial class DailyPluginStore
{
    // One visible entry per plugin. Keep a failed/newly imported version from
    // displacing the selected, known-working version in the installed list.
    public static DailyInstalledPlugin[] DisplayVersions(DailyPluginSelection state) => state.Installed
        .GroupBy(p => p.Id, StringComparer.Ordinal)
        .Select(group => group.OrderByDescending(p => state.ActiveFingerprints.Contains(p.Fingerprint))
            .ThenByDescending(p => Version.Parse(p.Version)).ThenByDescending(p => p.InstalledUtc).First())
        .OrderByDescending(p => p.InstalledUtc).ToArray();

    // All readers share a lease; retirement must acquire it exclusively before
    // moving/deleting anything. Keep leases outside immutable package contents.
    public static IDisposable? AcquireUsage(DailyPluginInfo info)
    {
        if (string.IsNullOrEmpty(info.Root)) return null;
        string path = Path.TrimEndingDirectorySeparator(Path.GetFullPath(info.Root));
        var versions = Directory.GetParent(path);
        if (versions?.Name != "versions" || versions.Parent?.Name != "extensions" ||
            Path.GetFileName(path) != info.Fingerprint || !ValidHash(info.Fingerprint)) return null;
        string leases = Path.Combine(versions.Parent.FullName, "usage");
        NoLinks(leases); Directory.CreateDirectory(leases);
        string lease = Path.Combine(leases, info.Fingerprint + ".lock"); NoLinks(lease);
        var held = new FileStream(lease, FileMode.OpenOrCreate, FileAccess.Read, FileShare.Read);
        if (Directory.Exists(path)) return held;
        held.Dispose(); throw new IOException("plugins.changed");
    }

    // The replacement must be both selected and loaded in this host. Before a
    // restart, keep the old payload so the pinned session and rollback work.
    public void PruneSuperseded(DailyPluginInfo running)
    {
        if (!Directory.Exists(root)) return;
        using var guard = Lock();
        var state = Read();
        var confirmed = state.Installed.Where(p => state.ActiveFingerprints.Contains(p.Fingerprint) &&
            running.AllSelections.Any(r => r.Available && r.Id == p.Id && r.Fingerprint == p.Fingerprint) && Inspect(p).Available)
            .ToDictionary(p => p.Id, StringComparer.Ordinal);
        string retired = Path.Combine(root, "retired"); NoLinks(retired);
        foreach (var record in state.Installed.Where(p => !state.ActiveFingerprints.Contains(p.Fingerprint) &&
            confirmed.TryGetValue(p.Id, out var replacement) && Version.Parse(p.Version) <= Version.Parse(replacement.Version)).ToArray())
        {
            string original = PathFor(record.Fingerprint), destination = Path.Combine(retired, record.Fingerprint);
            try
            {
                string leases = Path.Combine(root, "usage"); NoLinks(leases); Directory.CreateDirectory(leases);
                string lease = Path.Combine(leases, record.Fingerprint + ".lock"); NoLinks(lease);
                using var exclusive = new FileStream(lease, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
                NoLinks(original); NoLinks(destination); Directory.CreateDirectory(retired);
                // A crash after the move is completed below on the next pass.
                bool moved = Directory.Exists(original);
                if (moved) Directory.Move(original, destination);
                var next = state with { Installed = state.Installed.Where(p => p.Fingerprint != record.Fingerprint).ToArray(),
                    Previous = state.Previous == record.Fingerprint ? null : state.Previous };
                try { Save(next); }
                catch { if (moved && !Directory.Exists(original)) Directory.Move(destination, original); throw; }
                state = next;
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException) { /* In use; retry on the next refresh/startup. */ }
        }
        string versions = Path.Combine(root, "versions"); NoLinks(versions);
        if (Directory.Exists(versions))
        foreach (string directory in Directory.EnumerateDirectories(versions))
        {
            string hash = Path.GetFileName(directory);
            if (!ValidHash(hash) || state.Installed.Any(p=>p.Fingerprint==hash)) continue;
            try
            {
                NoLinks(directory);
                string manifest = Path.Combine(directory, "plugin.json"); NoLinks(manifest);
                if (!File.Exists(manifest) || !Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(manifest))).Equals(hash, StringComparison.OrdinalIgnoreCase)) continue;
                string leases = Path.Combine(root, "usage"); NoLinks(leases); Directory.CreateDirectory(leases);
                string lease = Path.Combine(leases, hash + ".lock"); NoLinks(lease);
                using var exclusive = new FileStream(lease, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
                Directory.CreateDirectory(retired);
                string destination = Path.Combine(retired, hash); NoLinks(destination);
                Directory.Move(directory, destination);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or System.IO.InvalidDataException) { }
        }
        if (!Directory.Exists(retired)) return;
        foreach (string directory in Directory.EnumerateDirectories(retired))
        {
            string hash = Path.GetFileName(directory);
            if (!ValidHash(hash) || state.Installed.Any(p => p.Fingerprint == hash)) continue;
            try { CheckTree(directory); Directory.Delete(directory, recursive: true); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or System.IO.InvalidDataException) { /* A scanner may hold files briefly; retry later. */ }
        }
    }
    private static void CheckTree(string directory)
    {
        NoLinks(directory);
        foreach (string path in Directory.EnumerateFileSystemEntries(directory))
        {
            NoLinks(path);
            if (Directory.Exists(path)) CheckTree(path);
        }
    }
}
