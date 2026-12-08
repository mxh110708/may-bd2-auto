using System.IO.Compression;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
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

    [Fact]
    public void NativePlannerUsesEmbeddedTablesAcrossWorkerLimits()
    {
        const string expectedKernel = "5096B824444F06113717082B2F1872628515283F92DCDE382EF024AB934E24A4";
        var assembly = typeof(SoulSession).Assembly;
        using var kernel = assembly.GetManifestResourceStream("Soul.assets.bd2_inventory_battle.dll")!;
        Assert.Equal(expectedKernel, Convert.ToHexString(SHA256.HashData(kernel)));

        const string tablePrefix = "Soul.tables.";
        using var tableHash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (string name in assembly.GetManifestResourceNames()
            .Where(name => name.StartsWith(tablePrefix, StringComparison.Ordinal)).Order(StringComparer.Ordinal))
        {
            tableHash.AppendData(Encoding.UTF8.GetBytes(name[tablePrefix.Length..]));
            using var table = assembly.GetManifestResourceStream(name)!;
            using var bytes = new MemoryStream();
            table.CopyTo(bytes);
            tableHash.AppendData(bytes.ToArray());
        }
        string expectedTables = Convert.ToHexString(tableHash.GetHashAndReset()).ToLowerInvariant();
        using var compressed = assembly.GetManifestResourceStream("Soul.assets.campaign-library.json.gz")!;
        Assert.Equal("D31B2DECE8A78D6BE490BD363885BBF160C16480BC309F1F7B2A234856D7A705",
            Convert.ToHexString(SHA256.HashData(compressed)));
        compressed.Position = 0;
        using var gzip = new GZipStream(compressed, CompressionMode.Decompress);
        using var library = JsonDocument.Parse(gzip);
        Assert.Equal(5, library.RootElement.GetProperty("dungeons").GetArrayLength());

        var root = Directory.CreateTempSubdirectory("MayBD2SidecarTests-");
        try
        {
            SoulChecks.VerifySearchSettings(root.FullName);
            foreach (int workers in new[] { 1, 2, 3 })
            {
                var plan = JsonNode.Parse(File.ReadAllText(Path.Combine(root.FullName, $"workers-{workers}.json")))!;
                Assert.Equal(expectedKernel, plan["kernelSha256"]!.GetValue<string>());
                Assert.Equal(expectedTables, plan["tableSha256"]!.GetValue<string>());
                Assert.NotEmpty(plan["recommendation"]!["layout"]!.AsArray());
                Assert.Equal(512, plan["recommendation"]!["battle"]!["trials"]!.GetValue<int>());
            }
        }
        finally
        {
            root.Delete(recursive: true);
        }
    }
}
