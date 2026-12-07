using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.Json.Serialization;

namespace Dustweave;

public static class DailyPostDailyTools
{
    public const string Stage = "post_daily";
    public const string Territory = "territory";
    public const string Fishing = "fishing";
    public static readonly string[] Supported = [Territory, Fishing];
    public static bool IsSupported(string? id) => id is Territory or Fishing;
}

public static class PostDailyStopModes
{
    public const string Duration = "duration";
    public const string Unlimited = "unlimited";
    public static bool IsValid(string? mode) => mode is Duration or Unlimited;
}

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed class PostDailyPreferences
{
    public const int MaxSteps = 8;
    public bool Enabled { get; set; }
    public PostDailyToolStep[] Steps { get; set; } = [];

    [JsonIgnore]
    public bool HasRunnableSteps => Enabled && Steps != null && Steps.Any(s => s is { Enabled: true } && DailyPostDailyTools.IsSupported(s.ToolId));

    [JsonIgnore]
    public bool HasUnlimitedStep => Enabled && Steps != null && Steps.Any(s => s is { Enabled: true } && DailyPostDailyTools.IsSupported(s.ToolId) && s.StopMode == PostDailyStopModes.Unlimited);

    public PostDailyPreferences Clone() =>
        JsonSerializer.Deserialize<PostDailyPreferences>(JsonSerializer.Serialize(this, DailyJson.Options), DailyJson.Options) ?? new();

    public void Validate()
    {
        Steps ??= [];
        if (Steps.Length > MaxSteps)
            throw new InvalidDataException("日常后接续工具步骤不能超过 8 项。");
        foreach (var step in Steps)
        {
            if (step == null)
                throw new InvalidDataException("日常后接续步骤不能为空。");
            step.Validate();
        }
    }
}

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed class PostDailyToolStep
{
    public string ToolId { get; set; } = DailyPostDailyTools.Territory;
    public bool Enabled { get; set; } = true;
    public string StopMode { get; set; } = PostDailyStopModes.Duration;
    public int DurationMinutes { get; set; } = 60;
    public bool GracefulStop { get; set; } = true;
    public bool UseToolSettings { get; set; } = true;

    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public PostDailyTerritoryOptions? Territory { get; set; }

    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public PostDailyFishingOptions? Fishing { get; set; }

    public void Validate()
    {
        if (!DailyPostDailyTools.IsSupported(ToolId))
            throw new InvalidDataException("不支持的日常后接续工具：" + ToolId);
        if (!PostDailyStopModes.IsValid(StopMode))
            throw new InvalidDataException("日常后接续停止方式无效：" + StopMode);
        if (DurationMinutes is < 1 or > 720)
            throw new InvalidDataException("日常后接续时长必须为 1 至 720 分钟。");
        Territory?.Validate();
        Fishing?.Validate();
    }
}

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed class PostDailyTerritoryOptions
{
    public bool Logging { get; set; } = true;
    public bool Mining { get; set; } = true;
    public bool Farming { get; set; } = true;
    public int MinimumTreeStage { get; set; }
    public bool DashRecovery { get; set; } = true;
    public bool UseVehicle { get; set; } = true;
    public bool FixedCrop { get; set; }
    public int FixedSeedId { get; set; }
    public int SellThreshold { get; set; } = 9900;
    public int RecipeId { get; set; } = 3;
    public bool Cooking { get; set; }
    public int CookingBatch { get; set; } = 100;
    public bool SellCookingBatches { get; set; } = true;
    public int CookingSaleBatch { get; set; } = 100;
    public bool SellCookingForPlanting { get; set; } = true;
    public int IntervalMs { get; set; } = 500;
    public long PlantingBudget { get; set; }

    public PostDailyTerritoryOptions Clone() =>
        JsonSerializer.Deserialize<PostDailyTerritoryOptions>(JsonSerializer.Serialize(this, DailyJson.Options), DailyJson.Options) ?? new();

    public void Validate()
    {
        if (MinimumTreeStage is < 0 or > 20)
            throw new InvalidDataException("领地砍树最低阶段无效。");
        if (SellThreshold is < 100 or > 9900)
            throw new InvalidDataException("领地超量售卖阈值必须为 100 至 9900。");
        if (FixedSeedId < 0)
            throw new InvalidDataException("领地固定作物编号无效。");
        if (RecipeId <= 0)
            throw new InvalidDataException("领地料理配方编号无效。");
        if (CookingBatch is < 1 or > 1000)
            throw new InvalidDataException("领地料理每批份数必须为 1 至 1000。");
        if (CookingSaleBatch is < 1 or > 9900)
            throw new InvalidDataException("领地料理售卖批次必须为 1 至 9900。");
        if (IntervalMs is < 100 or > 60000)
            throw new InvalidDataException("领地操作间隔必须为 100 至 60000 毫秒。");
        if (PlantingBudget is < 0 or > 10_000_000)
            throw new InvalidDataException("领地播种预算必须为 0 至 10000000。");
    }

    public static string ToolSettingsPath(string root) => Path.Combine(root, "tools", "territory", "settings.json");

    public static PostDailyTerritoryOptions LoadToolDefaults(string root)
    {
        string path = ToolSettingsPath(root);
        if (!File.Exists(path))
            return new();
        try
        {
            var node = JsonNode.Parse(File.ReadAllText(path)) as JsonObject;
            if (node == null) return new();
            var value = new PostDailyTerritoryOptions
            {
                Logging = ReadBool(node, "Logging", true),
                Mining = ReadBool(node, "Mining", true),
                Farming = ReadBool(node, "Farming", true),
                MinimumTreeStage = ReadInt(node, "MinimumTreeStage", 0),
                DashRecovery = ReadBool(node, "DashRecovery", true),
                UseVehicle = ReadBool(node, "UseVehicle", true),
                FixedCrop = ReadBool(node, "FixedCrop", false),
                FixedSeedId = ReadInt(node, "FixedSeedId", 0),
                SellThreshold = ReadInt(node, "SellThreshold", 9900),
                RecipeId = ReadInt(node, "RecipeId", 3),
                Cooking = ReadBool(node, "Cooking", false),
                CookingBatch = ReadInt(node, "CookingBatch", 100),
                SellCookingBatches = ReadBool(node, "SellCookingBatches", true),
                CookingSaleBatch = ReadInt(node, "CookingSaleBatch", 100),
                SellCookingForPlanting = ReadBool(node, "SellCookingForPlanting", true),
                IntervalMs = ReadInt(node, "IntervalMs", 500),
                PlantingBudget = ReadLong(node, "PlantingBudget", 0)
            };
            if (!ReadBool(node, "PlantingBudgetDefaultsApplied", false) && value.PlantingBudget == 1400)
                value.PlantingBudget = 0;
            value.Validate();
            return value;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or InvalidDataException)
        {
            return new();
        }
    }

    public void SaveAsToolDefaults(string root)
    {
        Validate();
        DailyJson.Write(ToolSettingsPath(root), new
        {
            Logging,
            Mining,
            Farming,
            MinimumTreeStage,
            DashRecovery,
            UseVehicle,
            FixedCrop,
            FixedSeedId,
            AutoSell = true,
            SellThreshold,
            RecipeId,
            Cooking,
            CookingBatch,
            SellCookingBatches,
            CookingSaleBatch,
            SellCookingForPlanting,
            IntervalMs,
            PlantingBudget,
            PlantingBudgetDefaultsApplied = true
        });
    }

    public void ApplyToControl(JsonObject control)
    {
        control["SaffronDaily"] = false;
        control["Logging"] = Logging;
        control["Mining"] = Mining;
        control["Farming"] = Farming;
        control["MinimumTreeStage"] = MinimumTreeStage;
        control["DashRecovery"] = DashRecovery;
        control["UseVehicle"] = UseVehicle;
        control["FixedCrop"] = FixedCrop;
        control["FixedSeedId"] = FixedSeedId;
        control["AutoSell"] = true;
        control["SellThreshold"] = SellThreshold;
        control["RecipeId"] = RecipeId;
        control["Cooking"] = Cooking;
        control["CookingBatch"] = CookingBatch;
        control["SellCookingBatches"] = SellCookingBatches;
        control["CookingSaleBatch"] = CookingSaleBatch;
        control["SellCookingForPlanting"] = SellCookingForPlanting;
        control["IntervalMs"] = IntervalMs;
        control["PlantingBudget"] = PlantingBudget;
    }

    private static bool ReadBool(JsonObject node, string key, bool fallback) =>
        node[key] is JsonValue v && v.TryGetValue<bool>(out bool b) ? b : fallback;
    private static int ReadInt(JsonObject node, string key, int fallback) =>
        node[key] is JsonValue v && v.TryGetValue<int>(out int n) ? n : fallback;
    private static long ReadLong(JsonObject node, string key, long fallback) =>
        node[key] is JsonValue v && v.TryGetValue<long>(out long n) ? n : fallback;
}

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed class PostDailyFishingSizeRule
{
    public int FishId { get; set; }
    // 0 = None, 1 = Maximum, 2 = Minimum, 3 = Both
    public int Mode { get; set; }
}

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed class PostDailyFishingRetention
{
    public bool KeepLegendary { get; set; } = true;
    public bool KeepLocked { get; set; } = true;
    public bool KeepUnknown { get; set; } = true;
    public bool SizeLegendary { get; set; } = true;
    public bool SizeLocked { get; set; } = true;
    public PostDailyFishingSizeRule[] SizeRules { get; set; } = [];

    public void Validate()
    {
        SizeRules ??= [];
        if (SizeRules.Length > 2048 || SizeRules.Any(r => r == null || r.FishId <= 0 || r.Mode is < 0 or > 3)
            || SizeRules.Select(r => r.FishId).Distinct().Count() != SizeRules.Length)
            throw new InvalidDataException("钓鱼鱼种保留规则无效或重复。");
    }

    public JsonObject ToControlJson()
    {
        var rules = new JsonArray();
        foreach (var rule in (SizeRules ?? []).Where(r => r != null && r.FishId > 0 && r.Mode != 0).OrderBy(r => r.FishId))
            rules.Add(new JsonObject { ["FishId"] = rule.FishId, ["Mode"] = rule.Mode });
        return new JsonObject
        {
            ["KeepLegendary"] = KeepLegendary,
            ["KeepLocked"] = KeepLocked,
            ["KeepUnknown"] = KeepUnknown,
            ["SizeLegendary"] = SizeLegendary,
            ["SizeLocked"] = SizeLocked,
            ["SizeRules"] = rules
        };
    }
}

