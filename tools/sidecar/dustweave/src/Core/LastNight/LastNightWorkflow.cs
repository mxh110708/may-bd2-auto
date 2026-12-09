namespace Dustweave.LastNight;

public sealed record LastNightPendingSave(string RunId, string ResultId);
public sealed record LastNightWorkflowView(LastNightStoredRun Run, LastNightSearchRecord Search,
    LastNightOptimizationResult? Result, LastNightPendingSave? PendingSave);
public sealed record LastNightOptimizationProgress(LastNightWorkflowView View, TimeSpan FrontlineElapsed, bool Settling);

/// <summary>The tool's account-scoped calculation and save coordinator. Game
/// access is supplied explicitly; opening, calculating and building results
/// never saves. Pending writes live outside replaceable search generations.</summary>
public sealed partial class LastNightWorkflow : IDisposable
{
    readonly string root;
    readonly LastNightRunStore store;
    readonly Func<LastNightCapturedAccount, ILastNightSettlementEvaluator> factory;
    // Force yielding at each public entry: a free gate or cached evaluator
    // must not move validation, snapshot decoding or journal I/O onto WPF.
    readonly SemaphoreSlim gate = new(1,1);
    ILastNightSettlementEvaluator? evaluator;
    LastNightStoredRun? run;
    bool disposed;
    public LastNightExecutionOptions Execution { get; set; } = new();
    string PendingPath => Path.Combine(root,"pending-save.json");

    public LastNightWorkflow(string directory, Func<LastNightCapturedAccount, ILastNightSettlementEvaluator> evaluatorFactory)
    {
        root = Path.GetFullPath(directory); store = new(root); factory = evaluatorFactory;
    }

