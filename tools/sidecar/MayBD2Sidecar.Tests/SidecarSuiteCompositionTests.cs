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
}
