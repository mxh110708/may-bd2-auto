extern alias liveUtility;

using System.Reflection;
using System.Security.Cryptography;
using Dustweave.Compatibility;
using Dustweave.LastNight;

namespace MayBD2Sidecar;

public sealed record SidecarResourceCheck(bool Ok, int ResourcesCount, string[] Errors);

public sealed record SidecarSelfCheckResult(string Type, bool Ok, SoulSelfCheckResult Soul,
    SidecarResourceCheck LastNight, SidecarResourceCheck Fishing, SidecarResourceCheck Territory,
    SidecarResourceCheck TerritoryDefense, SidecarResourceCheck Practice);

public static class SidecarSelfCheck
{
    public static SidecarSelfCheckResult Run()
    {
        var soul = SoulSelfCheck.Run();
        var lastNight = CheckResources(typeof(LastNightNativeLibrary).Assembly,
            ["Dustweave.lastnight.dll", "Dustweave.lastnight.build.json", "Dustweave.highs.dll", "Dustweave.Highs.LICENSE.txt"],
            LastNightNativeLibrary.ExpectedSha256);
        var fishing = CheckHook(typeof(BD2Fishing.Compatibility.HookCompiler).Assembly, "BD2Fishing",
        [
            "FishingBait", "FishingBindings", "FishingIl", "FishingInventory", "FishingMap",
            "FishingNavigation", "FishingNetwork", "FishingPopupClassifier"
        ]);
        var territory = CheckHook(typeof(BD2Territory.Compatibility.HookCompiler).Assembly, "BD2Territory",
        [
            "InterfaceRecovery", "RuntimeCooking", "RuntimeGatheringPosition", "RuntimeJump", "RuntimeLayout",
            "RuntimeLocalCache", "RuntimeLocalNavigation", "RuntimePopupFlow", "RuntimeRecipes", "RuntimeRecovery",
            "RuntimeRouting", "RuntimeSaffron", "RuntimeSales", "RuntimeSurface", "RuntimeTravel", "RuntimeTraversal",
            "SceneProbe", "TerritoryBindings", "TerritoryIl", "TerritoryNetwork"
        ]);
        var defenseAssembly = typeof(TerritoryDefenseCompiler).Assembly;
        string[] defenseResources =
        [
            "BD2Daily.Harmony.dll",
            "TerritoryDefense.GearPlanner.cs", "TerritoryDefense.Loader.cs", "TerritoryDefense.LoopRules.cs",
            "TerritoryDefense.Native.cs", "TerritoryDefense.Planning.cs", "TerritoryDefense.Runtime.cs",
            "Hook.Ipc.Handoff.cs", "Hook.Ipc.LegacyPilots.cs", "Hook.Ipc.LoadingTrace.cs", "Hook.Ipc.MainThread.cs",
            "Hook.Ipc.NativeNetworkWatch.cs", "Hook.Ipc.PipeBroker.cs", "Hook.Ipc.RequestObservation.cs",
            "Hook.Ipc.RuntimeFiles.cs", "Hook.Ipc.Wire.cs"
        ];
        var territoryDefense = CheckResources(defenseAssembly, defenseResources.Union(defenseAssembly
            .GetManifestResourceNames().Where(name => name.StartsWith("Hook.Ipc.", StringComparison.Ordinal))));
        var practice = CheckPractice(AppContext.BaseDirectory);
        return new("self_check", soul.Ok && lastNight.Ok && fishing.Ok && territory.Ok && territoryDefense.Ok && practice.Ok,
            soul, lastNight, fishing, territory, territoryDefense, practice);
    }

    internal static SidecarResourceCheck CheckPractice(string directory)
    {
        var spec = CheckResources(typeof(liveUtility::Dustweave.Connection.LiveEntry).Assembly,
            ["Live.Spec.talent-practice-evidence-spec.json"]);
        var errors = spec.Errors.ToList();
        int count = spec.ResourcesCount;
        foreach (string name in new[] { "collection-catalog.json", "steal-catalog.json" })
        {
            var file = new FileInfo(Path.Combine(directory, "flows", name));
            if (file.Exists && file.Length > 0)
                count++;
            else
                errors.Add($"缺少技能练习所需的文件，或文件为空：flows/{name}。");
        }
        return new(errors.Count == 0, count, errors.ToArray());
    }

    private static SidecarResourceCheck CheckHook(Assembly assembly, string prefix, string[] sourceNames)
    {
        string[] required =
        [
            prefix + ".Contract.json", prefix + ".Harmony.dll", "Hook.Loader.cs", "Hook.LocalStorage.cs",
            "Hook.RuntimeEngine.cs", .. sourceNames.Select(name => "Hook." + name + ".cs")
        ];
        return CheckResources(assembly, required.Union(assembly.GetManifestResourceNames().Where(name =>
            name.StartsWith("Hook.", StringComparison.Ordinal) && name.EndsWith(".cs", StringComparison.Ordinal))));
    }

    private static SidecarResourceCheck CheckResources(Assembly assembly, IEnumerable<string> names, string? kernelHash = null)
    {
        var errors = new List<string>();
        int count = 0;
        foreach (string name in names)
        {
            using var resource = assembly.GetManifestResourceStream(name);
            if (resource is not { Length: > 0 })
            {
                errors.Add($"Missing or empty resource {name}.");
                continue;
            }

            count++;
            if (name == "Dustweave.lastnight.dll" && !string.Equals(
                Convert.ToHexString(SHA256.HashData(resource)), kernelHash, StringComparison.OrdinalIgnoreCase))
                errors.Add($"Unexpected SHA-256 for {name}.");
        }

        return new(errors.Count == 0, count, errors.ToArray());
    }
}
