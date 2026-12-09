using System.Text.Json;
using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

public sealed record QuickbarBackupEntry(int Slot, long Character, int TypeOrder, int ClassType);

public sealed record QuickbarBackup(
    int Schema,
    string AccountKey,
    int ProcessId,
    long ProcessStartTicks,
    int Page,
    int OriginalActivePage,
    long SavedAtUtcTicks,
    QuickbarBackupEntry[] Entries);

public sealed record QuickbarSlotHit(
    int Page,
    int Slot,
    long Character,
    int Group,
    int Kind,
    int Catalyst,
    bool NeedPageSwitch);

/// <summary>
/// Read-only HUD quickbar reuse (default) and opt-in temporary preset takeover on page 3
/// (purely in-memory on the game's ClientLocalInfo._presetInfoDic, never writing to the game's
/// SQLite preset DB) with crash-safe backup and automatic restore.
/// </summary>
public sealed class DailyFieldQuickbar(DailyWorkflow workflow) : IAsyncDisposable
{
    public const int MinimumBridgeVersion = 160;
    public const int ManagedPage = 3;
    public const int BackupSchema = 1;
    internal static readonly int[] CoreKinds = [6, 4, 3, 17, DailyFieldRoute.MovementSpeedTalent];
    internal static readonly int[] OptionalKinds = [15, 20];

    private bool prepared;
    private bool restored;
    private bool appliedManagedPreset;
    private bool readOnlyPageSwitched;
    private int readOnlyOriginalPage;
    private QuickbarBackup? activeBackup;
    private string? activeBackupPath;

    public bool MayHaveQuickbarSpeed { get; private set; }
    public bool ManagedPresetActive => appliedManagedPreset && !restored;

    public static JsonObject? ReadState(JsonObject? evidence)
    {
        if (evidence == null) return null;
        try { return R(evidence, "mainline.quickbar", "$self") as JsonObject; }
        catch (Exception ex) when (ex is InvalidDataException or InvalidOperationException or JsonException) { return null; }
    }

    /// <summary>
    /// Returns true only when the live quickbar snapshot positively proves the
    /// account owns zero characters for this field talent class (non-temporary
    /// cartridge and Candidates explicitly populated). Dead or pack-restricted
    /// owned characters still appear in Candidates with Restricted=true, so
    /// pack-restriction deferral and catalyst checks are never bypassed.
    /// </summary>
    public static bool LacksTalentKind(JsonObject? quickbarState, int kind)
    {
        if (quickbarState == null || B(quickbarState["TempOnly"]))
            return false;
        if (!B(quickbarState["Available"]) && !B(quickbarState["LocalDbLoaded"]))
            return false;
        if (S(quickbarState["Gate"]).StartsWith("quickbar_capture_error:", StringComparison.Ordinal))
            return false;
        if (kind is not (2 or 3 or 4 or 6 or 12 or 13 or 15 or 17 or 20))
            return false;
        if (quickbarState["Candidates"] is not JsonArray rawCandidates)
            return false;
        var candidates = rawCandidates.OfType<JsonObject>().ToArray();
        if (candidates.Length == 0)
            return false;
        return !candidates.Any(c => N(c["Kind"]) == kind && N(c["Character"]) > 0);
    }

    public static string BackupPath(string root, string accountKey)
    {
        if (!DailyProfiles.ValidKey(accountKey))
            throw new InvalidDataException("Invalid quickbar backup account key");
        return Path.Combine(root, "live", "quickbar-backups", accountKey + ".json");
    }

    public static int EncodeRestoreValue(int page, int originalActivePage)
        => ((Math.Clamp(page, 1, 3) & 0xF) << 4) | (Math.Clamp(originalActivePage, 0, 3) & 0xF);

