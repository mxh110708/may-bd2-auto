using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Security.Cryptography;

namespace Dustweave.LastNight;

/// <summary>One immutable account snapshot, shared numerical kernel and fixed
/// random sample set for all candidates and final settlements. Sampling is an
/// estimate, never an assertion of the globally optimal team or a guaranteed
/// in-game score. No game access occurs during evaluation.</summary>
public sealed class LastNightSettlementEvaluator : ILastNightSettlementEvaluator, ILastNightBatchEvaluator, IDisposable
{
    readonly ReaderWriterLockSlim lifetime = new();
    readonly LastNightInputs inputs;
    readonly LastNightPlanValidator validator;
    readonly LastNightPanels panels;
    readonly LastNightScenario compiler;
    readonly LastNightCombatEnemy enemy;
    readonly ThreadLocal<LastNightNativeKernel> kernels;
    readonly LastNightMemo<PanelKey,LastNightPanel> panelCache = new(16384);
    readonly LastNightScenarioCache scenarios = new(256);
    readonly LastNightMemo<StateKey,LastNightBattleEvaluation> scores = new(8192);
    readonly Dictionary<long, (long Owner, int Character, int Unique, int Type, int Element, int Immune, LastNightCompiledSkill Skill)> actors;
    readonly string libraryPath;
    readonly double minimumDamage;
    readonly ulong[] seeds;
    bool disposed;
    public string Identity { get; }
    public int Samples => seeds.Length;
    public LastNightExecutionOptions Execution { get; set; } = new();
    long panelHits, scoreHits, scenarioBuilds, kernelRunsTotal;
    long panelTicks,sceneTicks,runTicks,batchTicks;
    public object Diagnostics => new { PanelHits=Interlocked.Read(ref panelHits), ScoreHits=Interlocked.Read(ref scoreHits),
        ScenarioBuilds=Interlocked.Read(ref scenarioBuilds), KernelRuns=Interlocked.Read(ref kernelRunsTotal),
        PanelSeconds=Interlocked.Read(ref panelTicks)/(double)System.Diagnostics.Stopwatch.Frequency,
        SceneSeconds=Interlocked.Read(ref sceneTicks)/(double)System.Diagnostics.Stopwatch.Frequency,
        RunSeconds=Interlocked.Read(ref runTicks)/(double)System.Diagnostics.Stopwatch.Frequency,
        CallbackSeconds=kernels.Values.Sum(k=>k.CallbackSeconds),
        PrefixActionsSkipped=kernels.Values.Aggregate(0UL,(n,k)=>n+k.SkippedActions),
        BatchSeconds=Interlocked.Read(ref batchTicks)/(double)System.Diagnostics.Stopwatch.Frequency };
    readonly record struct PanelKey(long Character,int Potential,long A,long B,long C,long D,long E);
    sealed class StateKey(long[] values) : IEquatable<StateKey>
    {
        readonly int hash = Hash(values);
        static int Hash(long[] items) { var h=new HashCode();foreach(long x in items)h.Add(x);return h.ToHashCode(); }
        public bool Equals(StateKey? other)=>other!=null&&values.AsSpan().SequenceEqual(other.values);
        public override bool Equals(object? other)=>other is StateKey key&&Equals(key);
        public override int GetHashCode()=>hash;
        readonly long[] values=values;
    }