[JsonUnmappedMemberHandling(JsonUnmappedMemberHandling.Disallow)]
public sealed class PostDailyFishingOptions
{
    public int NextCastMilliseconds { get; set; } = 1000;
    public double CastGauge { get; set; } = 0.9;
    public bool PreferWeak { get; set; } = true;
    public bool AutoSell { get; set; } = true;
    public bool AutoApproach { get; set; } = true;
    public bool AutoBait { get; set; } = true;
    public bool AutoMapRenewal { get; set; } = true;
    public int TargetMapGroupId { get; set; }
    public PostDailyFishingRetention Retention { get; set; } = new();

    public PostDailyFishingOptions Clone() =>
        JsonSerializer.Deserialize<PostDailyFishingOptions>(JsonSerializer.Serialize(this, DailyJson.Options), DailyJson.Options) ?? new();

    public void Validate()
    {
        if (NextCastMilliseconds is < 0 or > 60000)
            throw new InvalidDataException("钓鱼下一竿间隔必须为 0 至 60000 毫秒。");
        if (double.IsNaN(CastGauge) || double.IsInfinity(CastGauge) || CastGauge is < 0.05 or > 0.95)
            throw new InvalidDataException("钓鱼蓄力比例必须为 5% 至 95%。");
        if (TargetMapGroupId is < 0 or > 10000)
            throw new InvalidDataException("钓鱼目标海域编号无效。");
        Retention ??= new();
        Retention.Validate();
    }