    public static long[] FlattenRestoreItems(IReadOnlyList<QuickbarBackupEntry> entries)
    {
        var list = new List<long>(entries.Count * 4);
        foreach (var e in entries)
        {
            if (e.Slot is < 1 or > 5 || e.Character <= 0 || e.TypeOrder < 0 || e.ClassType < 0) continue;
            list.Add(e.Slot);
            list.Add(e.Character);
            list.Add(e.TypeOrder);
            list.Add(e.ClassType);
        }
        return list.ToArray();
    }

    public static bool ValidBackup(QuickbarBackup? backup, string accountKey)
        => backup != null
        && backup.Schema == BackupSchema
        && backup.AccountKey == accountKey
        && backup.Page is >= 1 and <= 3
        && backup.OriginalActivePage is >= 0 and <= 3
        && backup.Entries != null
        && backup.Entries.All(e => e != null && e.Slot is >= 1 and <= 5 && e.Character > 0 && e.TypeOrder >= 0 && e.ClassType >= 0);

    private static bool CandidateAvailableForKind(JsonObject row, int kind, IReadOnlyDictionary<long, long>? used, long? spendablePotions)
    {
        if (N(row["Kind"]) != kind || N(row["Character"]) <= 0 || B(row["Restricted"])) return false;
        if (kind == DailyFieldRoute.MovementSpeedTalent)
        {
            double speed = DailyRegionRouter.D(row["Value0"]);
            double duration = DailyRegionRouter.D(row["Value1"]);
            long catalyst = N(row["Catalyst"]);
            return double.IsFinite(speed) && speed > 0 && double.IsFinite(duration) && duration > 0
                && catalyst >= 0 && (spendablePotions == null || catalyst <= spendablePotions);
        }
        if (kind is 3 or 4 or 20 && used != null)
        {
            double limit = DailyRegionRouter.D(row["Value0"]);
            if (limit > 0 && used.GetValueOrDefault(N(row["Group"])) >= limit) return false;
        }
        return true;
    }

    private static JsonObject? PickCandidate(JsonObject[] candidates, int kind, IReadOnlyDictionary<long, long>? used, long? spendablePotions, int preferredResearchGroup)
    {
        var eligible = candidates.Where(c => CandidateAvailableForKind(c, kind, used, spendablePotions)).ToArray();
        if (eligible.Length == 0 && kind == DailyFieldRoute.MovementSpeedTalent && spendablePotions != null)
        {
            // Keep the lowest-cost speed character on the quickbar in case potions are topped up mid-run;
            // actual cast-time potion reserve checks still enforce spendablePotions strictly.
            eligible = candidates.Where(c => CandidateAvailableForKind(c, kind, used, null)).ToArray();
            if (eligible.Length == 0) return null;
            return eligible
                .OrderBy(c => N(c["Catalyst"]))
                .ThenByDescending(c => DailyRegionRouter.D(c["Value0"]))
                .ThenByDescending(c => DailyRegionRouter.D(c["Value1"]))
                .ThenBy(c => N(c["Character"]))
                .FirstOrDefault();
        }
        if (eligible.Length == 0 && kind is 3 or 4 or 20 && used != null)
            eligible = candidates.Where(c => CandidateAvailableForKind(c, kind, null, spendablePotions)).ToArray();
        if (eligible.Length == 0) return null;

        if (kind == DailyFieldRoute.MovementSpeedTalent)
            return eligible
                .OrderByDescending(c => DailyRegionRouter.D(c["Value0"]))
                .ThenByDescending(c => DailyRegionRouter.D(c["Value1"]))
                .ThenBy(c => N(c["Catalyst"]))
                .ThenBy(c => N(c["Character"]))
                .FirstOrDefault();

        return eligible
            .OrderByDescending(c => kind == 6 && preferredResearchGroup > 0
                && N(c["Group"]) == preferredResearchGroup
                && (spendablePotions == null || N(c["Catalyst"]) <= spendablePotions))
            .ThenByDescending(c => kind == 6 ? DailyFieldRoute.EffectiveResearchDuration(DailyRegionRouter.D(c["Value1"]))
                : kind is 2 or 17 ? DailyRegionRouter.D(c["Value1"]) : 0)
            .ThenByDescending(c => N(c["SkillId"]))
            .ThenBy(c => N(c["Catalyst"]))
            .ThenBy(c => N(c["Character"]))
            .FirstOrDefault();
    }

