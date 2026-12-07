using System.Reflection;
using System.Security.Cryptography;
using Dustweave.Compatibility;
using Dustweave.LastNight;

namespace MayBD2Sidecar.Tests;

public sealed class SidecarSelfCheckTests
{
    [Fact]
    public void AllModulesHaveTheirOfflineResources()
    {
        var result = SidecarSelfCheck.Run();

        Assert.True(result.Ok, string.Join(" ", result.LastNight.Errors.Concat(result.Fishing.Errors)
            .Concat(result.Territory.Errors).Concat(result.TerritoryDefense.Errors).Append(result.Soul.Message)));
        Assert.True(result.Soul.Ok);
        Assert.Equal(19, result.Soul.ResourcesCount);
        Assert.Equal(4, result.LastNight.ResourcesCount);

        var core = typeof(LastNightNativeLibrary).Assembly;
        using var lastNight = Required(core, "Dustweave.lastnight.dll");
        Assert.Equal(LastNightNativeLibrary.ExpectedSha256, Convert.ToHexString(SHA256.HashData(lastNight)).ToLowerInvariant());
        using var highs = Required(core, "Dustweave.highs.dll");
        using var build = Required(core, "Dustweave.lastnight.build.json");
        using var license = Required(core, "Dustweave.Highs.LICENSE.txt");

        AssertHook(typeof(BD2Fishing.Compatibility.HookCompiler).Assembly, "BD2Fishing", result.Fishing);
        AssertHook(typeof(BD2Territory.Compatibility.HookCompiler).Assembly, "BD2Territory", result.Territory);

        Assert.True(result.TerritoryDefense.Ok);
        var defense = typeof(TerritoryDefenseCompiler).Assembly;
        Assert.Equal(7 + defense.GetManifestResourceNames().Count(n => n.StartsWith("Hook.Ipc.", StringComparison.Ordinal)),
            result.TerritoryDefense.ResourcesCount);
    }

    private static void AssertHook(Assembly assembly, string name, SidecarResourceCheck result)
    {
        Assert.True(result.Ok);
        using var contract = Required(assembly, name + ".Contract.json");
        using var harmony = Required(assembly, name + ".Harmony.dll");
        using var engine = Required(assembly, "Hook.RuntimeEngine.cs");
        using var loader = Required(assembly, "Hook.Loader.cs");
        Assert.Equal(2 + assembly.GetManifestResourceNames().Count(n => n.StartsWith("Hook.") && n.EndsWith(".cs")),
            result.ResourcesCount);
    }

    private static Stream Required(Assembly assembly, string name)
    {
        var stream = assembly.GetManifestResourceStream(name);
        Assert.True(stream is { Length: > 0 }, $"Missing or empty resource {name}");
        return stream!;
    }
}
