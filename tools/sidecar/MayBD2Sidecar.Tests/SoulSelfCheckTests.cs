using Dustweave.Soul;

namespace MayBD2Sidecar.Tests;

public sealed class SoulSelfCheckTests
{
    [Fact]
    public void OfflineCheckVerifiesEmbeddedResourcesAndDefaults()
    {
        var result = SoulSelfCheck.Run();

        Assert.Equal("self_check", result.Type);
        Assert.True(result.Ok, result.Message);
        Assert.Equal(3, result.Settings.WorkerLimit);
        Assert.Equal(new[] { 3000, 3000, 3000, 10000, 3000 }, result.Settings.ChapterCandidates);

        var assembly = typeof(SoulSession).Assembly;
        var tables = assembly.GetManifestResourceNames()
            .Where(name => name.StartsWith("Soul.tables.", StringComparison.Ordinal))
            .ToArray();
        Assert.True(tables.Length >= 15);
        string[] assets =
        [
            "Soul.assets.bd2_inventory_battle.dll",
            "Soul.assets.campaign-library.json.gz",
            "Soul.BindingContract.json",
            "Soul.TraceBindingContract.json"
        ];
        Assert.Equal(assets.Length + tables.Length, result.ResourcesCount);
        Assert.All(assets.Concat(tables), name =>
        {
            using var stream = assembly.GetManifestResourceStream(name);
            Assert.True(stream is { Length: > 0 }, name);
        });
    }
}