    /// <summary>
    /// Selects up to 5 character inventory IDs for the managed quickbar preset page, matching
    /// DailyFieldRoute.SelectTalent rankings and never substituting FastDash(2) for MoveSpeedUp(13).
    /// </summary>
    public static long[] PlanSlots(
        JsonObject? quickbarState,
        IReadOnlyDictionary<long, long>? used = null,
        long? spendablePotions = null,
        int preferredResearchGroup = 0)
    {
        var slots = new long[5];
        if (quickbarState == null || quickbarState["Candidates"] is not JsonArray rawCandidates) return slots;
        var candidates = rawCandidates.OfType<JsonObject>().ToArray();
        if (candidates.Length == 0) return slots;

        var usedChars = new HashSet<long>();
        int nextSlot = 0;
        foreach (int kind in CoreKinds.Concat(OptionalKinds))
        {
            if (nextSlot >= slots.Length) break;
            var filtered = candidates.Where(c => !usedChars.Contains(N(c["Character"]))).ToArray();
            var picked = PickCandidate(filtered, kind, used, spendablePotions, preferredResearchGroup);
            if (picked == null) continue;
            long ch = N(picked["Character"]);
            if (ch <= 0) continue;
            slots[nextSlot++] = ch;
            usedChars.Add(ch);
        }
        return slots;
    }