    public LastNightSettlementEvaluator(LastNightCapturedAccount capture, string libraryPath, int samples = 128)
    {
        if (samples is < 1 or > 65536) throw new ArgumentOutOfRangeException(nameof(samples));
        this.libraryPath = Path.GetFullPath(libraryPath);
        // Inputs are publicly serializable records containing arrays. Own a
        // copy so edits to the caller's capture cannot change an active search.
        inputs = JsonSerializer.Deserialize<LastNightInputs>(JsonSerializer.Serialize(capture.State.Inputs))!;
        validator = new(inputs);
        panels = new(capture); compiler = new(capture.Tables); enemy = LastNightEnemy.Read(capture.Tables);
        var skills = new LastNightSkills(capture);
        int I(JsonNode? n) => LastNightSkills.I(n);
        long N(JsonNode? n) => n == null ? 0 : long.Parse(n.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture);
        var characters = LastNightEnemy.Rows(capture.Tables, "CharTable").ToDictionary(r => I(r["id"]));
        var costumes = LastNightEnemy.Rows(capture.Tables, "CostumeTable").ToDictionary(r => I(r["id"]));
        var ownedCharacters = capture.Inventory["components"]!.AsArray().Single(r => r!["name"]!.ToString() == "characters")!["rows"]!
            .AsArray().ToDictionary(r => N(r!["invenIndex"]), r => r!);
        actors = inputs.Costumes.ToDictionary(c => c.Id, c =>
        {
            var character = characters[I(ownedCharacters[c.Character]["id"])];
            var skill = skills.Compile(c.Id); var costume = costumes[skill.CostumeId];
            return (c.Character, I(character["id"]), I(character["uniqueCharId"]), I(character["type"]),
                I(character["element"]), I(costume["buffImmuneGroupID"]), skill);
        });
        var battle = LastNightEnemy.Rows(capture.Tables, "BattleDefaultTable").Single(r => I(r["id"]) == 0);
        var limits = LastNightStatLimits.Read(battle);
        minimumDamage = LastNightSkills.D(battle["minAttackDamage"] ?? battle["MinAttackDamage"]
            ?? throw new InvalidDataException("lastnight.battle_rule_missing:minAttackDamage"));
        if (minimumDamage < 0) throw new InvalidDataException("lastnight.battle_rule_invalid");
        seeds = Enumerable.Range(0, samples).Select(i => Seed((ulong)i)).ToArray();
        kernels = new(()=>new LastNightNativeKernel(this.libraryPath,limits),trackAllValues:true);
        Identity = "lastnight-settlement-v1/" + samples.ToString(CultureInfo.InvariantCulture) + "/" +
            Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(new
            { Kernel = kernels.Value!.Identity, inputs.InventoryFingerprint, inputs.RulesFingerprint, Limits = limits }))).ToLowerInvariant();
    }

    public decimal Evaluate(LastNightInputs inputs, LastNightPlan plan, CancellationToken token) =>
        Settle(inputs, plan, 0, token).MeanDamage;

    public void ClearTransientCaches()
    {
        lifetime.EnterWriteLock();
        try
        {
            ObjectDisposedException.ThrowIf(disposed,this);
            scores.Clear();panelCache.Clear();scenarios.Clear();compiler.ClearPrepared();
            foreach(var kernel in kernels.Values)kernel.ClearCaches();
        }
        finally {lifetime.ExitWriteLock();}
    }

    public LastNightBattleEvaluation Settle(LastNightInputs current, LastNightPlan plan, double cheeringRatio, CancellationToken token)
        =>SettleCore(current,plan,cheeringRatio,token,false);

    LastNightBattleEvaluation SettleCore(LastNightInputs current, LastNightPlan plan, double cheeringRatio, CancellationToken token,bool prepared)
    {
        if (!inputs.SameResources(current)) throw new InvalidDataException("lastnight.evaluation_inputs_changed");
        if (!double.IsFinite(cheeringRatio) || cheeringRatio < 0) throw new ArgumentOutOfRangeException(nameof(cheeringRatio));
        if(!prepared){plan=plan.Copy();validator.Validate(plan);}
        lifetime.EnterReadLock();
        try
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            token.ThrowIfCancellationRequested();
            long started=System.Diagnostics.Stopwatch.GetTimestamp();
            var loads = plan.Loadouts.ToDictionary(l => l.Character);
            var resolved = new Dictionary<long, LastNightPanel>();
            var ordered = plan.Fighters.Select(id =>
            {
                token.ThrowIfCancellationRequested();
                var a = actors[id];
                if (!resolved.TryGetValue(a.Owner, out var panel))
                {
                    var load=loads[a.Owner];var e=load.Equipment;
                    var key=new PanelKey(load.Character,load.ConnectPotentialCostume,e[0],e[1],e[2],e[3],e[4]);
                    if(panelCache.TryGet(key,out panel))Interlocked.Increment(ref panelHits);
                    else panel=panelCache.Add(key,panels.Calculate(load));
                    resolved.Add(a.Owner,panel);
                }
                return new LastNightCombatActor(a.Character, a.Unique, a.Type, a.Element, a.Immune, panel, a.Skill);
            }).ToArray();
            // Exact ordered costume/panel state, including all nine stats and
            // the in-hit cheering ratio. Equivalent physical items may reuse
            // battle work while the search still retains their real item IDs.
            var state=new long[ordered.Length*10+1];state[0]=BitConverter.DoubleToInt64Bits(cheeringRatio);
            for(int i=0;i<ordered.Length;i++)
            {state[1+i*10]=plan.Fighters[i];for(int s=0;s<9;s++)state[2+i*10+s]=BitConverter.DoubleToInt64Bits(ordered[i].Panel[s]);}
            var stateKey=new StateKey(state);
            Interlocked.Add(ref panelTicks,System.Diagnostics.Stopwatch.GetTimestamp()-started);
            if(scores.TryGet(stateKey,out var cached))
            {Interlocked.Increment(ref scoreHits);token.ThrowIfCancellationRequested();return cached with{Actors=cached.Actors.ToArray(),KernelRuns=0};}
            string templateKey=string.Join(',',plan.Fighters);
            started=System.Diagnostics.Stopwatch.GetTimestamp();
            using var scene=scenarios.Acquire(templateKey,()=>
            {Interlocked.Increment(ref scenarioBuilds);return new LastNightCompiledScenario(libraryPath,compiler.BuildPrepared(ordered,enemy),kernels.Value!);});
            Interlocked.Add(ref sceneTicks,System.Diagnostics.Stopwatch.GetTimestamp()-started);
            started=System.Diagnostics.Stopwatch.GetTimestamp();
            var candidatePanels=new double[ordered.Length*9];
            for(int i=0;i<ordered.Length;i++)
            {
                for(int s=0;s<9;s++)candidatePanels[i*9+s]=ordered[i].Panel[s];
            }
            var totals = new decimal[ordered.Length]; long minimum = long.MaxValue, maximum = 0;
            int kernelRuns = 0;
            foreach (ulong seed in seeds)
            {
                var sample = scene.Scene.RunLeased(kernels.Value!,candidatePanels,seed,cheeringRatio,minimumDamage,token,kernelRuns);
                ++kernelRuns;
                Interlocked.Increment(ref kernelRunsTotal);
                minimum = Math.Min(minimum, sample.Damage); maximum = Math.Max(maximum, sample.Damage);
                for (int i = 0; i < totals.Length; i++) totals[i] += sample.ActionDamage[i];
                // Only an execution with no potentially variable random branch
                // proves all seeds equal. Equal observed scores are insufficient.
                if (kernelRuns == 1 && !sample.Stochastic)
                {
                    for (int i = 0; i < totals.Length; i++) totals[i] *= Samples;
                    break;
                }
            }
            token.ThrowIfCancellationRequested();
            Interlocked.Add(ref runTicks,System.Diagnostics.Stopwatch.GetTimestamp()-started);
            var result = new LastNightBattleEvaluation(Samples, minimum, maximum,
                plan.Fighters.Select((id, i) => new LastNightActorDamage(id, totals[i])).ToArray())
                { KernelRuns = kernelRuns };
            result.Validate(plan);scores.Add(stateKey,result);return result with{Actors=result.Actors.ToArray()};
        }
        finally { lifetime.ExitReadLock(); }
    }

    public LastNightBatchEvaluation EvaluateBatch(LastNightInputs current,IReadOnlyList<LastNightPlan> plans,CancellationToken token)
        =>EvaluateBatchCore(current,plans,token,false);

    // Only the search coordinator may pass its exclusively owned plans, after
    // checking every physical slot. Other callers retain snapshot validation.
    internal LastNightBatchEvaluation EvaluatePreparedBatch(LastNightInputs current,IReadOnlyList<LastNightPlan> plans,CancellationToken token)
        =>EvaluateBatchCore(current,plans,token,true);

    LastNightBatchEvaluation EvaluateBatchCore(LastNightInputs current,IReadOnlyList<LastNightPlan> plans,CancellationToken token,bool prepared)
    {
        long started=System.Diagnostics.Stopwatch.GetTimestamp();
        var result=new LastNightBatchEvaluation(new decimal?[plans.Count],new Exception?[plans.Count]);
        var options=Execution;
        if(!options.IsValid)throw new ArgumentException("lastnight.execution_invalid");
        try
        {
            Parallel.For(0,plans.Count,new ParallelOptions{MaxDegreeOfParallelism=options.EffectiveThreads,CancellationToken=token},i=>
            {
                try {result.Scores[i]=SettleCore(current,plans[i],0,token,prepared).MeanDamage;}
                catch(OperationCanceledException) when(token.IsCancellationRequested) { }
                catch(Exception error) {result.Errors[i]=error;}
            });
        }
        catch(OperationCanceledException) when(token.IsCancellationRequested) { }
        Interlocked.Add(ref batchTicks,System.Diagnostics.Stopwatch.GetTimestamp()-started);
        return result;
    }

    // SplitMix64 gives reproducible dispersed seeds; all plans use the same
    // sequence, including after a restart and after backstage allocation.
    static ulong Seed(ulong index)
    {
        unchecked
        {
            ulong v = index + 0x9e3779b97f4a7c15UL;
            v = (v ^ (v >> 30)) * 0xbf58476d1ce4e5b9UL;
            v = (v ^ (v >> 27)) * 0x94d049bb133111ebUL;
            return v ^ (v >> 31);
        }
    }
    public void Dispose()
    {
        lifetime.EnterWriteLock();
        try { if(disposed)return;disposed=true;scenarios.Dispose();panelCache.Clear();scores.Clear();compiler.ClearPrepared();foreach(var kernel in kernels.Values)kernel.Dispose();kernels.Dispose(); }
        finally { lifetime.ExitWriteLock(); }
    }
}
