namespace Dustweave;

public sealed record DailyMirrorScheduleSettings(string Start = "countdown", int CountdownMinutes = 5,
    string StartLocal = "", string Limit = "count", int Matches = 10, int DurationMinutes = 60,
    string EndLocal = "", bool AllowPaid = false);

public sealed record DailyMirrorSchedulePlan(string Id, string Account, DateTimeOffset StartUtc,
    string Limit, int Matches, int DurationMinutes, DateTimeOffset? EndUtc, bool AllowPaid)
{
    public long CountdownDueTick { get; init; }
    public static DailyMirrorSchedulePlan Create(string account, DailyMirrorScheduleSettings settings, DateTimeOffset now, TimeZoneInfo zone)
    {
        if (!DailyProfiles.ValidKey(account)) throw new ArgumentException("mirror.timer.account_required");
        DateTimeOffset Local(string value)
        {
            if (!DateTime.TryParseExact(value.Trim(), "yyyy-MM-dd HH:mm", System.Globalization.CultureInfo.InvariantCulture,
                    System.Globalization.DateTimeStyles.None, out var local) || zone.IsInvalidTime(local) || zone.IsAmbiguousTime(local))
                throw new ArgumentException("mirror.timer.invalid_time");
            return new DateTimeOffset(TimeZoneInfo.ConvertTimeToUtc(DateTime.SpecifyKind(local, DateTimeKind.Unspecified), zone));
        }
        if (settings.Start is not ("countdown" or "scheduled") || settings.Limit is not ("count" or "duration" or "end"))
            throw new ArgumentException("mirror.timer.invalid_settings");
        if (settings.CountdownMinutes is < 0 or > 10080 || settings.Matches is < 1 or > 100000 || settings.DurationMinutes is < 1 or > 10080)
            throw new ArgumentException("mirror.timer.invalid_settings");
        var start = settings.Start == "countdown" ? now.AddMinutes(settings.CountdownMinutes) : Local(settings.StartLocal);
        if (start < now.AddSeconds(-1)) throw new ArgumentException("mirror.timer.past_start");
        DateTimeOffset? end = settings.Limit == "end" ? Local(settings.EndLocal) : null;
        if (end <= start) throw new ArgumentException("mirror.timer.end_before_start");
        return new(Guid.NewGuid().ToString("N"), account, start, settings.Limit, settings.Matches, settings.DurationMinutes, end, settings.AllowPaid)
            { CountdownDueTick = settings.Start == "countdown" ? Environment.TickCount64 + settings.CountdownMinutes * 60000L : 0 };
    }
}

public sealed record DailyMirrorScheduleResult(string State, int Completed, int Unconfirmed, long PaidSpent, bool Restarted, string Reason);
public sealed record DailyMirrorScheduleRecord(DailyMirrorSchedulePlan Plan, DailyMirrorScheduleResult Result, DateTimeOffset AtUtc, GameInstance? Game);
public sealed record DailyMirrorScheduledBatch(int Completed, long PaidSpent, string Unavailable = "");

public interface IDailyMirrorScheduledBattle
{
    Task ConnectAsync(CancellationToken token);
    Task<DailyMirrorScheduledBatch> BattleAsync(int maximumMatches, bool allowPaid, Action<int> submitted, CancellationToken token);
    Task RestartAsync(CancellationToken token);
}

/// <summary>Counts accepted battles, reserves uncertain dispatches, and never retries a login twice.</summary>
public static class DailyMirrorSchedule
{
    public static bool Recoverable(Exception error) => error is IOException or TimeoutException ||
        error is StageHostException { Kind: "network" } ||
        error is StageHostException { Kind: "pending", TransportTimedOut: true } ||
        error is StageHostException { Kind: "pending" } pending && pending.Message.StartsWith("mirror.batch_stalled", StringComparison.Ordinal);