    public static QuickbarSlotHit? FindSlot(
        JsonObject? quickbarState,
        int kind,
        IReadOnlyDictionary<long, long>? used = null,
        long? spendablePotions = null,
        int preferredResearchGroup = 0,
        bool visibleOnly = false,
        bool allowCoolingVisible = false)
    {
        if (quickbarState == null || !B(quickbarState["Available"]) || B(quickbarState["TempOnly"]))
            return null;

        int activePage = I(quickbarState["ActivePage"]);
        var candidates = (quickbarState["Candidates"] as JsonArray)?.OfType<JsonObject>().ToArray() ?? [];
        var candidateByChar = candidates
            .Where(c => N(c["Character"]) > 0)
            .GroupBy(c => N(c["Character"]))
            .ToDictionary(g => g.Key, g => g.First());

        var availableCandidates = candidates
            .Where(c => CandidateAvailableForKind(c, kind, used, spendablePotions))
            .ToArray();
        var bestCandidate = availableCandidates.Length > 0
            ? PickCandidate(availableCandidates, kind, used, spendablePotions, preferredResearchGroup)
            : null;

        bool requirePreferredResearch = kind == 6 && preferredResearchGroup > 0
            && availableCandidates.Any(c => N(c["Group"]) == preferredResearchGroup);

        double bestSpeed = 0;
        double bestSpeedDuration = 0;
        if (kind == DailyFieldRoute.MovementSpeedTalent && bestCandidate != null)
        {
            bestSpeed = DailyRegionRouter.D(bestCandidate["Value0"]);
            bestSpeedDuration = DailyRegionRouter.D(bestCandidate["Value1"]);
        }

        bool MatchesCommon(JsonObject row)
        {
            if (N(row["Kind"]) != kind || N(row["Character"]) <= 0 || N(row["Slot"]) is < 1 or > 5) return false;
            long catalyst = N(row["Catalyst"]);
            if (catalyst < 0 || (spendablePotions != null && catalyst > spendablePotions)) return false;
            if (requirePreferredResearch && N(row["Group"]) != preferredResearchGroup) return false;
            if (kind is 3 or 4 or 20 && used != null)
            {
                double limit = DailyRegionRouter.D(row["Value0"]);
                if (limit > 0 && used.GetValueOrDefault(N(row["Group"])) >= limit) return false;
            }
            if (kind == DailyFieldRoute.MovementSpeedTalent)
            {
                double speed = DailyRegionRouter.D(row["Value0"]);
                double duration = DailyRegionRouter.D(row["Value1"]);
                if (!double.IsFinite(speed) || speed <= 0 || !double.IsFinite(duration) || duration <= 0) return false;
                if (bestSpeed > 0 && (speed < bestSpeed || speed == bestSpeed && duration < bestSpeedDuration)) return false;
            }
            // Enforce unified selection parity with settings & SelectTalent so a weaker
            // or higher-cost character left on the user's quickbar never overrides it.
            if (bestCandidate != null)
            {
                if (kind == 6 && !requirePreferredResearch)
                {
                    if (DailyFieldRoute.EffectiveResearchDuration(DailyRegionRouter.D(row["Value1"]))
                        < DailyFieldRoute.EffectiveResearchDuration(DailyRegionRouter.D(bestCandidate["Value1"])))
                        return false;
                    if (N(bestCandidate["Level"]) > 0 && N(row["Level"]) > 0 && N(row["Level"]) < N(bestCandidate["Level"]))
                        return false;
                    if (catalyst > N(bestCandidate["Catalyst"]))
                        return false;
                }
                else if (kind is 2 or 17)
                {
                    if (DailyRegionRouter.D(row["Value1"]) < DailyRegionRouter.D(bestCandidate["Value1"]))
                        return false;
                }
                else if (kind == 4)
                {
                    if (N(bestCandidate["Level"]) > 0 && N(row["Level"]) > 0 && N(row["Level"]) < N(bestCandidate["Level"]))
                        return false;
                    if (catalyst > N(bestCandidate["Catalyst"]))
                        return false;
                }
            }
            return true;
        }

        if (quickbarState["VisibleSlots"] is JsonArray visibleArr)
        {
            var visibleMatch = visibleArr.OfType<JsonObject>()
                .Where(s => B(s["Active"]) && (B(s["Ready"]) || allowCoolingVisible && S(s["Reason"]) == "cooldown") && MatchesCommon(s))
                .OrderByDescending(s => B(s["Ready"]))
                .ThenByDescending(s => kind == 6 && preferredResearchGroup > 0 && N(s["Group"]) == preferredResearchGroup)
                .ThenByDescending(s => kind == DailyFieldRoute.MovementSpeedTalent ? DailyRegionRouter.D(s["Value0"]) : 0)
                .ThenByDescending(s => kind == 6 ? DailyFieldRoute.EffectiveResearchDuration(DailyRegionRouter.D(s["Value1"]))
                    : kind is 2 or DailyFieldRoute.MovementSpeedTalent or 17 ? DailyRegionRouter.D(s["Value1"]) : 0)
                .ThenByDescending(s => N(s["SkillId"]))
                .ThenBy(s => N(s["Catalyst"]))
                .ThenBy(s => N(s["Slot"]))
                .FirstOrDefault();
            if (visibleMatch != null)
            {
                return new QuickbarSlotHit(
                    activePage is >= 1 and <= 3 ? activePage : 1,
                    I(visibleMatch["Slot"]),
                    N(visibleMatch["Character"]),
                    I(visibleMatch["Group"]),
                    I(visibleMatch["Kind"]),
                    I(visibleMatch["Catalyst"]),
                    NeedPageSwitch: false);
            }
        }

        if (visibleOnly || quickbarState["Pages"] is not JsonArray pagesArr)
            return null;

        QuickbarSlotHit? bestCross = null;
        double bestPrimary = double.NegativeInfinity, bestSecondary = double.NegativeInfinity;
        long bestSkill = long.MinValue, bestCatalyst = long.MaxValue;
        foreach (var pageObj in pagesArr.OfType<JsonObject>())
        {
            int page = I(pageObj["Page"]);
            if (page is < 1 or > 3 || page == activePage || pageObj["Entries"] is not JsonArray entriesArr)
                continue;
            foreach (var entry in entriesArr.OfType<JsonObject>())
            {
                if (!MatchesCommon(entry)) continue;
                long ch = N(entry["Character"]);
                if (candidateByChar.TryGetValue(ch, out var cand) && B(cand["Restricted"])) continue;
                double primary = kind == DailyFieldRoute.MovementSpeedTalent ? DailyRegionRouter.D(entry["Value0"])
                    : kind == 6 && preferredResearchGroup > 0 && N(entry["Group"]) == preferredResearchGroup ? 1 : 0;
                double secondary = kind == 6 ? DailyFieldRoute.EffectiveResearchDuration(DailyRegionRouter.D(entry["Value1"]))
                    : kind is 2 or DailyFieldRoute.MovementSpeedTalent or 17 ? DailyRegionRouter.D(entry["Value1"]) : 0;
                long skillId = N(entry["SkillId"]);
                long catalyst = N(entry["Catalyst"]);
                bool better = bestCross == null
                    || primary > bestPrimary
                    || (primary == bestPrimary && secondary > bestSecondary)
                    || (primary == bestPrimary && secondary == bestSecondary && skillId > bestSkill)
                    || (primary == bestPrimary && secondary == bestSecondary && skillId == bestSkill && catalyst < bestCatalyst);
                if (better)
                {
                    bestPrimary = primary;
                    bestSecondary = secondary;
                    bestSkill = skillId;
                    bestCatalyst = catalyst;
                    bestCross = new QuickbarSlotHit(
                        page,
                        I(entry["Slot"]),
                        ch,
                        I(entry["Group"]),
                        I(entry["Kind"]),
                        I(entry["Catalyst"]),
                        NeedPageSwitch: true);
                }
            }
        }
        return bestCross;
    }

