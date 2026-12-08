using System.Reflection;
using System.Security.Cryptography;
using System.Text.Json;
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
            .Concat(result.Territory.Errors).Concat(result.TerritoryDefense.Errors).Concat(result.Practice.Errors).Append(result.Soul.Message)));
        Assert.True(result.Practice.Ok);
        Assert.Equal(3, result.Practice.ResourcesCount);
        Assert.Empty(result.Practice.Errors);
        Assert.True(result.Soul.Ok);
        Assert.Equal(19, result.Soul.ResourcesCount);
        Assert.Equal(4, result.LastNight.ResourcesCount);

        var core = typeof(LastNightNativeLibrary).Assembly;
        using var lastNight = Required(core, "Dustweave.lastnight.dll");
        const string kernelSha256 = "368272e5d08dae2a9aa50a82c8e273e45eed695ebba1a8d285b36224c6e85d27";
        Assert.Equal(kernelSha256, LastNightNativeLibrary.ExpectedSha256);
        Assert.Equal(kernelSha256, Convert.ToHexString(SHA256.HashData(lastNight)).ToLowerInvariant());
        using var highs = Required(core, "Dustweave.highs.dll");
        using var build = Required(core, "Dustweave.lastnight.build.json");
        using var receipt = JsonDocument.Parse(build);
        Assert.Equal(kernelSha256, receipt.RootElement.GetProperty("sha256").GetString());
        Assert.Equal(3, receipt.RootElement.GetProperty("abi").GetInt32());
        using var license = Required(core, "Dustweave.Highs.LICENSE.txt");

        AssertHook(typeof(BD2Fishing.Compatibility.HookCompiler).Assembly, "BD2Fishing", result.Fishing);
        AssertHook(typeof(BD2Territory.Compatibility.HookCompiler).Assembly, "BD2Territory", result.Territory);

        Assert.True(result.TerritoryDefense.Ok);
        var defense = typeof(TerritoryDefenseCompiler).Assembly;
        Assert.Equal(7 + defense.GetManifestResourceNames().Count(n => n.StartsWith("Hook.Ipc.", StringComparison.Ordinal)),
            result.TerritoryDefense.ResourcesCount);
    }

    [Fact]
    public void PracticeSelfCheckFailsWithoutBothCatalogs()
    {
        var root = Directory.CreateTempSubdirectory("MayBD2SidecarTests-");
        try
        {
            var flows = root.CreateSubdirectory("flows");
            File.WriteAllText(Path.Combine(flows.FullName, "collection-catalog.json"), "{}");
            File.WriteAllText(Path.Combine(flows.FullName, "steal-catalog.json"), "");
            var result = SidecarSelfCheck.CheckPractice(root.FullName);
            Assert.False(result.Ok);
            Assert.Equal(2, result.ResourcesCount);
            Assert.Contains("flows/steal-catalog.json", Assert.Single(result.Errors));
        }
        finally
        {
            root.Delete(recursive: true);
        }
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