    public static string ToolSettingsPath(string root) => Path.Combine(root, "tools", "fishing", "settings.json");

    public static PostDailyFishingOptions LoadToolDefaults(string root)
    {
        string path = ToolSettingsPath(root);
        if (!File.Exists(path))
            return new();
        try
        {
            var node = JsonNode.Parse(File.ReadAllText(path)) as JsonObject;
            if (node == null) return new();
            bool? keepLockedOnly = node["KeepLockedOnly"] is JsonValue kl && kl.TryGetValue<bool>(out bool klv) ? klv : null;
            var retention = new PostDailyFishingRetention { KeepLegendary = keepLockedOnly != true };
            if (node["Retention"] is JsonObject r)
            {
                retention.KeepLegendary = ReadBool(r, "KeepLegendary", retention.KeepLegendary);
                retention.KeepLocked = ReadBool(r, "KeepLocked", true);
                retention.KeepUnknown = ReadBool(r, "KeepUnknown", true);
                retention.SizeLegendary = ReadBool(r, "SizeLegendary", true);
                retention.SizeLocked = ReadBool(r, "SizeLocked", true);
                if (r["SizeRules"] is JsonArray arr)
                {
                    var rules = new List<PostDailyFishingSizeRule>();
                    foreach (var item in arr.OfType<JsonObject>())
                    {
                        int id = ReadInt(item, "FishId", 0);
                        int mode = ReadInt(item, "Mode", 0);
                        if (id > 0 && mode is >= 0 and <= 3 && rules.All(x => x.FishId != id))
                            rules.Add(new() { FishId = id, Mode = mode });
                    }
                    retention.SizeRules = rules.ToArray();
                }
            }
            var value = new PostDailyFishingOptions
            {
                NextCastMilliseconds = ReadInt(node, "NextCastMilliseconds", 1000),
                CastGauge = ReadDouble(node, "CastGauge", 0.9),
                PreferWeak = ReadBool(node, "PreferWeak", true),
                AutoSell = ReadBool(node, "AutoSell", true),
                AutoApproach = ReadBool(node, "AutoApproach", true),
                AutoBait = ReadBool(node, "AutoBait", true),
                AutoMapRenewal = ReadBool(node, "AutoMapRenewal", true),
                TargetMapGroupId = Math.Clamp(ReadInt(node, "TargetMapGroupId", 0), 0, 10000),
                Retention = retention
            };
            value.Validate();
            return value;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or InvalidDataException)
        {
            return new();
        }
    }