    public static QuickbarBackup SnapshotPageFromState(JsonObject quickbarState, JsonObject frame, int page)
    {
        string accountKey = S(frame["AccountKey"]);
        int activePage = I(quickbarState["ActivePage"]);
        var entries = new List<QuickbarBackupEntry>();
        if (quickbarState["Pages"] is JsonArray pages)
        {
            var pageObj = pages.OfType<JsonObject>().FirstOrDefault(p => I(p["Page"]) == page);
            if (pageObj?["Entries"] is JsonArray arr)
            {
                foreach (var row in arr.OfType<JsonObject>())
                {
                    int slot = I(row["Slot"]);
                    long ch = N(row["Character"]);
                    int typeOrder = I(row["TypeOrder"]);
                    int classType = I(row["Kind"]);
                    if (slot is >= 1 and <= 5 && ch > 0 && typeOrder >= 0 && classType >= 0)
                        entries.Add(new QuickbarBackupEntry(slot, ch, typeOrder, classType));
                }
            }
        }
        return new QuickbarBackup(
            BackupSchema,
            accountKey,
            I(frame["ProcessId"]),
            N(frame["ProcessStartTicks"]),
            page,
            activePage is >= 1 and <= 3 ? activePage : 1,
            N(frame["AtUtcTicks"]),
            entries.ToArray());
    }

    internal void NotePageSwitched(int page)
    {
        if (!appliedManagedPreset && readOnlyOriginalPage is >= 1 and <= 3 && page != readOnlyOriginalPage)
            readOnlyPageSwitched = true;
    }

    internal void NoteObserved(JsonObject? quickbarState)
    {
        if (quickbarState == null) return;
        MayHaveQuickbarSpeed = FindSlot(quickbarState, DailyFieldRoute.MovementSpeedTalent) != null;
    }

