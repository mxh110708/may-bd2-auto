using System.Text.Json;

namespace Dustweave;

/// <summary>
/// Resolves BrownDust2's authoritative game day (daily reset at KST 09:00 = UTC 00:00, no DST).
/// Prefers calibrated game-server clock snapshots persisted by <see cref="DailyQueuePeriod"/>,
/// and falls back cleanly to timezone-independent UTC when no snapshot is available.
/// </summary>
public static class DailyGameClock
{
    public static readonly DayOfWeek[] OrderedWeekdays =
    [
        DayOfWeek.Monday,
        DayOfWeek.Tuesday,
        DayOfWeek.Wednesday,
        DayOfWeek.Thursday,
        DayOfWeek.Friday,
        DayOfWeek.Saturday,
        DayOfWeek.Sunday
    ];

    private static readonly TimeSpan KstOffset = TimeSpan.FromHours(9);
    private static readonly long MaxClockSkewBackwardTicks = TimeSpan.FromMinutes(5).Ticks;
    private static readonly long MaxSnapshotAgeTicks = TimeSpan.FromDays(14).Ticks;

    /// <summary>
    /// BD2 resets daily at KST 09:00 (UTC+9), which is strictly UTC 00:00 because KST has no DST.
    /// </summary>
    public static DateOnly GameDate(DateTimeOffset utcNow) => DateOnly.FromDateTime(utcNow.UtcDateTime);

    public static DayOfWeek GameDayOfWeek(DateTimeOffset utcNow) => utcNow.UtcDateTime.DayOfWeek;

    /// <summary>
    /// Converts a server-reported next daily reset timestamp (KST 09:00 of next game day)
    /// into the current game day's <see cref="DayOfWeek"/>.
    /// </summary>
    public static DayOfWeek DayOfWeekFromResetTicks(long resetTicksKst)
    {
        if (resetTicksKst <= TimeSpan.FromDays(1).Ticks || resetTicksKst > DateTime.MaxValue.Ticks)
            throw new ArgumentOutOfRangeException(nameof(resetTicksKst));
        return new DateTime(resetTicksKst, DateTimeKind.Unspecified).AddDays(-1).DayOfWeek;
    }

    public static (DayOfWeek Day, bool ServerCalibrated) ResolveGameDay(DateTimeOffset utcNow, DailySnapshot? snapshot = null)
    {
        if (snapshot?.Guild is { } g
            && g.ServerTicks > KstOffset.Ticks && g.ServerTicks <= DateTime.MaxValue.Ticks
            && g.ResetTicks > g.ServerTicks && g.ResetTicks <= DateTime.MaxValue.Ticks
            && snapshot.FrameUtcTicks > 0)
        {
            long elapsed = utcNow.UtcTicks - snapshot.FrameUtcTicks;
            if (elapsed >= -MaxClockSkewBackwardTicks && elapsed <= MaxSnapshotAgeTicks)
            {
                long projectedServerKst = g.ServerTicks + elapsed;
                if (projectedServerKst > KstOffset.Ticks && projectedServerKst <= DateTime.MaxValue.Ticks)
                {
                    if (projectedServerKst < g.ResetTicks)
                        return (DayOfWeekFromResetTicks(g.ResetTicks), true);
                    var gameDate = new DateTime(projectedServerKst, DateTimeKind.Unspecified).Add(-KstOffset).Date;
                    return (gameDate.DayOfWeek, true);
                }
            }
        }
        return (GameDayOfWeek(utcNow), false);
    }

    public static (DayOfWeek Day, bool ServerCalibrated) CurrentGameDay(string? root, DailySnapshot? liveSnapshot = null, DateTimeOffset? utcNow = null)
    {
        var now = utcNow ?? DateTimeOffset.UtcNow;
        if (liveSnapshot != null)
        {
            var fromLive = ResolveGameDay(now, liveSnapshot);
            if (fromLive.ServerCalibrated) return fromLive;
        }
        if (!string.IsNullOrWhiteSpace(root))
        {
            var persisted = LatestClockSnapshot(root);
            if (persisted != null)
            {
                var fromPersisted = ResolveGameDay(now, persisted);
                if (fromPersisted.ServerCalibrated) return fromPersisted;
            }
        }
        return (GameDayOfWeek(now), false);
    }

    public static DailySnapshot? LatestClockSnapshot(string root)
    {
        DailySnapshot? best = null;
        void Consider(string path)
        {
            if (!File.Exists(path)) return;
            try
            {
                using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
                var snap = JsonSerializer.Deserialize<DailySnapshot>(stream, DailyJson.Options);
                if (snap?.Guild is { ServerTicks: > 0, ResetTicks: > 0 } g && g.ResetTicks > g.ServerTicks && snap.FrameUtcTicks > 0
                    && (best == null || snap.FrameUtcTicks > best.FrameUtcTicks))
                    best = snap;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { }
        }
        string clocksDir = Path.Combine(root, "queue-clocks");
        if (Directory.Exists(clocksDir))
        {
            try
            {
                foreach (string file in Directory.EnumerateFiles(clocksDir, "*.json"))
                    Consider(file);
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
        }
        Consider(Path.Combine(root, "snapshot.json"));
        return best;
    }
}