    public void SaveAsToolDefaults(string root)
    {
        Validate();
        DailyJson.Write(ToolSettingsPath(root), new
        {
            NextCastMilliseconds,
            CastGauge,
            PreferWeak,
            AutoSell,
            AutoApproach,
            Retention = new
            {
                KeepLegendary = (bool?)Retention.KeepLegendary,
                KeepLocked = (bool?)Retention.KeepLocked,
                KeepUnknown = (bool?)Retention.KeepUnknown,
                SizeLegendary = (bool?)Retention.SizeLegendary,
                SizeLocked = (bool?)Retention.SizeLocked,
                SizeRules = (Retention.SizeRules ?? []).Select(r => new { r.FishId, r.Mode }).ToArray()
            },
            AutoBait,
            AutoMapRenewal,
            TargetMapGroupId
        });
    }

    public void ApplyToControl(JsonObject control)
    {
        control["NextCastMilliseconds"] = NextCastMilliseconds;
        control["CastGauge"] = CastGauge;
        control["PreferWeak"] = PreferWeak;
        control["AutoSell"] = AutoSell;
        control["AutoApproach"] = AutoApproach;
        control["AutoBait"] = AutoBait;
        control["AutoMapRenewal"] = AutoMapRenewal;
        control["TargetMapGroupId"] = TargetMapGroupId;
        control["Retention"] = (Retention ?? new()).ToControlJson();
    }

