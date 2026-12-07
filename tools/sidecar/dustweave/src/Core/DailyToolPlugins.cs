namespace Dustweave;

/// <summary>Tool selections are independent of the existing daily extension.
/// Each tool ID reuses the immutable package store and verified activation.</summary>
public sealed class DailyToolPlugins(string dataRoot)
{
    public string Root => Path.Combine(Path.GetFullPath(dataRoot), "tool-plugins");
    public DailyPluginStore Store(string id)
    {
        if (!DailyPlugin.ValidId(id)) throw new InvalidDataException("plugins.invalid_manifest");
        return new(Path.Combine(Root, id));
    }
    public IReadOnlyList<(DailyPluginSelection Selection, DailyInstalledPlugin Record, DailyPluginInfo Info)> Installed()
    {
        var result = new List<(DailyPluginSelection, DailyInstalledPlugin, DailyPluginInfo)>();
        if (!Directory.Exists(Root)) return result;
        DailyPluginStore.NoLinks(Root);
        foreach (string directory in Directory.EnumerateDirectories(Root))
        {
            string id = Path.GetFileName(directory);
            if (!DailyPlugin.ValidId(id)) continue;
            try
            {
                var store = Store(id); var state = store.Read();
                foreach (var record in state.Installed)
                {
                    var info = store.Inspect(record);
                    if (!info.Available || info.IsTool && info.Id == id) result.Add((state, record, info));
                }
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or System.Text.Json.JsonException) { }
        }
        return result;
    }
    public IReadOnlyList<DailyPluginInfo> Enabled() => Installed().Where(row => row.Selection.Active == row.Record.Fingerprint && row.Info.Available).Select(row => row.Info).ToArray();

    private static string OptInPath(string dataRoot, string pluginId)
    {
        if (!DailyPlugin.ValidId(pluginId)) throw new InvalidDataException("plugins.invalid_manifest");
        return Path.Combine(Path.GetFullPath(dataRoot), "tool-plugins", pluginId, "daily-opt-in.json");
    }

    public static void SetDailyStageOptIn(string dataRoot, string pluginId, string stage, bool enabled)
    {
        if (string.IsNullOrWhiteSpace(stage) || stage.Any(c => !char.IsAsciiLetterOrDigit(c) && c != '_'))
            throw new InvalidDataException("plugins.invalid_capabilities");
        string path = OptInPath(dataRoot, pluginId);
        var current = ReadDailyStageMap(path);
        current[stage] = enabled;
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        DailyJson.Write(path, new Dictionary<string, object> { ["schema"] = 1, ["stages"] = current });
    }

    public static bool GetDailyStageOptIn(string dataRoot, string pluginId, string stage)
    {
        try { return ReadDailyStageMap(OptInPath(dataRoot, pluginId)).GetValueOrDefault(stage, false); }
        catch { return false; }
    }

    public static bool IsDailyStageOptedIn(string dataRoot, string stage)
    {
        try
        {
            foreach (var p in DailyPlugin.Current.Selections)
            {
                if (!p.IsTool || !p.Supports(stage)) continue;
                if (GetDailyStageOptIn(dataRoot, p.Id, stage)) return true;
            }
            return false;
        }
        catch { return false; }
    }

    private static Dictionary<string, bool> ReadDailyStageMap(string path)
    {
        var map = new Dictionary<string, bool>(StringComparer.Ordinal);
        if (!File.Exists(path)) return map;
        try
        {
            var doc = DailyJson.TryRead<System.Text.Json.Nodes.JsonObject>(path);
            if (doc?["stages"] is System.Text.Json.Nodes.JsonObject stages)
                foreach (var kv in stages)
                    if (kv.Value is System.Text.Json.Nodes.JsonValue v && v.TryGetValue<bool>(out var b))
                        map[kv.Key] = b;
        }
        catch { }
        return map;
    }
}
