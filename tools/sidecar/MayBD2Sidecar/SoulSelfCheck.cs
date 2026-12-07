using System.Text.Json.Serialization;
using Dustweave.Soul;

namespace MayBD2Sidecar;

public sealed record SoulSelfCheckResult(
    string Type,
    bool Ok,
    int ResourcesCount,
    SoulSolverSettings Settings,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] string? Message);

public static class SoulSelfCheck
{
    private static readonly string[] RequiredResources =
    [
        "Soul.assets.bd2_inventory_battle.dll",
        "Soul.assets.campaign-library.json.gz",
        "Soul.BindingContract.json",
        "Soul.TraceBindingContract.json",
        "Soul.tables.IBDeckTable.json",
        "Soul.tables.IBDefaultTable.json",
        "Soul.tables.IBDungeonTable.json",
        "Soul.tables.IBEffectConfigTable.json",
        "Soul.tables.IBEffectTable.json",
        "Soul.tables.IBEquipItemTable.json",
        "Soul.tables.IBGroundItemTable.json",
        "Soul.tables.IBItemTable.json",
        "Soul.tables.IBItemTagTable.json",
        "Soul.tables.IBPlayerBuffTable.json",
        "Soul.tables.IBSeasonTable.json",
        "Soul.tables.IBStageTable.json",
        "Soul.tables.IBTriggerTable.json",
        "Soul.tables.IBUnitItemTable.json",
        "Soul.tables.IBUseSecStaminaSumTable.json"
    ];

    public static SoulSelfCheckResult Run()
    {
        var defaults = new SoulSolverSettings();
        var settings = defaults.Normalize();
        var problems = new List<string>();
        int[] expectedDefaults = [3000, 3000, 3000, 10000, 3000];
        var normalized = new SoulSolverSettings
        {
            WorkerLimit = 4,
            ChapterCandidates = [1000, -1, 30000]
        }.Normalize();
        if (defaults.WorkerLimit != 3 || !defaults.ChapterCandidates.SequenceEqual(expectedDefaults) ||
            settings.WorkerLimit != 3 || !settings.ChapterCandidates.SequenceEqual(expectedDefaults) ||
            normalized.WorkerLimit != 3 ||
            !normalized.ChapterCandidates.SequenceEqual(new[] { 1000, 3000, 30000, 10000, 3000 }) ||
            (defaults with { WorkerLimit = 1 }).Normalize().WorkerLimit != 1)
        {
            problems.Add("Unexpected Soul solver defaults or normalization.");
        }

        var assembly = typeof(SoulSession).Assembly;
        var tables = assembly.GetManifestResourceNames()
            .Where(name => name.StartsWith("Soul.tables.", StringComparison.Ordinal));
        int resourcesCount = 0;
        foreach (string name in RequiredResources.Union(tables, StringComparer.Ordinal))
        {
            using var stream = assembly.GetManifestResourceStream(name);
            if (stream is { Length: > 0 })
                resourcesCount++;
            else
                problems.Add($"Missing or empty Soul resource {name}.");
        }

        return new("self_check", problems.Count == 0, resourcesCount, settings,
            problems.Count == 0 ? null : string.Join(" ", problems));
    }
}
