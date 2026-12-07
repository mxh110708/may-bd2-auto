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
    LastNightSaveStatus Status, int Attempts, string Detail);

/// <summary>Restartable, idempotent mode configuration save. A timeout is not a
/// failed save. Every continuation first observes server state and adopts a
/// matching result, including one applied manually with no callback receipt.</summary>
public sealed class LastNightSave(string path)
{
    private readonly SemaphoreSlim gate = new(1, 1);

    public LastNightSaveRecord Prepare(LastNightInputs inputs, LastNightPlan before, LastNightPlan target)
    {
        inputs.Validate(before, allowEmptyFrontline: true); inputs.Validate(target);
        if (File.Exists(path)) throw new InvalidOperationException("lastnight.save_record_exists");
        var record = new LastNightSaveRecord(Guid.NewGuid().ToString("N"), inputs.Account, inputs.Player, inputs.Server,
            inputs.RulesFingerprint, inputs.InventoryFingerprint, before.Copy(), target.Copy(), LastNightSaveStatus.Prepared, 0, "");
        DailyJson.Write(path, record);
        var saved = Read();
        if (saved.Id != record.Id || saved.Target.Fingerprint != target.Fingerprint || saved.Before.Fingerprint != before.Fingerprint)
            throw new IOException("lastnight.save_record_unreadable");
        return saved;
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
            if (actual.Plan.Fingerprint == record.Target.Fingerprint) return Store(LastNightSaveStatus.Saved);
            if (actual.Inputs.RulesFingerprint != record.RulesFingerprint || actual.Inputs.InventoryFingerprint != record.InventoryFingerprint)
                return Store(LastNightSaveStatus.ResourcesChanged, "lastnight.recalculate");
            if (actual.Plan.Fingerprint == record.Before.Fingerprint)
                return Store(LastNightSaveStatus.Prepared);
            if (!PartialTarget(record, actual.Plan))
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
            if (actual.Plan.Fingerprint == record.Target.Fingerprint && !actual.SaveInFlight)
                return Store(LastNightSaveStatus.Saved);
            if (actual.SaveInFlight) return Store(LastNightSaveStatus.Waiting, "lastnight.save_in_progress");
            if (actual.Inputs.RulesFingerprint != record.RulesFingerprint || actual.Inputs.InventoryFingerprint != record.InventoryFingerprint)
                return Store(LastNightSaveStatus.ResourcesChanged, "lastnight.recalculate");
            if (actual.Plan.Fingerprint != record.Before.Fingerprint && !PartialTarget(record, actual.Plan))
                return Store(LastNightSaveStatus.Conflict, "lastnight.deck_changed");
            actual.Inputs.Validate(record.Target);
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
                    try { await session.SaveIfCurrentAsync(record.Id, actual, record.Target.Copy(), token); }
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
                    if (after.Plan.Fingerprint == record.Target.Fingerprint) return Store(LastNightSaveStatus.Saved);
                    if (after.Inputs.RulesFingerprint != record.RulesFingerprint || after.Inputs.InventoryFingerprint != record.InventoryFingerprint)
                        return Store(LastNightSaveStatus.ResourcesChanged, "lastnight.recalculate");
                    bool partial = PartialTarget(record, after.Plan);
                    if (after.Plan.Fingerprint != record.Before.Fingerprint && !partial)
                        return Store(LastNightSaveStatus.Conflict, "lastnight.deck_changed");
                    if (!partial || after.Plan.Fingerprint == actual.Plan.Fingerprint)
                        return Store(LastNightSaveStatus.Waiting, "lastnight.read_again");
                    after.Inputs.Validate(record.Target);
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
}