    private static bool ReadBool(JsonObject node, string key, bool fallback) =>
        node[key] is JsonValue v && v.TryGetValue<bool>(out bool b) ? b : fallback;
    private static int ReadInt(JsonObject node, string key, int fallback) =>
        node[key] is JsonValue v && v.TryGetValue<int>(out int n) ? n : fallback;
    private static double ReadDouble(JsonObject node, string key, double fallback) =>
        node[key] is JsonValue v && v.TryGetValue<double>(out double d) ? d : fallback;
}

public sealed record PostDailyCatalogOption(int Id, string Name, string Ratio = "", bool Available = true, string Reason = "");

public sealed record PostDailyTerritoryCatalog(PostDailyCatalogOption[] Seeds, PostDailyCatalogOption[] Recipes, int MaxTreeStage, DateTimeOffset UpdatedUtc);

public sealed record PostDailyFishSpeciesEntry(int FishId, string Name);

public sealed record PostDailyFishingMapEntry(int MapGroupId, string Name, int RecommendLevel = 0, bool Unlocked = true);

public sealed record PostDailyKnownFishingMap(int MapGroupId, int RecommendLevel, string NameCn, string NameTw, string NameEn)
{
    public string Name(string language) => language switch
    {
        "en-US" => NameEn,
        "zh-TW" => NameTw,
        _ => NameCn
    };
}

public static class PostDailyFishingMaps
{
    public static readonly PostDailyKnownFishingMap[] Known =
    [
        new(1, 1, "烟波湖", "濃霧湖", "Misty Lake"),
        new(2, 7, "浅岸", "淺海沿岸", "Shallow Coastal Waters"),
        new(3, 12, "寒霜海峡", "冰霜海峽", "Frosty Strait"),
        new(4, 19, "深渊巨口", "深淵岔口", "Abyssal Maw"),
        new(5, 22, "亚特兰蒂斯", "亞特蘭蒂斯", "Atlantis"),
        new(7, 31, "天空岛", "天空島", "Sky Island")
    ];

    public static string FallbackName(int mapGroupId, string language = "zh-CN") =>
        Known.FirstOrDefault(m => m.MapGroupId == mapGroupId)?.Name(language)
        ?? (language == "en-US" ? $"Sea #{mapGroupId}" : $"海域 #{mapGroupId}");
}

public sealed record PostDailyFishingCatalog(PostDailyFishSpeciesEntry[] Species, DateTimeOffset UpdatedUtc, PostDailyFishingMapEntry[]? Maps = null);

public static class PostDailyCatalogCache
{
    public static string TerritoryPath(string root) => Path.Combine(root, "tools", "territory", "catalog-cache.json");
    public static string FishingPath(string root) => Path.Combine(root, "tools", "fishing", "catalog-cache.json");

    public static PostDailyTerritoryCatalog ReadTerritory(string root) =>
        DailyJson.TryRead<PostDailyTerritoryCatalog>(TerritoryPath(root))
        ?? new([], [new(3, "活力面疙瘩", "", true, "")], 3, DateTimeOffset.MinValue);

