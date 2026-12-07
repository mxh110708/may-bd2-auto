using System;
using System.Diagnostics;

namespace BD2Territory
{
 public static class TerritoryClock
 {
  private static readonly Stopwatch Watch = Stopwatch.StartNew();
  // Offset by one day so (now - 0) exceeds every initial throttle/cooldown
  // window on tick 1, while staying positive and far from Int64 overflow.
  private static readonly long BaseTicks = TimeSpan.TicksPerDay;
  public const long DefaultFutureSkewToleranceTicks = 5 * TimeSpan.TicksPerSecond;

  public static long NowTicks() => BaseTicks + Watch.Elapsed.Ticks;

  public static bool IsFutureClockSkew(long submittedUtc, long utcNow, long toleranceTicks = DefaultFutureSkewToleranceTicks)
   => submittedUtc > 0 && submittedUtc - utcNow > toleranceTicks;

  // Compute how long a pending transaction has been waiting without letting
  // a wall-clock backward jump stall recovery for hours.
  // - submittedMono > 0 (this runtime instance submitted it): purely monotonic.
  // - submittedMono == 0 (loaded from disk after restart/handoff):
  //   * If submittedUtc is ahead of utcNow beyond tolerance, treat wait as met
  //     so read-only server reconciliation can run immediately once native idle.
  //   * Otherwise clamp prior wall-clock elapsed to >= 0 and add monotonic time
  //     elapsed since the journal was loaded.
  public static long PendingElapsedTicks(
   long submittedUtc,
   long submittedMono,
   long loadedMono,
   long utcNow,
   long monoNow,
   long waitThresholdTicks,
   long futureSkewToleranceTicks = DefaultFutureSkewToleranceTicks)
  {
   if (submittedMono > 0)
   {
    long elapsed = monoNow - submittedMono;
    return elapsed > 0 ? elapsed : 0;
   }
   long monoSinceLoad = loadedMono > 0 && monoNow > loadedMono ? monoNow - loadedMono : 0;
   if (submittedUtc <= 0) return monoSinceLoad;
   if (submittedUtc - utcNow > futureSkewToleranceTicks)
    return Math.Max(waitThresholdTicks, monoSinceLoad);
   long priorWall = utcNow > submittedUtc ? utcNow - submittedUtc : 0;
   if (priorWall >= waitThresholdTicks) return priorWall;
   long total = priorWall + monoSinceLoad;
   return total < 0 ? waitThresholdTicks : total;
  }
 }
}
