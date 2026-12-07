namespace Dustweave.LastNight;

// This is a small continuation record, not a cache of candidate plans. Time
// already spent without a frontline improvement survives stopping/reopening.
public sealed record LastNightAllocationSchedule(string Evaluator, decimal Frontline, double StagnantSeconds = 0,
    int SupportPasses = 0)
{
    public int Depth => StagnantSeconds < 30 ? 0 : StagnantSeconds < 120 ? 1 : StagnantSeconds < 300 ? 2 : 3;
    public double FrontlineSeconds => Depth switch { 0 => 10, 1 => 8, 2 => 5, _ => 3 };
    public double SupportSeconds(bool exhausted) => exhausted
        ? Math.Min(300, 10 * Math.Pow(2, Math.Min(5, SupportPasses)))
        : Depth switch { 0 => 1, 1 => 5, 2 => 20, _ => Math.Min(300, 60 + SupportPasses * 10) };
    public LastNightAllocationSchedule Observe(decimal best, TimeSpan spent)
    {
        if (best > Frontline) return new(Evaluator,best);
        var next = this with { StagnantSeconds = Math.Min(86400, StagnantSeconds + Math.Max(0, spent.TotalSeconds)) };
        return next.Depth == Depth ? next : next with { SupportPasses = 0 };
    }
    public LastNightAllocationSchedule CompletedSupport() => this with { SupportPasses = Math.Min(30, SupportPasses + 1) };
}
