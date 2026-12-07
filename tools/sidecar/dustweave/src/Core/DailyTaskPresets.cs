namespace Dustweave;

public sealed record DailyTaskPreset(string Id, string Name, string[] Tasks);
public sealed record DailyWeekdayPresetSchedule(bool Enabled, Dictionary<string, string> Days);
public sealed record DailyTaskPresetData(
    int Schema,
    DailyTaskPreset[] Presets,
    Dictionary<string, string> Accounts,
    Dictionary<string, DailyWeekdayPresetSchedule>? WeekdaySchedules = null);

// Presets contain selection only. Settings and server completion remain per account.
public sealed class DailyTaskPresetStore(string root)
{
    public const string WeekdayAssignmentToken = "$weekday";
    private static readonly HashSet<string> ValidDayNames = DailyGameClock.OrderedWeekdays.Select(d => d.ToString()).ToHashSet(StringComparer.Ordinal);
    private string PathName => Path.Combine(root, "task-presets.json");
    public DailyTaskPresetData Read()
    {
        var value = File.Exists(PathName) ? DailyJson.TryRead<DailyTaskPresetData>(PathName)
            ?? throw new InvalidDataException("presets.invalid") : new(1, [], new(), new());
        var schedules = value.WeekdaySchedules ?? new();
        if (value.Schema != 1 || value.Presets == null || value.Accounts == null || value.Presets.Length > 100 ||
            value.Presets.Any(p => p == null || !Guid.TryParseExact(p.Id, "N", out _) || string.IsNullOrWhiteSpace(p.Name) || p.Name.Length > 60 ||
                p.Tasks == null || p.Tasks.Length == 0 || p.Tasks.Distinct().Count() != p.Tasks.Length || p.Tasks.Any(t => !DailyStageCatalog.All.Any(s => s.Id == t) && !DailyStageCatalog.IsRetired(t) && DailyStageCatalog.PresetAlias(t) == null)) ||
            value.Presets.Select(p => p.Id).Distinct().Count() != value.Presets.Length ||
            value.Accounts.Any(p => !DailyProfiles.ValidKey(p.Key) || !value.Presets.Any(v => v.Id == p.Value)) ||
            schedules.Any(p => !DailyProfiles.ValidKey(p.Key) || p.Value == null || p.Value.Days == null ||
                p.Value.Days.Any(d => !ValidDayNames.Contains(d.Key) || d.Value == null || (d.Value.Length > 0 && !value.Presets.Any(v => v.Id == d.Value)))))
            throw new InvalidDataException("presets.invalid");
        return value with { WeekdaySchedules = schedules };
    }
    public DailyTaskPreset Save(string name, IEnumerable<string> tasks, string? id = null)
    {
        var data = Read(); name = name.Trim();
        if (name.Length is < 1 or > 60 || data.Presets.Any(p => p.Id != id && p.Name.Equals(name, StringComparison.OrdinalIgnoreCase)))
            throw new InvalidDataException("presets.name_invalid");
        var wanted = tasks.ToHashSet(StringComparer.Ordinal);
        if (wanted.Count == 0 || wanted.Any(t => t == DailyPostDailyTools.Stage || !DailyStageCatalog.Selectable.Any(s => s.Id == t))) throw new InvalidDataException("presets.empty");
        if (id != null && !data.Presets.Any(p => p.Id == id)) throw new InvalidDataException("presets.missing");
        if (id == null && data.Presets.Length >= 100) throw new InvalidDataException("presets.limit");
        var preset = new DailyTaskPreset(id ?? Guid.NewGuid().ToString("N"), name, DailyStageCatalog.Selectable.Where(s => s.Id != DailyPostDailyTools.Stage && wanted.Contains(s.Id)).Select(s => s.Id).ToArray());
        DailyJson.Write(PathName, data with { Presets = data.Presets.Where(p => p.Id != preset.Id).Append(preset).ToArray() });
        return preset;
    }
    public void Assign(string account, string? id)
    {
        var data = Read();
        if (!DailyProfiles.ValidKey(account) || !string.IsNullOrEmpty(id) && !data.Presets.Any(p => p.Id == id)) throw new InvalidDataException("presets.missing");
        data.Accounts.Remove(account);
        if (!string.IsNullOrEmpty(id)) data.Accounts.Add(account, id);
        var schedules = new Dictionary<string, DailyWeekdayPresetSchedule>(data.WeekdaySchedules ?? new(), StringComparer.Ordinal);
        if (schedules.TryGetValue(account, out var ws) && ws.Enabled)
            schedules[account] = ws with { Enabled = false };
        DailyJson.Write(PathName, data with { WeekdaySchedules = schedules });
    }
    public DailyWeekdayPresetSchedule GetWeekdaySchedule(string account)
    {
        var data = Read();
        if (data.WeekdaySchedules != null && data.WeekdaySchedules.TryGetValue(account, out var ws))
            return new(ws.Enabled, new(ws.Days, StringComparer.Ordinal));
        return new(false, new(StringComparer.Ordinal));
    }
    public void SaveWeekdaySchedule(string account, bool enabled, IReadOnlyDictionary<DayOfWeek, string?> days)
    {
        var data = Read();
        if (!DailyProfiles.ValidKey(account)) throw new InvalidDataException("presets.missing");
        var clean = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var day in DailyGameClock.OrderedWeekdays)
        {
            if (days.TryGetValue(day, out var id) && !string.IsNullOrEmpty(id))
            {
                if (!data.Presets.Any(p => p.Id == id)) throw new InvalidDataException("presets.missing");
                clean[day.ToString()] = id;
            }
        }
        var schedules = new Dictionary<string, DailyWeekdayPresetSchedule>(data.WeekdaySchedules ?? new(), StringComparer.Ordinal);
        if (!enabled && clean.Count == 0) schedules.Remove(account);
        else schedules[account] = new(enabled, clean);
        DailyJson.Write(PathName, data with { WeekdaySchedules = schedules });
    }
    public void SetWeekdayEnabled(string account, bool enabled)
    {
        var data = Read();
        if (!DailyProfiles.ValidKey(account)) throw new InvalidDataException("presets.missing");
        var schedules = new Dictionary<string, DailyWeekdayPresetSchedule>(data.WeekdaySchedules ?? new(), StringComparer.Ordinal);
        var existing = schedules.TryGetValue(account, out var ws) ? new Dictionary<string, string>(ws.Days, StringComparer.Ordinal) : new Dictionary<string, string>(StringComparer.Ordinal);
        if (!enabled && existing.Count == 0) schedules.Remove(account);
        else schedules[account] = new(enabled, existing);
        DailyJson.Write(PathName, data with { WeekdaySchedules = schedules });
    }
    public static bool IsPresetReferenced(DailyTaskPresetData data, string id) =>
        data.Accounts.ContainsValue(id) || (data.WeekdaySchedules?.Values.Any(w => w.Days.ContainsValue(id)) ?? false);
    public static string[] ReferencingAccounts(DailyTaskPresetData data, string id) =>
        data.Accounts.Where(p => p.Value == id).Select(p => p.Key)
            .Concat((data.WeekdaySchedules ?? new()).Where(p => p.Value.Days.ContainsValue(id)).Select(p => p.Key))
            .Distinct(StringComparer.Ordinal).ToArray();
    public void Delete(string id)
    {
        var data = Read();
        if (!data.Presets.Any(p => p.Id == id)) throw new InvalidDataException("presets.missing");
        // The confirmation explains that assigned accounts return to all enabled tasks.
        foreach (var account in data.Accounts.Where(p => p.Value == id).Select(p => p.Key).ToArray())
            data.Accounts.Remove(account);
        var schedules = new Dictionary<string, DailyWeekdayPresetSchedule>(StringComparer.Ordinal);
        foreach (var (account, ws) in data.WeekdaySchedules ?? new())
        {
            var nextDays = ws.Days.Where(d => d.Value != id).ToDictionary(d => d.Key, d => d.Value, StringComparer.Ordinal);
            if (ws.Enabled || nextDays.Count > 0) schedules[account] = new(ws.Enabled, nextDays);
        }
        DailyJson.Write(PathName, data with { Presets = data.Presets.Where(p => p.Id != id).ToArray(), WeekdaySchedules = schedules });
    }
    public static HashSet<string> ResolveTasks(IEnumerable<string> tasks) =>
        tasks.Select(t => DailyStageCatalog.PresetAlias(t) ?? t)
            .Where(t => t != DailyPostDailyTools.Stage && DailyStageCatalog.Selectable.Any(s => s.Id == t))
            .ToHashSet(StringComparer.Ordinal);
    public (string PresetId, bool FromWeekday, DayOfWeek GameDay) ResolveAssignment(string account, DailyTaskPresetData? data = null, DayOfWeek? gameDay = null, DailySnapshot? snapshot = null)
    {
        data ??= Read();
        var day = gameDay ?? DailyGameClock.CurrentGameDay(root, snapshot).Day;
        if (data.WeekdaySchedules != null && data.WeekdaySchedules.TryGetValue(account, out var ws) && ws.Enabled)
            return (ws.Days.GetValueOrDefault(day.ToString(), ""), true, day);
        return (data.Accounts.GetValueOrDefault(account, ""), false, day);
    }
    public QueuePlanRequest? Selection(string account, DailyPreferences preferences) => Selection(account, preferences, gameDay: null, snapshot: null);
    public QueuePlanRequest? Selection(string account, DailyPreferences preferences, DayOfWeek? gameDay, DailySnapshot? snapshot = null)
    {
        var data = Read();
        var (id, _, _) = ResolveAssignment(account, data, gameDay, snapshot);
        if (id.Length == 0) return null;
        var wanted = ResolveTasks(data.Presets.Single(p => p.Id == id).Tasks);
        var tasks = DailyStageCatalog.PlanOrder(preferences)
            .Where(s => s.Id != DailyPostDailyTools.Stage && wanted.Contains(s.Id) && s.Enabled(preferences))
            .Select(s => s.Id).ToList();
        if (tasks.Count == 0) throw new InvalidDataException("presets.none_enabled");
        if (preferences.PostDaily.HasRunnableSteps) tasks.Add(DailyPostDailyTools.Stage);
        return new(account, tasks.ToArray());
    }
}

public sealed record DailyDesktopBehavior(string CloseAction = "ask", bool RunOnOpen = false, bool CloseGameAfterRun = false)
{
    public DailyCompletionNotice CompletionNotice { get; init; } = new();
    public bool HideIsolationReminder { get; init; }
    public bool HideSponsorshipButton { get; init; }
    public static DailyDesktopBehavior Read(string root)
    {
        string path = Path.Combine(root, "desktop-behavior.json");
        var value = File.Exists(path) ? DailyJson.TryRead<DailyDesktopBehavior>(path) ?? throw new InvalidDataException("desktop.invalid") : new();
        value.Validate(); return value;
    }
    private void Validate() { if (CloseAction is not ("ask" or "tray" or "exit")) throw new InvalidDataException("desktop.invalid"); }
    public void Save(string root) { Validate(); DailyJson.Write(Path.Combine(root, "desktop-behavior.json"), this); }
    public bool ShouldRun(bool scheduled, bool updated, bool sandbox, bool guided, bool busy, bool directed = false) => RunOnOpen && !scheduled && !updated && !sandbox && !guided && !busy && !directed;
}
