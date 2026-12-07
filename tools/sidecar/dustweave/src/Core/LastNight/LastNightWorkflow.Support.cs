namespace Dustweave.LastNight;

public sealed partial class LastNightWorkflow
{
    // No frontline search, no game session and no checkpoint reset. Each pass
    // starts from the displayed complete result and commits only a complete
    // settlement of the same ordered team with unchanged unboosted damage.
    public async Task<LastNightWorkflowView> OptimizeSupportAsync(LastNightGameState fresh, TimeSpan duration,
        IProgress<LastNightOptimizationProgress>? progress = null,
        CancellationToken stopSearch = default, CancellationToken token = default)
    {
        if (duration < TimeSpan.FromMilliseconds(20) || duration > TimeSpan.FromMinutes(LastNightSearchSettings.MaximumMinutes))
            throw new ArgumentOutOfRangeException(nameof(duration));
        var clock = System.Diagnostics.Stopwatch.StartNew();
        using var linked = CancellationTokenSource.CreateLinkedTokenSource(stopSearch,token);
        int passes = 0;
        try
        {
            var view = await ReadSupportViewAsync(fresh,token).ConfigureAwait(false);
            progress?.Report(new(view,clock.Elapsed,true));
            while (!stopSearch.IsCancellationRequested && clock.Elapsed < duration)
            {
                token.ThrowIfCancellationRequested();
                if (view.Result is {SupportProvenOptimal:true,SupportNeutralSlotsReviewed:true}) break;
                double seconds = Math.Min((duration-clock.Elapsed).TotalSeconds,Math.Min(300,5*Math.Pow(2,Math.Min(passes,6))));
                if (seconds < .02) break;
                var passClock = System.Diagnostics.Stopwatch.StartNew();
                try { view = await RefineCurrentSupportAsync(fresh,seconds,linked.Token).ConfigureAwait(false); }
                catch (OperationCanceledException) when (stopSearch.IsCancellationRequested && !token.IsCancellationRequested)
                { view = await ReadSupportViewAsync(fresh,token).ConfigureAwait(false); break; }
                progress?.Report(new(view,clock.Elapsed,true)); passes++;
                int pause = (int)Math.Min(250,passClock.Elapsed.TotalMilliseconds*(100-Execution.DutyPercent)/Execution.DutyPercent);
                if (pause > 0)
                    try { await Task.Delay(pause,linked.Token).ConfigureAwait(false); }
                    catch (OperationCanceledException) when (stopSearch.IsCancellationRequested && !token.IsCancellationRequested) { break; }
            }
            token.ThrowIfCancellationRequested();
            progress?.Report(new(view,clock.Elapsed,true));
            return view;
        }
        finally { await ClearEvaluationCachesAsync().ConfigureAwait(false); }
    }

    async Task<LastNightWorkflowView> ReadSupportViewAsync(LastNightGameState fresh, CancellationToken token)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        try
        {
            var active = RequireRun(); LastNightRunStore.ValidateContinuation(active,fresh);
            var view = View();
            if (view.Result == null) throw new IOException("lastnight.calculate_first");
            return view;
        }
        finally { gate.Release(); }
    }

    async Task<LastNightWorkflowView> RefineCurrentSupportAsync(LastNightGameState fresh, double seconds, CancellationToken token)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        try
        {
            var active = RequireRun(); LastNightRunStore.ValidateContinuation(active,fresh);
            var engine = await EvaluatorAsync(token).ConfigureAwait(false);
            if (engine is ILastNightBatchEvaluator batch) batch.Execution=Execution;
            var current = ReadResult(active) ?? throw new IOException("lastnight.calculate_first");
            if (current.Evaluator != engine.Identity) throw new InvalidDataException("lastnight.search_inputs_changed");
            var search = new LastNightFrontlineSearch(active.SearchPath).Read();
            var result = await LastNightResultBuilder.RefineSupportAsync(active.Capture.State.Inputs,active.Capture.State.Plan,
                search,engine,current.Plan,seconds,token).ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
            if (result.Final.MeanDamage < current.Final.MeanDamage)
                throw new InvalidDataException("lastnight.settlement_model_mismatch");
            return StoreCompletedResult(active,result,current);
        }
        finally { gate.Release(); }
    }
}