    public async Task<LastNightWorkflowView?> OpenAsync(CancellationToken token = default)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        try
        {
            ObjectDisposedException.ThrowIf(disposed,this);
            var loaded = await Task.Run(store.ReadActive,token).ConfigureAwait(false);
            ReleaseEvaluator(); run = loaded;
            return loaded == null ? null : View();
        }
        finally { gate.Release(); }
    }

    public async Task<LastNightWorkflowView> BeginAsync(LastNightCapturedAccount capture, CancellationToken token = default)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        ILastNightSettlementEvaluator? next = null;
        try
        {
            ObjectDisposedException.ThrowIf(disposed,this);
            var prepared = await Task.Run(() =>
            {
                next = factory(capture);
                return AdoptCapture(capture,next,token);
            },token).ConfigureAwait(false);
            ReleaseEvaluator(); evaluator = next; next = null; run = prepared;
            TrimDerivedRuns();
            return View();
        }
        finally { (next as IDisposable)?.Dispose(); gate.Release(); }
    }

    public async Task<LastNightWorkflowView> ContinueAsync(LastNightGameState fresh,
        int? evaluations = null, TimeSpan? duration = null, CancellationToken token = default,
        IProgress<LastNightSearchProgress>? progress = null)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        try
        {
            var active = RequireRun(); LastNightRunStore.ValidateContinuation(active,fresh);
            var engine = await EvaluatorAsync(token).ConfigureAwait(false);
            if(engine is ILastNightBatchEvaluator batch)batch.Execution=Execution;
            // A requested duration is time-driven, without the former hidden
            // 10,000-evaluation ceiling. Explicit evaluation budgets still
            // support deterministic tests and maintainer batch jobs.
            int? budget = evaluations ?? (duration.HasValue ? null : 10000);
            await new LastNightFrontlineSearch(active.SearchPath).ContinueAsync(active.Capture.State.Inputs,
                engine,budget,token,duration,progress).ConfigureAwait(false);
            return View();
        }
        finally { gate.Release(); }
    }

    // Bounded search slices keep the complete, saveable incumbent current.
    // Stop ends only search; final settlement has a separate cancellation token
    // so closing the window can still interrupt it without losing a saved best.
    public async Task<LastNightWorkflowView> OptimizeAsync(LastNightGameState fresh, TimeSpan duration,
        IProgress<LastNightOptimizationProgress>? progress = null,
        CancellationToken stopSearch = default, CancellationToken token = default)
    {
        if (duration < TimeSpan.FromMilliseconds(20) || duration > TimeSpan.FromMinutes(LastNightSearchSettings.MaximumMinutes))
            throw new ArgumentOutOfRangeException(nameof(duration));
        var active = RequireRun(); LastNightRunStore.ValidateContinuation(active,fresh);
        var clock = System.Diagnostics.Stopwatch.StartNew();
        LastNightWorkflowView view;
        try { view = await FinishAsync(1,token).ConfigureAwait(false); }
        catch { await ClearEvaluationCachesAsync().ConfigureAwait(false); throw; }
        string schedulePath = Path.Combine(active.Directory, "allocation-progress.json");
        var schedule = DailyJson.TryRead<LastNightAllocationSchedule>(schedulePath);
        if (schedule == null || schedule.Evaluator != view.Search.Evaluator || schedule.Frontline > view.Search.Best.Damage ||
            !double.IsFinite(schedule.StagnantSeconds) || schedule.StagnantSeconds < 0 || schedule.SupportPasses is < 0 or > 30)
            schedule = new(view.Search.Evaluator, view.Search.Best.Damage);
        schedule = schedule.Observe(view.Search.Best.Damage, TimeSpan.Zero);
        progress?.Report(new(view,clock.Elapsed,true));
        using var searchCancellation = CancellationTokenSource.CreateLinkedTokenSource(stopSearch,token);
        try
        {
            while (!stopSearch.IsCancellationRequested && clock.Elapsed < duration)
            {
                token.ThrowIfCancellationRequested();
                bool exhausted = view.Search.Status == LastNightSearchStatus.NeighborhoodExhausted;
                if (exhausted && view.Result is {SupportProvenOptimal:true,SupportNeutralSlotsReviewed:true}) break;
                var remaining = duration - clock.Elapsed;
                if (remaining < TimeSpan.FromMilliseconds(20)) break;
                var watch = System.Diagnostics.Stopwatch.StartNew();
                if (!exhausted)
                {
                    var slice = TimeSpan.FromSeconds(Math.Min(remaining.TotalSeconds, schedule.FrontlineSeconds));
                    var current = view;
                    var observe = new InlineProgress<LastNightSearchProgress>(p => progress?.Report(new(
                        current with { Search = current.Search with { Best = p.Best, Evaluations = p.Evaluations } },clock.Elapsed,false)));
                    try { view = await ContinueAsync(fresh,duration:slice,token:searchCancellation.Token,progress:observe).ConfigureAwait(false); }
                    catch (OperationCanceledException) when (stopSearch.IsCancellationRequested && !token.IsCancellationRequested)
                    { view = View(); schedule = schedule.Observe(view.Search.Best.Damage,watch.Elapsed); break; }
                    schedule = schedule.Observe(view.Search.Best.Damage,watch.Elapsed);
                }
                DailyJson.Write(schedulePath,schedule);
                progress?.Report(new(view,clock.Elapsed,true));
                double seconds = Math.Min((duration-clock.Elapsed).TotalSeconds, schedule.SupportSeconds(exhausted));
                if (seconds < .02 || stopSearch.IsCancellationRequested) break;
                try { view = await FinishAsync(seconds,searchCancellation.Token).ConfigureAwait(false); }
                catch (OperationCanceledException) when (stopSearch.IsCancellationRequested && !token.IsCancellationRequested) { break; }
                schedule = schedule.CompletedSupport(); DailyJson.Write(schedulePath,schedule);
                progress?.Report(new(view,clock.Elapsed,true));
                // The same public intensity setting also applies when nearly
                // all remaining work is support allocation.
                int pause = (int)Math.Min(250,watch.Elapsed.TotalMilliseconds*(100-Execution.DutyPercent)/Execution.DutyPercent);
                if (pause > 0) { await Task.Delay(pause,token).ConfigureAwait(false); }
            }
            token.ThrowIfCancellationRequested();
            progress?.Report(new(view,clock.Elapsed,true));
            // Stop does not launch a new deep MIP solve. Complete a short
            // settlement for the latest search checkpoint and keep the best.
            view = await FinishAsync(1,token).ConfigureAwait(false);
            progress?.Report(new(view,clock.Elapsed,true));
            return view;
        }
        finally
        {
            try { DailyJson.Write(schedulePath,schedule); }
            finally { await ClearEvaluationCachesAsync().ConfigureAwait(false); }
        }
    }

    async Task ClearEvaluationCachesAsync()
    {
        await gate.WaitAsync().ConfigureAwait(false);
        try { if(evaluator is LastNightSettlementEvaluator production)production.ClearTransientCaches(); }
        finally { gate.Release(); }
    }

    sealed class InlineProgress<T>(Action<T> action) : IProgress<T>
    { public void Report(T value) => action(value); }

    public async Task<LastNightWorkflowView> FinishAsync(double supportSeconds = 10, CancellationToken token = default)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        try
        {
            var active = RequireRun(); var engine = await EvaluatorAsync(token).ConfigureAwait(false);
            var incumbent=ReadBestResult(active,engine.Identity);
            var result = await LastNightResultBuilder.BuildAsync(active.Capture.State.Inputs,active.Capture.State.Plan,
                new LastNightFrontlineSearch(active.SearchPath).Read(),engine,supportSeconds,token,
                incumbent?.Evaluator==engine.Identity?incumbent.Plan:null).ConfigureAwait(false);
            token.ThrowIfCancellationRequested();
            return StoreCompletedResult(active,result,incumbent);
        }
        finally { gate.Release(); }
    }

    LastNightWorkflowView StoreCompletedResult(LastNightStoredRun active, LastNightOptimizationResult result,
        LastNightOptimizationResult? incumbent)
    {
            if (incumbent is {SupportNeutralSlotsReviewed:true} && !result.SupportNeutralSlotsReviewed &&
                result.Plan.Fingerprint==incumbent.Plan.Fingerprint && result.Final.Samples==incumbent.Final.Samples &&
                result.Final.TotalDamage==incumbent.Final.TotalDamage)
                result=incumbent;
            // Periodic completion must not create thousands of identical files
            // or cause unnecessary full UI redraws during a long search.
            if (incumbent != null && result.Plan.Fingerprint == incumbent.Plan.Fingerprint &&
                result.Final.Samples == incumbent.Final.Samples && result.Final.TotalDamage == incumbent.Final.TotalDamage &&
                result.SupportProvenOptimal == incumbent.SupportProvenOptimal && result.SupportUpperBoundHundredths == incumbent.SupportUpperBoundHundredths &&
                result.SupportNeutralSlotsReviewed == incumbent.SupportNeutralSlotsReviewed)
                result = incumbent;
            // Immutable result copies preserve a pending save even when a newer
            // finished result replaces the one currently shown in the window.
            if (!File.Exists(ResultPath(active,result.Id))) LastNightResultBuilder.Store(ResultPath(active,result.Id),result);
            if (ReadResult(active)?.Id != result.Id) LastNightResultBuilder.Store(active.ResultPath,result);
            return View();
    }

    public async Task<LastNightSaveRecord?> CheckPendingAsync(ILastNightSaveSession session, CancellationToken token = default)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        try { ObjectDisposedException.ThrowIf(disposed,this); return await CheckPendingCore(session,token).ConfigureAwait(false); }
        finally { gate.Release(); }
    }

    public Task<LastNightSaveRecord> SaveAsync(ILastNightSaveSession session, CancellationToken token = default) =>
        SaveAsync(session, applyMainOptions: false, token);

    public async Task<LastNightSaveRecord> SaveAsync(ILastNightSaveSession session, bool applyMainOptions, CancellationToken token = default)
    {
        await gate.WaitAsync(token).ConfigureAwait(ConfigureAwaitOptions.ForceYielding);
        try
        {
            var active = RequireRun();
            var result = ReadResult(active) ?? throw new IOException("lastnight.calculate_first");
            var pending = await CheckPendingCore(session,token).ConfigureAwait(false);
            if (pending?.Status == LastNightSaveStatus.Waiting ||
                pending?.Detail == "lastnight.account_changed") return pending;
            token.ThrowIfCancellationRequested();
            // Write the full result and journal before publishing a pointer;
            // no request can be sent without a restart-visible recovery target.
            LastNightResultBuilder.Store(ResultPath(active,result.Id),result);
            bool wantMainOptions = applyMainOptions && result.Plan.MainOptions is { Length: > 0 };
            string savePath = active.SavePath(result.Id);
            var journal = new LastNightSave(savePath);
            if (File.Exists(savePath))
            {
                var existing = journal.Read();
                if ((existing.Status == LastNightSaveStatus.Saved || (existing.Status == LastNightSaveStatus.Prepared && existing.Attempts == 0)) &&
                    existing.ApplyMainOptions != wantMainOptions)
                    File.Delete(savePath);
            }
            if (!File.Exists(savePath)) journal.Prepare(active.Capture.State.Inputs,result.Before,result.Plan,wantMainOptions);
            DailyJson.Write(PendingPath,new LastNightPendingSave(active.Header.Id,result.Id));
            var check = ReadPending();
            if (check?.RunId != active.Header.Id || check.ResultId != result.Id) throw new IOException("lastnight.save_record_unreadable");
            LastNightSaveRecord saved;
            try
            {
                saved = await LastNightResultBuilder.SaveAsync(savePath,active.Capture.State.Inputs,
                    result,session,wantMainOptions,token).ConfigureAwait(false);
            }
            catch
            {
                // A pre-dispatch failure (0 writes sent, still Prepared) must not trap
                // the user in a phantom pending-save reconciliation state.
                try
                {
                    if (File.Exists(savePath))
                    {
                        var afterError = journal.Read();
                        if (afterError.Status == LastNightSaveStatus.Prepared && afterError.Attempts == 0)
                            ClearPending();
                    }
                }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
                throw;
            }
            if (saved.Status is LastNightSaveStatus.Saved or LastNightSaveStatus.Conflict or LastNightSaveStatus.ResourcesChanged)
                ClearPending();
            return saved;
        }
        finally { gate.Release(); }
    }

    async Task<LastNightSaveRecord?> CheckPendingCore(ILastNightSaveSession session,CancellationToken token)
    {
        var pending = ReadPending(); if (pending == null) return null;
        var owner = await Task.Run(() => store.Read(pending.RunId),token).ConfigureAwait(false);
        // The old search need not compile with the new kernel to resolve a
        // dispatched save. Its persisted exact target and fresh read suffice.
        var state = await new LastNightSave(owner.SavePath(pending.ResultId)).ReconcileAsync(session,token).ConfigureAwait(false);
        if (state.Status != LastNightSaveStatus.Waiting && state.Detail != "lastnight.account_changed") ClearPending();
        return state;
    }

    void ClearPending() => DailyJson.Write<LastNightPendingSave?>(PendingPath,null);
    void TrimDerivedRuns()
    {
        try { store.Trim(ReadPending()); }
        // Disk cleanup is independent of the new complete calculation. Keep a
        // bounded record for diagnostics, never fail an otherwise valid run.
        catch(Exception error) when(error is IOException or UnauthorizedAccessException or InvalidDataException)
        { try { DailyJson.Write(Path.Combine(root,"retention-error.json"),new{atUtc=DateTimeOffset.UtcNow,error=error.Message}); } catch(IOException){} catch(UnauthorizedAccessException){} }
    }
    LastNightPendingSave? ReadPending()
    {
        if (!File.Exists(PendingPath)) return null;
        // Distinguish an explicitly cleared pointer from corrupt evidence.
        if (File.ReadAllText(PendingPath).Trim() == "null") return null;
        var value = DailyJson.TryRead<LastNightPendingSave>(PendingPath) ?? throw new IOException("lastnight.save_record_unreadable");
        LastNightRunStore.ValidId(value.RunId); LastNightRunStore.ValidId(value.ResultId); return value;
    }
    LastNightWorkflowView View()
    {
        var active = RequireRun();
        return new(active,new LastNightFrontlineSearch(active.SearchPath).Read(),ReadResult(active),ReadPending());
    }
    LastNightStoredRun RequireRun()
    { ObjectDisposedException.ThrowIf(disposed,this); return run ?? throw new IOException("lastnight.read_again"); }
    static string ResultPath(LastNightStoredRun active,string id) => Path.Combine(active.Directory,"result-"+LastNightRunStore.ValidId(id)+".json");
    static LastNightOptimizationResult? ReadResult(LastNightStoredRun active)
    {
        if (!File.Exists(active.ResultPath)) return null;
        var result = DailyJson.TryRead<LastNightOptimizationResult>(active.ResultPath) ?? throw new IOException("lastnight.result_unreadable");
        var input = active.Capture.State.Inputs;
        if (result.Account != input.Account || result.Player != input.Player || result.Server != input.Server ||
            result.Inventory != input.InventoryFingerprint || result.Rules != input.RulesFingerprint ||
            result.Before.Fingerprint != active.Capture.State.Plan.Fingerprint) throw new InvalidDataException("lastnight.result_inputs_changed");
        input.Validate(result.Plan); result.Final.Validate(result.Plan); return result;
    }
    static LastNightOptimizationResult? ReadBestResult(LastNightStoredRun active,string evaluator)
    {
        var latest=ReadResult(active);
        var best=latest?.Evaluator==evaluator?latest:null;
        var input=active.Capture.State.Inputs;
        // Older builds could replace result.json with a weaker settlement.
        // Recover their still-immutable completed results, without editing old
        // records or the search checkpoint. The builder re-settles the winner.
        foreach(string path in Directory.EnumerateFiles(active.Directory,"result-*.json"))
        {
            try
            {
                var candidate=DailyJson.TryRead<LastNightOptimizationResult>(path);
                if(candidate?.Plan?.Fighters==null||candidate.Plan.Loadouts==null||candidate.Before?.Loadouts==null||candidate.Final?.Actors==null||
                    candidate.Account!=input.Account||candidate.Player!=input.Player||candidate.Server!=input.Server||
                    candidate.Inventory!=input.InventoryFingerprint||candidate.Rules!=input.RulesFingerprint||candidate.Evaluator!=evaluator||
                    candidate.Before.Fingerprint!=active.Capture.State.Plan.Fingerprint)continue;
                input.Validate(candidate.Plan);candidate.Final.Validate(candidate.Plan);
                if(best==null||candidate.Final.MeanDamage>best.Final.MeanDamage)best=candidate;
            }
            // Optional old history must not make a valid current run unusable.
            catch(Exception e) when(e is IOException or UnauthorizedAccessException or InvalidDataException) { }
        }
        return best;
    }
    async Task<ILastNightSettlementEvaluator> EvaluatorAsync(CancellationToken token)
    {
        var active = RequireRun();
        if (evaluator != null) return evaluator;
        var engine = await Task.Run(() => factory(active.Capture),token).ConfigureAwait(false);
        if (engine.Identity != new LastNightFrontlineSearch(active.SearchPath).Read().Evaluator)
        { (engine as IDisposable)?.Dispose(); throw new IOException("lastnight.search_inputs_changed"); }
        evaluator = engine; return engine;
    }

    LastNightStoredRun AdoptCapture(LastNightCapturedAccount capture,ILastNightSettlementEvaluator engine,CancellationToken token)
    {
        if(!capture.State.Authoritative||capture.State.SaveInFlight)throw new IOException("lastnight.read_again");
        var input=capture.State.Inputs;input.Validate(capture.State.Plan,allowEmptyFrontline:true);
        token.ThrowIfCancellationRequested();
        LastNightStoredRun? previous=run;
        LastNightSearchRecord? search=null;LastNightOptimizationResult? result=null;
        bool resultReadable=true;
        try { previous??=store.ReadActive(); }
        catch(Exception e) when(e is IOException or InvalidDataException) { RecordReadRecovery(e); }
        if(previous!=null&&previous.Capture.State.Inputs.SameActor(input))
        {
            try
            {
                search=new LastNightFrontlineSearch(previous.SearchPath).Read();
                var old=previous.Capture.State.Inputs;
                if(search.Account!=old.Account||search.Player!=old.Player||search.Server!=old.Server||
                    search.Inventory!=old.InventoryFingerprint||search.Rules!=old.RulesFingerprint)
                    throw new InvalidDataException("lastnight.search_inputs_changed");
                old.Validate(search.Best.Plan);
            }
            catch(Exception e) when(e is IOException or InvalidDataException) { search=null;RecordReadRecovery(e); }
            try { result=search==null?ReadResult(previous):ReadBestResult(previous,search.Evaluator)??ReadResult(previous); }
            catch(Exception e) when(e is IOException or InvalidDataException) { resultReadable=false;RecordReadRecovery(e); }
            bool resumable=false;
            if(search!=null&&previous.Capture.State.Inputs.SameResources(input)&&search.Evaluator==engine.Identity)
                try { LastNightFrontlineSearch.ValidateRecord(input,engine,search);resumable=true; }
                catch(Exception e) when(e is IOException or InvalidDataException) { RecordReadRecovery(e); }
            if(resumable)
            {
                bool baselineChanged=previous.Capture.State.Plan.Fingerprint!=capture.State.Plan.Fingerprint;
                if(resultReadable&&(result==null||result.Evaluator==engine.Identity)&&
                    !baselineChanged)return previous;
                // Only the authoritative save baseline changed (for example,
                // the user just applied our result). Keep every search cursor,
                // evaluated candidate and completed result in the new capture.
                LastNightOptimizationResult? rebased=null;
                if(result!=null&&result.Evaluator==engine.Identity)
                {
                    LastNightBattleEvaluation? baseline=null;
                    if(capture.State.Plan.Fighters.Length>0)
                    {
                        var support=LastNightSupportScoring.Evaluate(input,capture.State.Plan);
                        baseline=engine.Settle(input,capture.State.Plan.Copy(),(double)(support.BonusHundredths/10000m),token);
                        baseline.Validate(capture.State.Plan);
                    }
                    rebased=result with{Id=Guid.NewGuid().ToString("N"),Before=capture.State.Plan.Copy(),Baseline=baseline};
                }
                // Applying our already-settled result can fill neutral slots
                // without changing frontline damage. It is not a new search
                // seed and must not disturb the cursor or evaluation count.
                bool alreadySettled = result?.Evaluator == engine.Identity &&
                    result.Plan.WithoutMainOptions().Fingerprint == capture.State.Plan.WithoutMainOptions().Fingerprint &&
                    result.Frontline.MeanDamage <= search!.Best.Damage;
                if(baselineChanged&&!alreadySettled)search=LastNightFrontlineSearch.IncludeSeed(input,engine,search!,capture.State.Plan,token);
                return store.Begin(capture,engine,search!.Best.Plan,token,search,rebased);
            }
        }
        // If rules, growth or inventory changed, old scores and visited keys
        // cannot be reused. Re-evaluate the previous solutions as starting
        // candidates under the fresh model; retain all still-owned resources.
        var seed=Seed(input,capture.State.Plan,engine,token);
        if(previous!=null&&previous.Capture.State.Inputs.SameActor(input))
        {
            decimal score=engine.Evaluate(input,seed.Copy(),token);
            if(score<0)throw new InvalidDataException("lastnight.evaluation_invalid");
            foreach(var old in new[]{search?.Best.Plan,result?.Plan}.OfType<LastNightPlan>())
            {
                var candidate=AdaptSeed(input,capture.State.Plan,old,engine as ILastNightExclusiveOptionCatalog);
                if(candidate.Fighters.Length==0)continue;
                input.Validate(candidate);token.ThrowIfCancellationRequested();
                decimal value=engine.Evaluate(input,candidate.Copy(),token);
                if(value<0)throw new InvalidDataException("lastnight.evaluation_invalid");
                if(value>=score){seed=candidate;score=value;}
            }
        }
        // A kernel upgrade invalidates old scores, not owned physical plans.
        // Re-score the old complete winner separately from the raw-frontline
        // search seed, so an unsaved high total cannot disappear on upgrade.
        LastNightOptimizationResult? refreshed=null;
        if(result!=null&&previous!=null&&previous.Capture.State.Inputs.SameActor(input))
        {
            LastNightBattleEvaluation Score(LastNightPlan plan)
            {
                var support=LastNightSupportScoring.Evaluate(input,plan);
                var value=engine.Settle(input,plan.Copy(),(double)(support.BonusHundredths/10000m),token);
                value.Validate(plan);return value;
            }
            var baselineScore=capture.State.Plan.Fighters.Length==0?null:Score(capture.State.Plan);
            var complete=seed.Copy();var best=Score(complete);
            foreach(var plan in new[]{capture.State.Plan,AdaptSeed(input,capture.State.Plan,result.Plan,engine as ILastNightExclusiveOptionCatalog)})
            {
                if(plan.Fighters.Length==0)continue;
                input.Validate(plan);var value=Score(plan);
                if(value.MeanDamage>best.MeanDamage){complete=plan.Copy();best=value;}
            }
            var front=engine.Settle(input,complete.Copy(),0,token);front.Validate(complete);
            var cheering=LastNightSupportScoring.Evaluate(input,complete);
            refreshed=new(Guid.NewGuid().ToString("N"),input.Account,input.Player,input.Server,input.RulesFingerprint,
                input.InventoryFingerprint,engine.Identity,capture.State.Plan.Copy(),complete,baselineScore,front,best,best,
                cheering,cheering,false,null);
        }
        return store.Begin(capture,engine,seed,token,result:refreshed);
    }

    static LastNightPlan AdaptSeed(LastNightInputs input,LastNightPlan actual,LastNightPlan old,ILastNightExclusiveOptionCatalog? exclusiveCatalog=null)
    {
        var costumes=input.Costumes.Select(c=>c.Id).ToHashSet();
        var equipment=input.Equipment.ToDictionary(e=>e.Id);
        var prior=old.Loadouts.ToDictionary(l=>l.Character);
        var current=actual.Loadouts.ToDictionary(l=>l.Character);
        var used=new HashSet<long>();
        // Existing allocations take priority over newly acquired characters'
        // current loadouts, so a new owner cannot steal the incumbent's weapon.
        var loads=input.Characters.OrderBy(c=>prior.ContainsKey(c.Id)?0:1).Select(c=>
        {
            var source=prior.GetValueOrDefault(c.Id)??current[c.Id];var slots=new long[5];
            for(int slot=0;slot<5;slot++)
                if(equipment.TryGetValue(source.Equipment[slot],out var item)&&item.Slot==slot&&item.Allows(c.Id)&&used.Add(item.Id))slots[slot]=item.Id;
            return new LastNightLoadout(c.Id,c.ConnectPotentialCostume,slots);
        }).ToArray();
        var fighters=old.Fighters.Where(costumes.Contains).Distinct().Take(input.MaxFighters).ToArray();
        LastNightMainOptionOverride[]? adaptedOptions=null;
        if(old.MainOptions is {Length:>0} oldOpts&&fighters.Length>0)
        {
            var ownerByCostume=input.Costumes.ToDictionary(c=>c.Id,c=>c.Character);
            var costumeById=input.Costumes.ToDictionary(c=>c.Id);
            bool hasRoles=exclusiveCatalog!=null||input.Costumes.Any(c=>c.IsDamageDealer);
            var frontChars=fighters.Select(cid=>ownerByCostume[cid]).ToHashSet();
            var loadsByChar=loads.ToDictionary(l=>l.Character);
            var kept=new List<LastNightMainOptionOverride>();
            foreach(var opt in oldOpts.OrderBy(o=>o.Equipment))
            {
                if(!equipment.TryGetValue(opt.Equipment,out var item)||item.AllowedCharacters.Length!=1)continue;
                long owner=item.AllowedCharacters[0];
                if(!frontChars.Contains(owner)||loadsByChar[owner].Equipment[item.Slot]!=item.Id)continue;
                LastNightSwitchableMainOption? sw=null;
                if(exclusiveCatalog!=null&&exclusiveCatalog.SwitchableMainOptions.TryGetValue(item.Id,out var catSw))sw=catSw;
                else sw=item.SwitchableMainOption;
                if(sw==null||sw.GroupId!=opt.GroupId||sw.AlternateOptionId!=opt.OptionId)continue;
                if(hasRoles&&!LastNightExclusiveOptions.MatchesAnyFrontlineRole(opt.OptionId,owner,fighters,ownerByCostume,
                    cid=>exclusiveCatalog!=null&&exclusiveCatalog.TryGetCostumeRole(cid,out var catRole)?catRole:LastNightExclusiveOptions.RoleFromCostume(costumeById[cid])))continue;
                kept.Add(opt);
            }
            if(kept.Count>0)adaptedOptions=kept.ToArray();
        }
        return new(fighters,loads){MainOptions=adaptedOptions};
    }

    void RecordReadRecovery(Exception error)
    {
        // A fresh capture may recover a broken derived file; preserve the old
        // generation and pending-save pointer, and keep diagnostic evidence.
        try { DailyJson.Write(Path.Combine(root,"read-recovery.json"),new{atUtc=DateTimeOffset.UtcNow,error=error.Message}); }
        catch(IOException){}catch(UnauthorizedAccessException){}
    }
    static LastNightPlan Seed(LastNightInputs input,LastNightPlan before,ILastNightFrontlineEvaluator engine,CancellationToken token)
    {
        input.Validate(before,allowEmptyFrontline:true);
        if (before.Fighters.Length > 0) return before.Copy();
        // First use: choose a real individually evaluated actor as the seed.
        // Subsequent search considers insertion of buffers and other costumes;
        // individual rankings are never presented as an optimized full team.
        LastNightPlan? best = null; decimal score = -1;
        foreach (var costume in input.Costumes.OrderBy(c => c.Id))
        {
            token.ThrowIfCancellationRequested();
            var plan = before.Copy() with { Fighters = [costume.Id] };
            decimal value = engine.Evaluate(input,plan,token);
            if (value < 0) throw new InvalidDataException("lastnight.evaluation_invalid");
            if (value > score) { score = value; best = plan; }
        }
        return best ?? throw new InvalidDataException("lastnight.inputs_incomplete");
    }
    void ReleaseEvaluator() { (evaluator as IDisposable)?.Dispose(); evaluator = null; }
    public void Dispose()
    {
        gate.Wait();
        try { if (disposed) return; disposed = true; ReleaseEvaluator(); }
        finally { gate.Release(); }
    }
}
