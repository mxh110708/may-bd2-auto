namespace Dustweave.LastNight;

public sealed record LastNightGameState(LastNightInputs Inputs, LastNightPlan Plan, bool Authoritative, bool SaveInFlight);

/// <summary>The adapter owns the host control lease and game-thread identity
/// check. SaveIfCurrent must reread and compare immediately before calling the
/// native combined deck/equipment save. It must never start a battle.</summary>
public interface ILastNightSaveSession
{
    Task<LastNightGameState> ReadAsync(CancellationToken token);
    Task SaveIfCurrentAsync(string operation, LastNightGameState expected, LastNightPlan target, CancellationToken token);
}

public enum LastNightSaveStatus { Prepared, Waiting, Dispatched, Saved, Conflict, ResourcesChanged }
public sealed record LastNightSaveRecord(string Id, string Account, string Player, string Server,
    string RulesFingerprint, string InventoryFingerprint, LastNightPlan Before, LastNightPlan Target,
    LastNightSaveStatus Status, int Attempts, string Detail)
{
    public bool ApplyMainOptions { get; init; }
    public string BaseInventoryFingerprint { get; init; } = "";
    public LastNightMainOptionChange[]? MainOptionChanges { get; init; }
}

/// <summary>Restartable, idempotent mode configuration save. A timeout is not a
/// failed save. Every continuation first observes server state and adopts a
/// matching result, including one applied manually with no callback receipt.</summary>
public sealed class LastNightSave(string path)
{
    private readonly SemaphoreSlim gate = new(1, 1);

    public LastNightSaveRecord Prepare(LastNightInputs inputs, LastNightPlan before, LastNightPlan target) =>
        Prepare(inputs, before, target, applyMainOptions: false);

    public LastNightSaveRecord Prepare(LastNightInputs inputs, LastNightPlan before, LastNightPlan target, bool applyMainOptions)
    {
        inputs.Validate(before, allowEmptyFrontline: true); inputs.Validate(target);
        if (File.Exists(path)) throw new InvalidOperationException("lastnight.save_record_exists");
        var effectiveTarget = applyMainOptions ? target.Copy() : target.WithoutMainOptions();
        var changes = BuildMainOptionChanges(inputs, effectiveTarget);
        bool withOptions = applyMainOptions && changes.Length > 0;
        var record = new LastNightSaveRecord(Guid.NewGuid().ToString("N"), inputs.Account, inputs.Player, inputs.Server,
            inputs.RulesFingerprint, inputs.InventoryFingerprint, before.WithoutMainOptions(), effectiveTarget, LastNightSaveStatus.Prepared, 0, "")
        {
            ApplyMainOptions = withOptions,
            BaseInventoryFingerprint = withOptions ? inputs.BaseInventoryFingerprint : "",
            MainOptionChanges = withOptions ? changes : null
        };
        DailyJson.Write(path, record);
        var saved = Read();
        if (saved.Id != record.Id || saved.Target.Fingerprint != effectiveTarget.Fingerprint || saved.Before.Fingerprint != record.Before.Fingerprint)
            throw new IOException("lastnight.save_record_unreadable");
        return saved;
    }

    public static LastNightMainOptionChange[] BuildMainOptionChanges(LastNightInputs inputs, LastNightPlan target)
    {
        var overrides = target.NormalizedMainOptions;
        if (overrides.Length == 0) return [];
        var gear = inputs.Equipment.ToDictionary(e => e.Id);
        var list = new LastNightMainOptionChange[overrides.Length];
        for (int i = 0; i < overrides.Length; i++)
        {
            var opt = overrides[i];
            int fromId = gear.TryGetValue(opt.Equipment, out var item) && item.SwitchableMainOption is { } sw && sw.GroupId == opt.GroupId
                ? sw.CurrentOptionId
                : PartnerOption(opt.OptionId);
            if (!LastNightExclusiveOptions.IsOffensivePair(fromId, opt.OptionId))
                throw new InvalidDataException("lastnight.main_option_invalid");
            list[i] = new LastNightMainOptionChange(opt.Equipment, opt.GroupId, fromId, opt.OptionId);
        }
        return list;
    }

    static int PartnerOption(int optionId) => optionId switch { 3 => 4, 4 => 3, 5 => 6, 6 => 5, 9 => 10, 10 => 9, _ => 0 };

