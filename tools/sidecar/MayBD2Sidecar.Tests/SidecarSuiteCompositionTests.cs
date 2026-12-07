using System.Reflection;
using System.Security.Cryptography;
using BD2Daily;
using Dustweave;
using Dustweave.Compatibility;

namespace MayBD2Sidecar.Tests;

public sealed class SidecarSuiteCompositionTests
{
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void UnifiedPackageStartsUtilitiesThroughSidecar(bool nestedPackage)
    {
        var root = Directory.CreateTempSubdirectory("MayBD2SidecarTests-");
        try
        {
            string package = nestedPackage ? root.CreateSubdirectory("app").FullName : root.FullName;
            string executable = Path.Combine(root.FullName, "MayBD2Sidecar.exe");
            File.WriteAllBytes(executable, []);
            File.WriteAllText(Path.Combine(package, "utility-host.json"), "{\"protocol\": 1}");

            Assert.True(DailyTools.Unified(package));
            foreach (string tool in new[] { "exporter", "live" })
            {
                var start = DailyTools.StartInfo(root.FullName, tool);
                Assert.Equal(executable, start.FileName);
                Assert.Equal(new[] { "--utility", tool }, start.ArgumentList);
            }
        }
        finally
        {
            root.Delete(recursive: true);
        }
    }

    [Fact]
    public void ConfigureWiresObserverAndModulePreparation()
    {
        var prepare = DailySuite.Prepare;
        var prepareModule = DailySuite.PrepareModule;
        string fingerprint = DailyHookCompiler.SuiteFingerprint;
        string[] variables = ["BD2_DAILY_SUITE_OWNER", "BD2_DAILY_OWNER_PID", "BD2_DAILY_OWNER_START"];
        var values = variables.Select(Environment.GetEnvironmentVariable).ToArray();
        try
        {
            SidecarSuiteComposition.Configure();

            Assert.Equal(SidecarSuiteComposition.Prepare, DailySuite.Prepare);
            Assert.Equal(SidecarSuiteComposition.PrepareModule, DailySuite.PrepareModule);
        }
        finally
        {
            DailySuite.Prepare = prepare;
            DailySuite.PrepareModule = prepareModule;
            DailyHookCompiler.SuiteFingerprint = fingerprint;
            foreach (var (variable, value) in variables.Zip(values))
                Environment.SetEnvironmentVariable(variable, value);
        }
    }

    [Fact]
    public async Task PrepareModuleRejectsUnknownIds()
    {
        var error = await Assert.ThrowsAsync<ArgumentException>(() =>
            SidecarSuiteComposition.PrepareModule("", "unknown", _ => { }, CancellationToken.None));

        Assert.Equal("id", error.ParamName);
    }

    [Theory]
    [InlineData("daily")]
    [InlineData("territory-defense")]
    public async Task PrepareModuleAcceptsSupportedIdsAndReadsTheirOwnCache(string id)
    {
        const string rootVariable = "BD2_DAILY_DATA_ROOT";
        var root = Directory.CreateTempSubdirectory("MayBD2SidecarTests-");
        string? previous = Environment.GetEnvironmentVariable(rootVariable);
        try
        {
            Environment.SetEnvironmentVariable(rootVariable, root.FullName);
            string managed = root.CreateSubdirectory("Managed").FullName;
            string fixture = typeof(SidecarSuiteCompositionTests).Assembly.Location;
            File.Copy(fixture, Path.Combine(managed, "Assembly-CSharp.dll"));
            File.Copy(fixture, Path.Combine(managed, "mscorlib.dll"));

            string clientKey = ClientInputs.ReadManaged(managed).Key;
            var compiler = id == "daily" ? Assembly.Load("Dustweave.Connection") : typeof(TerritoryDefenseCompiler).Assembly;
            string plugin = id == "daily" ? DailyPlugin.Current.Fingerprint : "";
            string key = DailyIdentity.Hash($"module-v1|{id}|{compiler.ManifestModule.ModuleVersionId}|{plugin}");
            string cache = Directory.CreateDirectory(Path.Combine(root.FullName, "suite-cache", "modules", id, key, clientKey)).FullName;
            byte[] payload = File.ReadAllBytes(fixture);
            File.WriteAllBytes(Path.Combine(cache, "module.dll"), payload);
            DailyJson.Write(Path.Combine(cache, "module.json"), new { Sha256 = Convert.ToHexString(SHA256.HashData(payload)) });

            byte[] prepared = await SidecarSuiteComposition.PrepareModule(managed, id,
                _ => Assert.Fail("A valid cached module should require no compilation."), CancellationToken.None);

            Assert.Equal(payload, prepared);
        }
        finally
        {
            Environment.SetEnvironmentVariable(rootVariable, previous);
            root.Delete(recursive: true);
        }
    }
}