    public async Task<bool> EnsurePreparedAsync(JsonObject? observed = null)
    {
        if (prepared || workflow.StopRequested) return false;
        JsonObject evidence;
        try { evidence = observed ?? await workflow.Evidence("mainline"); }
        catch (Exception ex) when (ex is StageHostException or DailyStepException or IOException or InvalidDataException) { return false; }

        if (evidence["Frame"] is not JsonObject frame || N(frame["BridgeVersion"]) < MinimumBridgeVersion)
        {
            prepared = true;
            return false;
        }
        var quickbar = ReadState(evidence);
        if (quickbar == null || !B(quickbar["Available"]) || B(quickbar["TempOnly"]) || !B(quickbar["LocalDbLoaded"]))
            return false; // Wait until we enter a normal field pack where quickbar & local preset DB are active.
        if (!DailyFieldRoute.FieldInputReady(frame))
            return false;

        string accountKey = S(frame["AccountKey"]);
        if (!DailyProfiles.ValidKey(accountKey))
        {
            prepared = true;
            return false;
        }

        string path = BackupPath(workflow.Root, accountKey);
        var existing = File.Exists(path) ? DailyJson.TryRead<QuickbarBackup>(path) : null;
        if (existing != null && !ValidBackup(existing, accountKey))
        {
            TryDelete(path);
            existing = null;
        }
        bool sameProcess = existing != null
            && existing.ProcessId == I(frame["ProcessId"])
            && existing.ProcessStartTicks == N(frame["ProcessStartTicks"]);
        bool nativeHasBackup = B(quickbar["HasBackup"]);
        if (existing != null && (!sameProcess || !nativeHasBackup))
        {
            // Game restarted (reloading untouched SQLite presets) or Bridge.Pause() already restored in-memory.
            TryDelete(path);
            existing = null;
        }

        if (!workflow.Settings.General.ManageFieldQuickbar)
        {
            bool changed = false;
            if (existing != null)
            {
                await TryRestoreFromBackupAsync(existing, path, "crash_recovery_disabled");
                changed = true;
                try { evidence = await workflow.Evidence("mainline"); quickbar = ReadState(evidence); }
                catch (Exception ex) when (ex is StageHostException or DailyStepException or IOException) { }
            }
            int active = quickbar == null ? 0 : I(quickbar["ActivePage"]);
            if (active is >= 1 and <= 3) readOnlyOriginalPage = active;
            NoteObserved(quickbar);
            prepared = true;
            return changed;
        }

        var backup = existing ?? SnapshotPageFromState(quickbar, frame, ManagedPage);
        if (existing == null)
            DailyJson.Write(path, backup);

        IReadOnlyDictionary<long, long>? used = null;
        try { used = DailyFieldRoute.Counts(evidence).ToDictionary(r => N(r["groupId"]), r => N(r["useCount"])); }
        catch (Exception ex) when (ex is InvalidDataException or InvalidOperationException or JsonException) { }

        long? spendablePotions = null;
        if (workflow.Driver.PotionPolicy is { } potionPolicy)
        {
            try
            {
                var currency = await workflow.Evidence("dispatch.currency");
                spendablePotions = Math.Max(0, N(R(currency, "dispatch.currency", "Catalyst")) - potionPolicy().TalentPotionReserve);
            }
            catch (Exception ex) when (ex is StageHostException or DailyStepException or IOException or InvalidDataException) { }
        }

        long[] planned = PlanSlots(quickbar, used, spendablePotions, workflow.Settings.General.PreferredResearchGroup);
        if (planned.All(c => c <= 0))
        {
            if (existing == null) TryDelete(path);
            NoteObserved(quickbar);
            prepared = true;
            return false;
        }

        try
        {
            await workflow.Step(O(
                ("ui", "GameFieldDefaultUI"),
                ("operation", "mainline_quickbar_apply"),
                ("value", ManagedPage),
                ("items", Array(planned.Select(id => (JsonNode)JsonValue.Create(id)!))),
                ("reason", "quickbar_apply_managed_preset")));
            appliedManagedPreset = true;
            activeBackup = backup;
            activeBackupPath = path;
            prepared = true;
            var after = ReadState(await workflow.Evidence("mainline"));
            NoteObserved(after);
            workflow.Driver.Diagnostics.Event("quickbar_managed_applied", O(
                ("page", ManagedPage),
                ("original_page", backup.OriginalActivePage),
                ("backup_entries", backup.Entries.Length),
                ("slots", planned),
                ("speed_ready", MayHaveQuickbarSpeed)));
            return true;
        }
        catch (DailyStepException ex) when (ex.Kind == "rejected" && ex.DefinitelyNotDispatched)
        {
            if (existing == null) TryDelete(path);
            workflow.Driver.Diagnostics.Event("quickbar_apply_rejected", O(("reason", ex.Message), ("code", ex.RejectionCode)));
            NoteObserved(quickbar);
            prepared = true;
            return false;
        }
    }