    static bool MatchesTarget(LastNightSaveRecord record, LastNightGameState actual)
    {
        if (actual.Plan.WithoutMainOptions().Fingerprint != record.Target.WithoutMainOptions().Fingerprint)
            return false;
        if (!record.ApplyMainOptions || record.MainOptionChanges is not { Length: > 0 } changes)
            return true;
        var gear = actual.Inputs.Equipment.ToDictionary(e => e.Id);
        foreach (var change in changes)
        {
            if (!gear.TryGetValue(change.Equipment, out var item) || item.SwitchableMainOption is not { } sw ||
                sw.GroupId != change.GroupId || sw.CurrentOptionId != change.ToOptionId)
                return false;
        }
        return true;
    }

    static bool ResourcesCompatible(LastNightSaveRecord record, LastNightGameState actual)
    {
        if (actual.Inputs.RulesFingerprint != record.RulesFingerprint) return false;
        if (!record.ApplyMainOptions || record.MainOptionChanges is not { Length: > 0 } changes)
            return actual.Inputs.InventoryFingerprint == record.InventoryFingerprint;
        if (actual.Inputs.InventoryFingerprint == record.InventoryFingerprint) return true;
        if (record.BaseInventoryFingerprint.Length == 0 || actual.Inputs.BaseInventoryFingerprint != record.BaseInventoryFingerprint)
            return false;
        var gear = actual.Inputs.Equipment.ToDictionary(e => e.Id);
        foreach (var change in changes)
        {
            if (!gear.TryGetValue(change.Equipment, out var item) || item.SwitchableMainOption is not { } sw ||
                sw.GroupId != change.GroupId || (sw.CurrentOptionId != change.FromOptionId && sw.CurrentOptionId != change.ToOptionId))
                return false;
        }
        return true;
    }

    static bool MainOptionsUnchanged(LastNightSaveRecord record, LastNightGameState actual)
    {
        if (!record.ApplyMainOptions || record.MainOptionChanges is not { Length: > 0 } changes) return true;
        var gear = actual.Inputs.Equipment.ToDictionary(e => e.Id);
        foreach (var change in changes)
        {
            if (!gear.TryGetValue(change.Equipment, out var item) || item.SwitchableMainOption is not { } sw ||
                sw.GroupId != change.GroupId || sw.CurrentOptionId != change.FromOptionId)
                return false;
        }
        return true;
    }

    static bool MainOptionsProgressed(LastNightSaveRecord record, LastNightGameState actual)
    {
        if (!record.ApplyMainOptions || record.MainOptionChanges is not { Length: > 0 } changes) return false;
        var gear = actual.Inputs.Equipment.ToDictionary(e => e.Id);
        bool anyApplied = false;
        foreach (var change in changes)
        {
            if (!gear.TryGetValue(change.Equipment, out var item) || item.SwitchableMainOption is not { } sw ||
                sw.GroupId != change.GroupId || (sw.CurrentOptionId != change.FromOptionId && sw.CurrentOptionId != change.ToOptionId))
                return false;
            if (sw.CurrentOptionId == change.ToOptionId) anyApplied = true;
        }
        return anyApplied;
    }

    static bool MatchesBefore(LastNightSaveRecord record, LastNightGameState actual) =>
        actual.Plan.WithoutMainOptions().Fingerprint == record.Before.WithoutMainOptions().Fingerprint &&
        MainOptionsUnchanged(record, actual);

    static bool PartialTargetState(LastNightSaveRecord record, LastNightGameState actual)
    {
        if (record.Attempts == 0) return false;
        bool deckMatchesBefore = actual.Plan.WithoutMainOptions().Fingerprint == record.Before.WithoutMainOptions().Fingerprint;
        bool deckProgressed = !deckMatchesBefore && PartialTarget(record, actual.Plan);
        if (!deckMatchesBefore && !deckProgressed) return false;
        if (!record.ApplyMainOptions) return deckProgressed;
        bool optUnchanged = MainOptionsUnchanged(record, actual);
        bool optProgressed = !optUnchanged && MainOptionsProgressed(record, actual);
        if (!optUnchanged && !optProgressed) return false;
        return deckProgressed || optProgressed;
    }

    static string StateIdentity(LastNightSaveRecord record, LastNightGameState state)
    {
        if (!record.ApplyMainOptions) return state.Plan.Fingerprint;
        return state.Plan.WithoutMainOptions().Fingerprint + "|" + state.Inputs.InventoryFingerprint;
    }

    public LastNightSaveRecord Read() => DailyJson.TryRead<LastNightSaveRecord>(path)
        ?? throw new IOException("lastnight.save_record_unreadable");

