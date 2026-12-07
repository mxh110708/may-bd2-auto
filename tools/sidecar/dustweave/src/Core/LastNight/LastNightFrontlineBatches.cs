using System.Diagnostics;
using System.Runtime.ExceptionServices;

namespace Dustweave.LastNight;

public sealed partial class LastNightFrontlineSearch
{
    LastNightSearchRecord ContinueBatches(LastNightInputs inputs,ILastNightBatchEvaluator evaluator,
        int? budget,TimeSpan duration,CancellationToken userToken,IProgress<LastNightSearchProgress>? progress)
    {
        var record=Read();var validator=ValidateRecord(inputs,evaluator,record);
        using var keyWriter=new LastNightCombatKeyWriter(inputs);
        var options=evaluator.Execution;
        if(!options.IsValid)throw new ArgumentException("lastnight.execution_invalid");
        var remembered=new Queue<string>(record.Visited.Distinct(StringComparer.Ordinal).TakeLast(record.RememberedCandidates));
        var seen=remembered.ToHashSet(StringComparer.Ordinal);var next=record.Next.ToList();
        var owners=inputs.Costumes.ToDictionary(c=>c.Id,c=>c.Character);
        long initial=record.Evaluations,persisted=initial;
        var clock=Stopwatch.StartNew();var reporting=Stopwatch.StartNew();
        using var deadline=CancellationTokenSource.CreateLinkedTokenSource(userToken);deadline.CancelAfter(duration);
        var token=deadline.Token;
        record=record with{Schema=2,StopReason=LastNightSearchStopReason.None};
        void Store(){DailyJson.Write(path,record with{Next=next.ToArray(),Visited=remembered.ToArray()});persisted=record.Evaluations;clock.Restart();}
        void Report(){progress?.Report(new(record.Evaluations,record.Best));reporting.Restart();}
        void Remember(string key)
        {
            if(remembered.Count==record.RememberedCandidates)
            {seen.Remove(remembered.Dequeue());record=record with{CacheEvictions=record.CacheEvictions+1};}
            remembered.Enqueue(key);seen.Add(key);
        }
        var pending=new List<(int Cursor,LastNightPlan Plan,string Key)>();
        var pendingKeys=new HashSet<string>(StringComparer.Ordinal);
        // A few candidates may genuinely need all samples. Tiny batches leave
        // every other core idle behind one such candidate. A bounded larger
        // queue lets workers finish independent deterministic candidates first.
        int batchSize=Math.Min(record.RememberedCandidates/2,Math.Clamp(options.EffectiveThreads*64,64,2048));
        void Flush(int scanned)
        {
            if(pending.Count==0){record=record with{Neighbor=scanned};return;}
            var work=Stopwatch.StartNew();
            var plans=pending.Select(p=>p.Plan).ToArray();
            var result=evaluator is LastNightSettlementEvaluator compiled?compiled.EvaluatePreparedBatch(inputs,plans,token)
                :evaluator.EvaluateBatch(inputs,plans,token);
            if(result.Scores.Length!=pending.Count||result.Errors.Length!=pending.Count)throw new InvalidDataException("lastnight.batch_incomplete");
            for(int i=0;i<pending.Count;i++)
            {
                // Commit in generation order, independent of worker scheduling.
                // A failed/incomplete slot is the resume cursor, never skipped.
                if(result.Errors[i] is Exception failure)ExceptionDispatchInfo.Capture(failure).Throw();
                if(result.Scores[i] is not decimal score)
                {token.ThrowIfCancellationRequested();throw new InvalidDataException("lastnight.batch_incomplete");}
                if(score<0)throw new InvalidDataException("lastnight.evaluation_invalid");
                var item=pending[i];var front=item.Plan.Fighters.Select(id=>owners[id]).ToHashSet();
                var candidate=new LastNightFrontlineCandidate(item.Plan,score,item.Key,
                    item.Plan.Loadouts.Where(l=>front.Contains(l.Character)).Sum(l=>l.Equipment.Count(id=>id!=0)));
                Remember(item.Key);next.Add(candidate);next.Sort(Compare);
                if(next.Count>record.BeamWidth)next.RemoveRange(record.BeamWidth,next.Count-record.BeamWidth);
                record=record with{Evaluations=record.Evaluations+1,Neighbor=item.Cursor,
                    Best=Compare(candidate,record.Best)<0?candidate:record.Best,Status=LastNightSearchStatus.Searching};
            }
            record=record with{Neighbor=scanned};pending.Clear();pendingKeys.Clear();
            if(reporting.Elapsed>=TimeSpan.FromSeconds(1))Report();
            if(record.Evaluations-persisted>=2048||clock.Elapsed>=TimeSpan.FromSeconds(5))Store();
            // Intensity is CPU duty, not fewer samples or weakened scoring.
            int pause=(int)Math.Min(250,work.Elapsed.TotalMilliseconds*(100-options.DutyPercent)/options.DutyPercent);
            if(pause>0)token.WaitHandle.WaitOne(pause);
            token.ThrowIfCancellationRequested();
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
                    record=record with{Round=record.Round+1,Parent=0,Neighbor=0,Beam=next.ToArray(),Status=LastNightSearchStatus.Searching};next.Clear();
                }
                int index=record.Neighbor;bool limited=false;
                var neighbors=record.NeighborSchedule==0?Neighbors(inputs,record.Beam[record.Parent].Plan,index,token)
                    :BalancedNeighbors(inputs,record.Beam[record.Parent].Plan,index,token);
                foreach(var plan in neighbors)
                {
                    token.ThrowIfCancellationRequested();
                    if(budget.HasValue&&record.Evaluations-initial>=budget.Value){limited=true;break;}
                    index++;string key=keyWriter.Key(plan);
                    if(!seen.Contains(key)&&key!=record.Best.Key&&!record.Beam.Any(c=>c.Key==key)&&!next.Any(c=>c.Key==key)&&pendingKeys.Add(key))
                    {
                        validator.Validate(plan);pending.Add((index,plan,key));
                    }
                    else if(pending.Count==0)record=record with{Neighbor=index};
                    if(pending.Count>=batchSize||budget.HasValue&&record.Evaluations-initial+pending.Count>=budget.Value)Flush(index);
                    if(reporting.Elapsed>=TimeSpan.FromSeconds(1))Report();
                    if(pending.Count==0&&clock.Elapsed>=TimeSpan.FromSeconds(5))Store();
                }
                Flush(index);
                if(limited){record=record with{StopReason=LastNightSearchStopReason.EvaluationBudget};break;}
                record=record with{Parent=record.Parent+1,Neighbor=0};
            }
        }
        catch(OperationCanceledException) when(token.IsCancellationRequested)
        {record=record with{StopReason=userToken.IsCancellationRequested?LastNightSearchStopReason.Cancelled:LastNightSearchStopReason.TimeBudget};if(userToken.IsCancellationRequested)throw;}
        catch {record=record with{StopReason=LastNightSearchStopReason.EvaluationFailed};throw;}
        finally {if(record.Status!=LastNightSearchStatus.NeighborhoodExhausted)record=record with{Status=LastNightSearchStatus.Paused};Store();Report();}
        return Read();
    }
}