    public async Task RestoreAsync()
    {
        if (restored) return;
        restored = true;

        if (activeBackup != null && activeBackupPath != null)
        {
            if (workflow.StopRequested)
            {
                // Bridge.Pause() restores the in-process backup immediately on pause/stop.
                // Keep the backup file only until the next run verifies HasBackup==false.
                workflow.Driver.Diagnostics.Event("quickbar_restore_delegated_to_bridge", O(("page", activeBackup.Page)));
                return;
            }
            await TryRestoreFromBackupAsync(activeBackup, activeBackupPath, "session_complete");
            return;
        }

        if (readOnlyPageSwitched && readOnlyOriginalPage is >= 1 and <= 3 && !workflow.StopRequested)
        {
            try
            {
                var frame = (await workflow.Observe()).Frame;
                if (!DailyFieldRoute.FieldInputReady(frame)) return;
                await workflow.Step(O(
                    ("ui", "GameFieldDefaultUI"),
                    ("operation", "mainline_quickbar_page"),
                    ("value", readOnlyOriginalPage),
                    ("reason", "quickbar_restore_readonly_page")));
                readOnlyPageSwitched = false;
            }
            catch (Exception ex) when (ex is StageHostException or DailyStepException or IOException)
            {
                workflow.Driver.Diagnostics.Event("quickbar_readonly_page_restore_skipped", O(("page", readOnlyOriginalPage), ("error", ex.Message)));
            }
        }
    }

    private async Task TryRestoreFromBackupAsync(QuickbarBackup backup, string path, string reason)
    {
        try
        {
            var frame = (await workflow.Observe()).Frame;
            if (!DailyFieldRoute.FieldInputReady(frame))
            {
                workflow.Driver.Diagnostics.Event("quickbar_restore_deferred", O(("reason", reason), ("detail", "field_not_ready")));
                return;
            }
            if (S(frame["AccountKey"]) != backup.AccountKey)
            {
                workflow.Driver.Diagnostics.Event("quickbar_restore_deferred", O(("reason", reason), ("detail", "account_changed")));
                return;
            }
            long[] items = FlattenRestoreItems(backup.Entries);
            await workflow.Step(O(
                ("ui", "GameFieldDefaultUI"),
                ("operation", "mainline_quickbar_restore"),
                ("value", EncodeRestoreValue(backup.Page, backup.OriginalActivePage)),
                ("items", Array(items.Select(x => (JsonNode)JsonValue.Create(x)!))),
                ("reason", "quickbar_restore_" + reason)));
            TryDelete(path);
            activeBackup = null;
            activeBackupPath = null;
            appliedManagedPreset = false;
            workflow.Driver.Diagnostics.Event("quickbar_managed_restored", O(
                ("page", backup.Page),
                ("original_page", backup.OriginalActivePage),
                ("entries", backup.Entries.Length),
                ("reason", reason)));
        }
        catch (Exception ex) when (ex is StageHostException or DailyStepException or IOException)
        {
            workflow.Driver.Diagnostics.Event("quickbar_restore_deferred", O(("reason", reason), ("error", ex.Message)));
        }
    }

    private static void TryDelete(string path)
    {
        try { if (File.Exists(path)) File.Delete(path); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    public ValueTask DisposeAsync() => new(RestoreAsync());
}