    // If readback contains a mixture of original and target allocations,
    // recover only changes belonging to our dispatched target. An unrelated
    // manual edit remains a conflict; never infer missing physical equipment.
    static bool PartialTarget(LastNightSaveRecord record, LastNightPlan actual)
    {
        if (record.Attempts == 0 ||
            !actual.Fighters.SequenceEqual(record.Before.Fighters) && !actual.Fighters.SequenceEqual(record.Target.Fighters)) return false;
        var before = record.Before.Loadouts.ToDictionary(l => l.Character);
        var target = record.Target.Loadouts.ToDictionary(l => l.Character);
        if (actual.Loadouts.Length != before.Count || actual.Loadouts.Length != target.Count) return false;
        bool progressed = !actual.Fighters.SequenceEqual(record.Before.Fighters);
        foreach (var load in actual.Loadouts)
        {
            if (!before.TryGetValue(load.Character, out var old) || !target.TryGetValue(load.Character, out var next) ||
                load.ConnectPotentialCostume != old.ConnectPotentialCostume || load.ConnectPotentialCostume != next.ConnectPotentialCostume)
                return false;
            for (int slot = 0; slot < LastNightInputs.EquipmentSlots; slot++)
            {
                long value = load.Equipment[slot], original = old.Equipment[slot], desired = next.Equipment[slot];
                if (value == original) continue;
                // Zero is also a valid intermediate state when an item is
                // being moved, but only on a slot this save intended to alter.
                if (value != desired && !(value == 0 && original != desired)) return false;
                progressed = true;
            }
        }
        return progressed;
    }

    /// <summary>Resolve an earlier uncertain save without sending anything.
    /// Prepared means the authoritative original or a recoverable partial
    /// target is present with no request in flight. Continue can complete it;
    /// a new explicit save may supersede it.</summary>
    public async Task<LastNightSaveRecord> ReconcileAsync(ILastNightSaveSession session, CancellationToken token = default)
    {
        await gate.WaitAsync(token);
        try
        {
            var record = Read();
            LastNightSaveRecord Store(LastNightSaveStatus status, string detail = "")
            {
                record = record with { Status = status, Detail = detail }; DailyJson.Write(path, record); return record;
            }
            LastNightGameState actual;
            try { actual = await session.ReadAsync(token).ConfigureAwait(false); }
            catch (Exception error) when (error is IOException or TimeoutException)
            { return Store(LastNightSaveStatus.Waiting, error.Message); }
            token.ThrowIfCancellationRequested();
            if (!actual.Authoritative) return Store(LastNightSaveStatus.Waiting, "lastnight.read_again");
            if (actual.Inputs.Account != record.Account || actual.Inputs.Player != record.Player || actual.Inputs.Server != record.Server)
                return Store(LastNightSaveStatus.Conflict, "lastnight.account_changed");
            actual.Inputs.Validate(actual.Plan, allowEmptyFrontline:true);
            if (actual.SaveInFlight) return Store(LastNightSaveStatus.Waiting, "lastnight.save_in_progress");
            if (MatchesTarget(record, actual) && ResourcesCompatible(record, actual)) return Store(LastNightSaveStatus.Saved);
            if (!ResourcesCompatible(record, actual))
                return Store(LastNightSaveStatus.ResourcesChanged, "lastnight.recalculate");
            if (MatchesBefore(record, actual))
                return Store(LastNightSaveStatus.Prepared);
            if (!PartialTargetState(record, actual))
                return Store(LastNightSaveStatus.Conflict, "lastnight.deck_changed");
            return Store(LastNightSaveStatus.Prepared, "lastnight.partially_applied");
        }
        finally { gate.Release(); }
    }