    public static async Task<DailyMirrorScheduleResult> RunAsync(DailyMirrorSchedulePlan plan, IDailyMirrorScheduledBattle battle,
        Action<DailyMirrorScheduleResult> save, Action<string> report, Action<DateTimeOffset?, TimeSpan?> armDeadline,
        CancellationToken token, Func<DateTimeOffset>? clock = null, Func<TimeSpan, CancellationToken, Task>? delay = null)
    {
        clock ??= () => DateTimeOffset.UtcNow;
        delay ??= (duration, ct) => Task.Delay(duration, ct);
        int completed = 0, uncertain = 0; long paid = 0; bool restarted = false;
        DailyMirrorScheduleResult State(string state, string reason = "") => new(state, completed, uncertain, paid, restarted, reason);
        save(State("waiting")); report("mirror.timer.waiting");
        try
        {
            while (plan.CountdownDueTick > 0 ? Environment.TickCount64 < plan.CountdownDueTick : clock() < plan.StartUtc)
            { token.ThrowIfCancellationRequested(); await delay(TimeSpan.FromMilliseconds(250), token); }
            token.ThrowIfCancellationRequested();
            armDeadline(plan.EndUtc, plan.Limit == "duration" ? TimeSpan.FromMinutes(plan.DurationMinutes) : null);
            if (plan.EndUtc <= clock()) return State("completed", "deadline");
            bool connected = false;
            while (true)
            {
                token.ThrowIfCancellationRequested();
                try
                {
                    if (!connected)
                    {
                        save(State("connecting")); report("mirror.timer.connecting");
                        using var attempt = CancellationTokenSource.CreateLinkedTokenSource(token);
                        attempt.CancelAfter(TimeSpan.FromMinutes(3));
                        try { await battle.ConnectAsync(attempt.Token).WaitAsync(TimeSpan.FromMinutes(3), token); }
                        catch (OperationCanceledException) when (!token.IsCancellationRequested && attempt.IsCancellationRequested)
                        { throw new TimeoutException("Mirror connection timed out"); }
                        catch { attempt.Cancel(); throw; }
                        connected = true;
                    }
                    // An uncertain submitted batch consumes its entire reservation. A fresh
                    // session may continue the remaining budget, but never replays that batch.
                    int remaining = plan.Limit == "count" ? plan.Matches - completed - uncertain : int.MaxValue;
                    if (remaining <= 0) return State(uncertain == 0 ? "completed" : "interrupted", uncertain == 0 ? "count" : "unconfirmed");
                    int reserved = 0;
                    save(State("running")); report("mirror.timer.running");
                    var batch = await battle.BattleAsync(Math.Min(10, remaining), plan.AllowPaid, n =>
                    {
                        token.ThrowIfCancellationRequested();
                        if (reserved != 0 || n < 1 || n > Math.Min(10, remaining)) throw new InvalidOperationException("Invalid scheduled battle reservation");
                        reserved = n; uncertain += n;
                        save(State("running")); // Flush BEFORE the native consuming request.
                    }, token).WaitAsync(token);
                    if (batch.Completed != reserved || batch.PaidSpent < 0 || !plan.AllowPaid && batch.PaidSpent != 0)
                        throw new InvalidDataException("Scheduled battle receipt differs from its reservation");
                    uncertain -= reserved; completed += batch.Completed; paid += batch.PaidSpent;
                    save(State("running"));
                    if (batch.Unavailable.Length > 0)
                    {
                        if (plan.Limit == "count") return State("interrupted", batch.Unavailable);
                        save(State("waiting_end", batch.Unavailable)); report("mirror.timer.waiting_end");
                        // No further submissions when the game reports no usable tickets or
                        // a closed season. The independent deadline owner still closes it.
                        while (true) await delay(TimeSpan.FromSeconds(1), token);
                    }
                    if (reserved == 0) throw new InvalidDataException("Empty scheduled battle batch");
                }
                catch (Exception error) when (!token.IsCancellationRequested && Recoverable(error))
                {
                    if (restarted) return State("interrupted", "recovery_failed: " + error.Message);
                    restarted = true; save(State("restarting", error.Message)); report("mirror.timer.restarting");
                    try { await battle.RestartAsync(token).WaitAsync(TimeSpan.FromMinutes(4), token); }
                    catch (Exception failure) when (!token.IsCancellationRequested) { return State("interrupted", "recovery_failed: " + failure.Message); }
                    connected = false;
                }
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { return State("cancelled", "cancelled"); }
        catch (Exception error) { return State("interrupted", error.ToString()); }
    }
}
