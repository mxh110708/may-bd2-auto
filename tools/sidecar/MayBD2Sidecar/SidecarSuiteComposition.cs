extern alias liveUtility;

using System.Security.Cryptography;
using BD2Daily;
using Dustweave;
using Dustweave.Compatibility;
using LiveEntry = liveUtility::Dustweave.Connection.LiveEntry;

namespace MayBD2Sidecar;

public static class SidecarSuiteComposition
{
    private const int MaxModuleBytes = 8 * 1024 * 1024;
    private static readonly SemaphoreSlim Compiler = new(1, 1);

    public static void Configure(bool inheritOwner = false)
    {
        DailySuiteOwner.Configure(inheritOwner);
        DailyHookCompiler.SuiteFingerprint = DailySuite.ConnectionFingerprint(
            typeof(SidecarSuiteComposition).Module.ModuleVersionId, DailyPlugin.Current.Fingerprint);
        DailySuite.Prepare = Prepare;
        DailySuite.PrepareModule = PrepareModule;
    }

    public static async Task<PreparedDailyHook> Prepare(string managed, Action<string> progress, CancellationToken cancel)
    {
        await Compiler.WaitAsync(cancel);
        try
        {
            string root = Path.GetFullPath(DailyIdentity.DataRoot);
            using var lease = DailyCacheStorage.Lease(root);
            string clientKey = ClientInputs.ReadManaged(managed).Key;
            string directory = Path.Combine(DailyCacheStorage.Area(root, "suite-cache"), DailyHookCompiler.Fingerprint, clientKey);
            string dll = Path.Combine(directory, "observer.dll");
            string json = Path.Combine(directory, "observer.json");
            var stamp = DailyJson.TryRead<ObserverStamp>(json);
            if (stamp is { Report: not null, GuildReport: not null, StartupReport: not null } &&
                ReadCachedPayload(dll, json, stamp.Sha256) is { } cached)
                return new PreparedDailyHook(cached, stamp.Report, stamp.GuildReport, stamp.StartupReport);

            progress("正在编译连接组件…");
            var prepared = await Task.Run(() => DailyHookCompiler.Prepare(managed,
                suite: new Dictionary<string, byte[]>(), manifest: "", cancellation: cancel), cancel);
            ClientInputs.RequireStable(managed, clientKey);
            await SavePayload(dll, prepared.Payload, cancel);
            DailyJson.Write(json, new ObserverStamp(Hash(prepared.Payload), prepared.Report, prepared.GuildReport, prepared.StartupReport));
            return prepared;
        }
        finally
        {
            Compiler.Release();
        }
    }

    public static async Task<byte[]> PrepareModule(string managed, string id, Action<string> progress, CancellationToken cancel)
    {
        if (id is not ("daily" or "territory-defense"))
            throw new ArgumentException($"Unsupported suite module: {id}", nameof(id));

        await Compiler.WaitAsync(cancel);
        try
        {
            string root = Path.GetFullPath(DailyIdentity.DataRoot);
            using var lease = DailyCacheStorage.Lease(root);
            string clientKey = ClientInputs.ReadManaged(managed).Key;
            bool territoryDefense = id == "territory-defense";
            var moduleVersion = territoryDefense
                ? typeof(TerritoryDefenseCompiler).Assembly.ManifestModule.ModuleVersionId
                : typeof(LiveEntry).Assembly.ManifestModule.ModuleVersionId;
            string key = territoryDefense
                ? DailyIdentity.Hash($"module-v1|{id}|{moduleVersion}|")
                : DailyIdentity.Hash($"module-v1|{id}|{moduleVersion}|{DailyPlugin.Current.Fingerprint}");
            string directory = Path.Combine(DailyCacheStorage.Area(root, "suite-cache"), "modules", id, key, clientKey);
            string dll = Path.Combine(directory, "module.dll");
            string json = Path.Combine(directory, "module.json");
            var stamp = DailyJson.TryRead<ModuleStamp>(json);
            var cached = ReadCachedPayload(dll, json, stamp?.Sha256, MaxModuleBytes);
            DailySuiteDiagnostics.Record(root, "prepare-module", new { id, key, clientKey, cached = cached is not null });
            if (cached is not null)
                return cached;

            progress(territoryDefense ? "正在编译领地保卫战组件…" : "正在编译日常组件…");
            byte[] payload = territoryDefense
                ? await Task.Run(() => TerritoryDefenseCompiler.Prepare(managed), cancel)
                : await PrepareDailyModule(managed, directory, cancel);
            if (payload.Length is <= 0 or > MaxModuleBytes)
                throw new InvalidDataException($"The compiled {id} module has an invalid size.");

            ClientInputs.RequireStable(managed, clientKey);
            await SavePayload(dll, payload, cancel);
            DailyJson.Write(json, new ModuleStamp(Hash(payload)));
            return payload;
        }
        finally
        {
            Compiler.Release();
        }
    }

    private static async Task<byte[]> PrepareDailyModule(string managed, string directory, CancellationToken cancel)
    {
        string target = Path.Combine(directory, "build-" + Guid.NewGuid().ToString("N"));
        try
        {
            await Task.Run(() => LiveEntry.RunAsync(["prepare", managed, target], false, cancellation: cancel), cancel);
            var bridge = new FileInfo(Path.Combine(target, "bridge.dll"));
            if (!bridge.Exists || bridge.Length is <= 0 or > MaxModuleBytes)
                throw new InvalidDataException("The compiled daily bridge is missing or has an invalid size.");

            return await File.ReadAllBytesAsync(bridge.FullName, cancel);
        }
        finally
        {
            DailyCacheStorage.DiscardBuild(directory, target);
        }
    }

    private static byte[]? ReadCachedPayload(string dll, string json, string? sha256, int maxBytes = int.MaxValue)
    {
        if (string.IsNullOrEmpty(sha256))
            return null;
        try
        {
            using var stream = new FileStream(dll, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
            long length = stream.Length;
            if (length <= 0 || length > maxBytes)
                return null;
            var payload = new byte[(int)length];
            stream.ReadExactly(payload);
            if (Hash(payload) != sha256)
                return null;
            DailyCacheStorage.Touch(dll);
            DailyCacheStorage.Touch(json);
            return payload;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    private static async Task SavePayload(string path, byte[] payload, CancellationToken cancel)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        string pending = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            await File.WriteAllBytesAsync(pending, payload, cancel);
            cancel.ThrowIfCancellationRequested();
            File.Move(pending, path, overwrite: true);
        }
        finally
        {
            File.Delete(pending);
        }
    }

    private static string Hash(byte[] payload) => Convert.ToHexString(SHA256.HashData(payload));

    private sealed record ObserverStamp(string Sha256, BindingReport Report, BindingReport GuildReport, BindingReport StartupReport);
    private sealed record ModuleStamp(string Sha256);
}