    public async Task<LastNightSaveRecord> ContinueAsync(ILastNightSaveSession session, CancellationToken token = default)
    {
        await gate.WaitAsync(token);
        try
        {
            var record = Read();
            LastNightSaveRecord Store(LastNightSaveStatus status, string detail = "")
            {
                record = record with { Status = status, Detail = detail }; DailyJson.Write(path, record); return record;
            }
            LastNightGameState actual;
            try { actual = await session.ReadAsync(token); }
            catch (Exception error) when (error is IOException or TimeoutException)
            { return Store(LastNightSaveStatus.Waiting, error.Message); }
            if (!actual.Authoritative) return Store(LastNightSaveStatus.Waiting, "lastnight.read_again");
            if (actual.Inputs.Account != record.Account || actual.Inputs.Player != record.Player || actual.Inputs.Server != record.Server)
                return Store(LastNightSaveStatus.Conflict, "lastnight.account_changed");
            actual.Inputs.Validate(actual.Plan, allowEmptyFrontline: true);
            // A native response/readback is sufficient; no extra historic
            // receipt is required after a restart or a manual successful save.
            if (MatchesTarget(record, actual) && ResourcesCompatible(record, actual) && !actual.SaveInFlight)
                return Store(LastNightSaveStatus.Saved);
            if (actual.SaveInFlight) return Store(LastNightSaveStatus.Waiting, "lastnight.save_in_progress");
            if (!ResourcesCompatible(record, actual))
                return Store(LastNightSaveStatus.ResourcesChanged, "lastnight.recalculate");
            if (!MatchesBefore(record, actual) && !PartialTargetState(record, actual))
                return Store(LastNightSaveStatus.Conflict, "lastnight.deck_changed");
            actual.Inputs.Validate(RemainingTarget(record, actual));
            // At most one automatic completion after the first write. Every
            // repair rebinds the native compare-and-save to the newly observed
            // configuration. The original backup and exact target stay intact.
            for (int attempt = 0; attempt < 2; attempt++)
            {
                token.ThrowIfCancellationRequested();
                record = record with { Attempts = checked(record.Attempts + 1) };
                Store(LastNightSaveStatus.Dispatched);
                try
                {
                    var dispatchTarget = RemainingTarget(record, actual);
                    try { await session.SaveIfCurrentAsync(record.Id, actual, dispatchTarget, token); }
                    catch (IOException error) when (error.Message == "lastnight.readback_changed")
                    {
                        // The live adapter reports a mismatched completed
                        // readback as IOException. Read fresh before deciding;
                        // arbitrary transport/timeouts do not authorize retry.
                    }
                    var after = await session.ReadAsync(token);
                    token.ThrowIfCancellationRequested();
                    if (!after.Authoritative) return Store(LastNightSaveStatus.Waiting, "lastnight.read_again");
                    if (after.Inputs.Account != record.Account || after.Inputs.Player != record.Player || after.Inputs.Server != record.Server)
                        return Store(LastNightSaveStatus.Conflict, "lastnight.account_changed");
                    if (after.SaveInFlight) return Store(LastNightSaveStatus.Waiting, "lastnight.save_in_progress");
                    after.Inputs.Validate(after.Plan, allowEmptyFrontline: true);
                    if (MatchesTarget(record, after) && ResourcesCompatible(record, after)) return Store(LastNightSaveStatus.Saved);
                    if (!ResourcesCompatible(record, after))
                        return Store(LastNightSaveStatus.ResourcesChanged, "lastnight.recalculate");
                    bool partial = PartialTargetState(record, after);
                    if (!MatchesBefore(record, after) && !partial)
                        return Store(LastNightSaveStatus.Conflict, "lastnight.deck_changed");
                    if (!partial || StateIdentity(record, after) == StateIdentity(record, actual))
                        return Store(LastNightSaveStatus.Waiting, "lastnight.read_again");
                    after.Inputs.Validate(RemainingTarget(record, after));
                    actual = after;
                }
                catch (Exception error) when (error is IOException or TimeoutException or OperationCanceledException)
                {
                    // Stop remains effective; uncertain dispatch evidence is kept.
                    // The next invocation reconciles first and never loops a save.
                    Store(LastNightSaveStatus.Waiting, error.Message);
                    if (error is OperationCanceledException) throw;
                    return record;
                }
            }
            return Store(LastNightSaveStatus.Waiting, "lastnight.read_again");
        }
        finally { gate.Release(); }
    }

    static LastNightPlan RemainingTarget(LastNightSaveRecord record, LastNightGameState actual)
    {
        var copy = record.Target.WithoutMainOptions();
        if (!record.ApplyMainOptions || record.MainOptionChanges is not { Length: > 0 } changes)
            return copy;
        var gear = actual.Inputs.Equipment.ToDictionary(e => e.Id);
        var pending = new List<LastNightMainOptionOverride>();
        foreach (var change in changes)
        {
            if (gear.TryGetValue(change.Equipment, out var item) && item.SwitchableMainOption is { } sw &&
                sw.GroupId == change.GroupId && sw.CurrentOptionId == change.ToOptionId)
                continue;
            pending.Add(new LastNightMainOptionOverride(change.Equipment, change.GroupId, change.ToOptionId));
        }
        return pending.Count > 0 ? copy with { MainOptions = pending.ToArray() } : copy;
    }
}
