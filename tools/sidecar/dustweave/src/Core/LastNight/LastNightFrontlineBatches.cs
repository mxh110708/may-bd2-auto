using System.Collections.Concurrent;
using System.Diagnostics;
using System.Runtime.ExceptionServices;

namespace Dustweave.LastNight;

public sealed partial class LastNightFrontlineSearch
{
    LastNightSearchRecord ContinueBatches(LastNightInputs inputs,ILastNightBatchEvaluator evaluator,
        int? budget,TimeSpan duration,CancellationToken userToken,IProgress<LastNightSearchProgress>? progress)
    {
        var record=Read();var validator=ValidateRecord(inputs,evaluator,record);
        using var keyWriters=new ThreadLocal<LastNightCombatKeyWriter>(() => new LastNightCombatKeyWriter(inputs, immutablePlans: true), trackAllValues: true);
        var neighborCtx=new NeighborContext(inputs, evaluator as ILastNightExclusiveOptionCatalog);
        var options=evaluator.Execution;
        if(!options.IsValid)throw new ArgumentException("lastnight.execution_invalid");
        var remembered=new Queue<string>(record.Visited.Distinct(StringComparer.Ordinal).TakeLast(record.RememberedCandidates));
        var keyCmp=LastNightCombatKeyWriter.Sha256HexComparer.Instance;
        var seen=new HashSet<string>(remembered,keyCmp);var next=record.Next.ToList();
        var beamKeys=new HashSet<string>(keyCmp);
        foreach(var c in record.Beam)beamKeys.Add(c.Key);
        var nextKeys=new HashSet<string>(keyCmp);
        foreach(var c in next)nextKeys.Add(c.Key);
        var owners=neighborCtx.OwnerByCostume;
        long initial=record.Evaluations;
        var clock=Stopwatch.StartNew();var reporting=Stopwatch.StartNew();
        using var deadline=CancellationTokenSource.CreateLinkedTokenSource(userToken);deadline.CancelAfter(duration);
        var token=deadline.Token;
        record=record with{Schema=2,StopReason=LastNightSearchStopReason.None};
        bool copyOnWrite=evaluator is LastNightSettlementEvaluator;
        void Store(){DailyJson.Write(path,record with{Next=next.ToArray(),Visited=remembered.ToArray()});clock.Restart();}
        void Report(){progress?.Report(new(record.Evaluations,record.Best));reporting.Restart();}
        var pending=new List<(int Cursor,LastNightPlan Plan,string Key)>();
        var pendingKeys=new HashSet<string>(keyCmp);
        // A few candidates may genuinely need all samples. Tiny batches leave
        // every other core idle behind one such candidate. Larger batches amortize
        // coordinator/worker barriers at 100k+ evals/sec while still checking
        // progress and cancellation smoothly.
        int batchSize=Math.Min(record.RememberedCandidates/2,Math.Clamp(options.EffectiveThreads*512,512,4096));
        var rawChunk=new List<(int Cursor,LastNightPlan Plan)>(batchSize);
        var rawKeys=new string[batchSize];
        var keyParallelOptions=new ParallelOptions{MaxDegreeOfParallelism=options.EffectiveThreads,CancellationToken=token};
        int CountEquippedSlots(LastNightPlan plan)
        {
            var front=new HashSet<long>();
            foreach(long id in plan.Fighters)if(owners.TryGetValue(id,out long ch))front.Add(ch);
            int total=0;
            foreach(var l in plan.Loadouts)
            {
                if(!front.Contains(l.Character))continue;
                var eq=l.Equipment;
                for(int s=0;s<eq.Length;s++)if(eq[s]!=0)total++;
            }
            return total;
        }
        void Flush(int scanned)
        {
            if(pending.Count==0){record=record with{Neighbor=scanned};return;}
            var work=Stopwatch.StartNew();
            var plans=new LastNightPlan[pending.Count];
            for(int i=0;i<pending.Count;i++)plans[i]=pending[i].Plan;
            var result=evaluator is LastNightSettlementEvaluator compiled?compiled.EvaluatePreparedBatch(inputs,plans,token)
                :evaluator.EvaluateBatch(inputs,plans,token);
            if(result.Scores.Length!=pending.Count||result.Errors.Length!=pending.Count)throw new InvalidDataException("lastnight.batch_incomplete");
            long evaluations=record.Evaluations;
            long evictions=record.CacheEvictions;
            int lastCursor=record.Neighbor;
            var best=record.Best;
            var status=record.Status;
            int beamWidth=record.BeamWidth;
            int maxRemembered=record.RememberedCandidates;
            try
            {
                for(int i=0;i<pending.Count;i++)
                {
                    // Commit in generation order, independent of worker scheduling.
                    // A failed/incomplete slot is the resume cursor, never skipped.
                    if(result.Errors[i] is Exception failure)ExceptionDispatchInfo.Capture(failure).Throw();
                    if(result.Scores[i] is not decimal score)
                    {token.ThrowIfCancellationRequested();throw new InvalidDataException("lastnight.batch_incomplete");}
                    if(score<0)throw new InvalidDataException("lastnight.evaluation_invalid");
                    var item=pending[i];
                    if(remembered.Count==maxRemembered)
                    {seen.Remove(remembered.Dequeue());evictions++;}
                    remembered.Enqueue(item.Key);seen.Add(item.Key);
                    evaluations++;
                    lastCursor=item.Cursor;
                    status=LastNightSearchStatus.Searching;
                    // Fast reject: cannot enter beam or beat incumbent (strictly less than both).
                    if(next.Count<beamWidth||score>=next[^1].Damage||score>=best.Damage)
                    {
                        var ownedPlan=copyOnWrite?item.Plan.Copy():item.Plan;
                        if(copyOnWrite)validator.Validate(ownedPlan);
                        var candidate=new LastNightFrontlineCandidate(ownedPlan,score,item.Key,CountEquippedSlots(ownedPlan));
                        next.Add(candidate);next.Sort(Compare);
                        if(next.Count>beamWidth)next.RemoveRange(beamWidth,next.Count-beamWidth);
                        nextKeys.Clear();
                        for(int k=0;k<next.Count;k++)nextKeys.Add(next[k].Key);
                        if(Compare(candidate,best)<0)best=candidate;
                    }
                }
                lastCursor=scanned;
            }
            finally
            {
                record=record with{Evaluations=evaluations,CacheEvictions=evictions,Neighbor=lastCursor,Best=best,Status=status};
            }
            pending.Clear();pendingKeys.Clear();
            if(reporting.Elapsed>=TimeSpan.FromSeconds(1))Report();
            if(clock.Elapsed>=TimeSpan.FromSeconds(5))Store();
            // Intensity is CPU duty, not fewer samples or weakened scoring.
            int pause=(int)Math.Min(250,work.Elapsed.TotalMilliseconds*(100-options.DutyPercent)/options.DutyPercent);
            if(pause>0)token.WaitHandle.WaitOne(pause);
            token.ThrowIfCancellationRequested();
        }
        bool ProcessRawChunk(ref int lastProcessedCursor)
        {
            int count=rawChunk.Count;
            if(count==0)return false;
            if(rawKeys.Length<count)rawKeys=new string[count];
            if(count>=64&&options.EffectiveThreads>1)
            {
                Parallel.ForEach(Partitioner.Create(0,count),keyParallelOptions,range=>
                {
                    var kw=keyWriters.Value!;
                    for(int i=range.Item1;i<range.Item2;i++)rawKeys[i]=kw.Key(rawChunk[i].Plan);
                });
            }
            else
            {
                var kw=keyWriters.Value!;
                for(int i=0;i<count;i++)rawKeys[i]=kw.Key(rawChunk[i].Plan);
            }
            bool limited=false;
            for(int i=0;i<count;i++)
            {
                token.ThrowIfCancellationRequested();
                if(budget.HasValue&&record.Evaluations-initial>=budget.Value){limited=true;break;}
                var (cursor,plan)=rawChunk[i];
                string key=rawKeys[i];
                if(!seen.Contains(key)&&key!=record.Best.Key&&!beamKeys.Contains(key)&&!nextKeys.Contains(key)&&pendingKeys.Add(key))
                {
                    if(!copyOnWrite)validator.Validate(plan);
                    pending.Add((cursor,plan,key));
                }
                else if(pending.Count==0)record=record with{Neighbor=cursor};
                lastProcessedCursor=cursor;
                if(pending.Count>=batchSize||budget.HasValue&&record.Evaluations-initial+pending.Count>=budget.Value)
                {
                    Flush(cursor);
                    if(budget.HasValue&&record.Evaluations-initial>=budget.Value){limited=true;break;}
                }
                if(reporting.Elapsed>=TimeSpan.FromSeconds(1))Report();
                if(pending.Count==0&&clock.Elapsed>=TimeSpan.FromSeconds(5))Store();
            }
            rawChunk.Clear();
            return limited;
        }
        try
        {
            Report();
            while(record.Status!=LastNightSearchStatus.NeighborhoodExhausted)
            {
                token.ThrowIfCancellationRequested();
                if(budget.HasValue&&record.Evaluations-initial>=budget.Value)
                {record=record with{StopReason=LastNightSearchStopReason.EvaluationBudget};break;}
                if(record.Parent>=record.Beam.Length)
                {
                    if(next.Count==0){record=record with{Status=LastNightSearchStatus.NeighborhoodExhausted};break;}
                    var newBeam=next.ToArray();
                    record=record with{Round=record.Round+1,Parent=0,Neighbor=0,Beam=newBeam,Status=LastNightSearchStatus.Searching};
                    next.Clear();nextKeys.Clear();
                    beamKeys.Clear();
                    for(int k=0;k<newBeam.Length;k++)beamKeys.Add(newBeam[k].Key);
                }
                int index=record.Neighbor;int processed=index;bool limited=false;
                var neighbors=record.NeighborSchedule==0
                    ?NeighborsFast(inputs,neighborCtx,record.Beam[record.Parent].Plan,index,copyOnWrite,token)
                    :BalancedNeighborsFast(inputs,neighborCtx,record.Beam[record.Parent].Plan,index,copyOnWrite,token);
                int chunkTarget=batchSize;
                if(budget.HasValue)
                {
                    long rem=budget.Value-(record.Evaluations-initial);
                    chunkTarget=(int)Math.Clamp(rem,1,batchSize);
                }
                foreach(var plan in neighbors)
                {
                    token.ThrowIfCancellationRequested();
                    index++;
                    rawChunk.Add((index,plan));
                    if(rawChunk.Count>=chunkTarget)
                    {
                        if(ProcessRawChunk(ref processed)){limited=true;break;}
                        if(budget.HasValue)
                        {
                            long rem=budget.Value-(record.Evaluations-initial);
                            if(rem<=0){limited=true;break;}
                            chunkTarget=(int)Math.Clamp(rem,1,batchSize);
                        }
                    }
                }
                if(!limited&&rawChunk.Count>0)
                {
                    if(ProcessRawChunk(ref processed))limited=true;
                }
                rawChunk.Clear();
                if(pending.Count>0)Flush(processed);
                else if(!limited)record=record with{Neighbor=processed};
                if(limited){record=record with{StopReason=LastNightSearchStopReason.EvaluationBudget};break;}
                record=record with{Parent=record.Parent+1,Neighbor=0};
            }
        }
        catch(OperationCanceledException) when(token.IsCancellationRequested)
        {record=record with{StopReason=userToken.IsCancellationRequested?LastNightSearchStopReason.Cancelled:LastNightSearchStopReason.TimeBudget};if(userToken.IsCancellationRequested)throw;}
        catch {record=record with{StopReason=LastNightSearchStopReason.EvaluationFailed};throw;}
        finally
        {
            foreach(var kw in keyWriters.Values)kw.Dispose();
            if(record.Status!=LastNightSearchStatus.NeighborhoodExhausted)record=record with{Status=LastNightSearchStatus.Paused};
            Store();Report();
        }
        return Read();
    }
}
