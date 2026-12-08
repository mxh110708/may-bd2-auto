using System.Reflection;
using System.Security.Cryptography;
using BD2Daily;
using Dustweave;
using Dustweave.Compatibility;
using Dustweave.Soul;

namespace MayBD2Sidecar.Tests;

public sealed class SidecarSuiteCompositionTests
{
    [Fact]
    public void SidecarPreferencesUseSettingsRootWithoutChangingIpcIdentity()
    {
        const string rootVariable = "BD2_DAILY_DATA_ROOT";
        const string suiteKey = "BD2.LocalIpc.SuiteDataRoot.v1";
        string? previous = Environment.GetEnvironmentVariable(rootVariable);
        object? originalSuite = AppDomain.CurrentDomain.GetData(suiteKey);
        var root = Directory.CreateTempSubdirectory("MayBD2SidecarRoots-");
        try
        {
            string ipc = root.CreateSubdirectory("ipc").FullName;
            string settings = root.CreateSubdirectory("settings").FullName;
            Environment.SetEnvironmentVariable(rootVariable, ipc);

            new SoulSessionController(ipc, settings).Configure(new SoulSolverSettings { WorkerLimit = 1 });
            new LastNightController(ipc, settings).Configure(new LastNightSettingsDto { Minutes = 9 });
            new TerritoryDefenseController(ipc, settings).Configure(new TerritoryDefenseSettingsDto { MaxRounds = 7 });
            new FishingController(settings).Configure(new FishingSettingsDto { CastGauge = .55 });
            new TerritoryController(settings).Configure(new TerritorySettingsDto { PlantingBudget = 17 });
            new TalentPracticeController(ipc, settings).SetQueue([new("merchant", 16, 31, false, false)]);

            Assert.Equal(ipc, DailyIdentity.DataRoot);
            Assert.Same(originalSuite, AppDomain.CurrentDomain.GetData(suiteKey));
            Assert.Empty(Directory.EnumerateFileSystemEntries(ipc));
            Assert.Equal(1, new SoulSessionController(ipc, settings).Settings.WorkerLimit);
            Assert.Equal(9, new LastNightController(ipc, settings).Settings.Minutes);
            Assert.Equal(7, new TerritoryDefenseController(ipc, settings).Settings.MaxRounds);
            Assert.Equal(.55, new FishingController(settings).Settings.CastGauge);
            Assert.Equal(17, new TerritoryController(settings).Settings.PlantingBudget);
            Assert.Equal("merchant", Assert.Single(new TalentPracticeController(ipc, settings).Status.Queue).Id);
        }
        finally
        {
            Environment.SetEnvironmentVariable(rootVariable, previous);
            root.Delete(recursive: true);
        }
    }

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