    public static void SaveTerritory(string root, PostDailyCatalogOption[] seeds, PostDailyCatalogOption[] recipes, int maxTreeStage)
    {
        if (seeds.Length == 0 && recipes.Length == 0) return;
        var existing = DailyJson.TryRead<PostDailyTerritoryCatalog>(TerritoryPath(root));
        var mergedSeeds = seeds.Length > 0 ? seeds : existing?.Seeds ?? [];
        var mergedRecipes = recipes.Length > 0 ? recipes : existing?.Recipes ?? [];
        int stage = Math.Max(Math.Max(3, maxTreeStage), existing?.MaxTreeStage ?? 3);
        try
        {
            DailyJson.Write(TerritoryPath(root), new PostDailyTerritoryCatalog(mergedSeeds, mergedRecipes, stage, DateTimeOffset.UtcNow));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
    }

    public static void SaveTerritoryFromSnapshot(string root, JsonObject snapshot)
    {
        static PostDailyCatalogOption[] Parse(JsonNode? node)
        {
            if (node is not JsonArray arr) return [];
            var list = new List<PostDailyCatalogOption>();
            foreach (var row in arr.OfType<JsonObject>())
            {
                int id = DailyData.I(row["Id"]);
                string name = DailyData.S(row["Name"]).Trim();
                if (id <= 0 || name.Length == 0) continue;
                list.Add(new(id, name, DailyData.S(row["Ratio"]), DailyData.B(row["Available"]), DailyData.S(row["Reason"])));
            }
            return list.ToArray();
        }
        SaveTerritory(root, Parse(snapshot["Seeds"]), Parse(snapshot["Recipes"]), DailyData.I(snapshot["MaxTreeStage"]));
    }

    public static PostDailyFishingCatalog ReadFishing(string root)
    {
        var existing = DailyJson.TryRead<PostDailyFishingCatalog>(FishingPath(root));
        return existing == null
            ? new([], DateTimeOffset.MinValue, [])
            : existing with { Species = existing.Species ?? [], Maps = existing.Maps ?? [] };
    }

    public static void SaveFishing(string root, IEnumerable<PostDailyFishSpeciesEntry> observed, IEnumerable<PostDailyFishingMapEntry>? observedMaps = null)
    {
        var current = ReadFishing(root);
        var map = (current.Species ?? [])
            .Where(s => s.FishId > 0 && !string.IsNullOrWhiteSpace(s.Name))
            .ToDictionary(s => s.FishId, s => s.Name);
        var seaMap = (current.Maps ?? [])
            .Where(m => m.MapGroupId > 0)
            .ToDictionary(m => m.MapGroupId);
        bool changed = false;
        foreach (var entry in observed)
        {
            if (entry.FishId <= 0 || string.IsNullOrWhiteSpace(entry.Name)) continue;
            string clean = System.Text.RegularExpressions.Regex.Replace(entry.Name, "<[^>]*>", "").Trim();
            if (clean.Length == 0) continue;
            if (!map.TryGetValue(entry.FishId, out var prior) || prior != clean)
            {
                map[entry.FishId] = clean;
                changed = true;
            }
        }
        if (observedMaps != null)
        {
            foreach (var sea in observedMaps)
            {
                if (sea.MapGroupId <= 0) continue;
                string clean = System.Text.RegularExpressions.Regex.Replace(sea.Name ?? "", "<[^>]*>", "").Trim();
                var normalized = sea with { Name = clean };
                if (!seaMap.TryGetValue(sea.MapGroupId, out var prior) || prior != normalized)
                {
                    seaMap[sea.MapGroupId] = normalized;
                    changed = true;
                }
            }
        }
        if (!changed) return;
        try
        {
            var sorted = map.OrderBy(p => p.Key).Select(p => new PostDailyFishSpeciesEntry(p.Key, p.Value)).ToArray();
            var sortedMaps = seaMap.OrderBy(p => p.Key).Select(p => p.Value).ToArray();
            DailyJson.Write(FishingPath(root), new PostDailyFishingCatalog(sorted, DateTimeOffset.UtcNow, sortedMaps));
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
    }

    public static void SaveFishingFromSnapshot(string root, JsonObject snapshot)
    {
        var entries = new List<PostDailyFishSpeciesEntry>();
        if (snapshot["FishSpecies"] is JsonArray arr)
        {
            foreach (var row in arr.OfType<JsonObject>())
            {
                int id = DailyData.I(row["FishId"]);
                string name = DailyData.S(row["Name"]);
                if (id > 0 && name.Length > 0) entries.Add(new(id, name));
            }
        }
        var maps = new List<PostDailyFishingMapEntry>();
        if (snapshot["FishingMaps"] is JsonArray mapArr)
        {
            foreach (var row in mapArr.OfType<JsonObject>())
            {
                int id = DailyData.I(row["MapGroupId"]);
                if (id <= 0) continue;
                maps.Add(new(id, DailyData.S(row["Name"]), DailyData.I(row["RecommendLevel"]), DailyData.B(row["Unlocked"])));
            }
        }
        if (entries.Count > 0 || maps.Count > 0)
            SaveFishing(root, entries, maps);
    }
}
