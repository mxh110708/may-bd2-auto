using System.Collections.Concurrent;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Security.Cryptography;

namespace Dustweave.LastNight;

/// <summary>One immutable account snapshot, shared numerical kernel and fixed
/// random sample set for all candidates and final settlements. Sampling is an
/// estimate, never an assertion of the globally optimal team or a guaranteed
/// in-game score. No game access occurs during evaluation.</summary>
public sealed class LastNightSettlementEvaluator : ILastNightSettlementEvaluator, ILastNightBatchEvaluator, ILastNightExclusiveOptionCatalog, IDisposable
{
    readonly ReaderWriterLockSlim lifetime = new();
    readonly LastNightInputs inputs;
    readonly LastNightPlanValidator validator;
    readonly LastNightPanels panels;
    readonly LastNightScenario compiler;
    readonly LastNightCombatEnemy enemy;
    readonly LastNightNativeCatalog? catalog;
    readonly ThreadLocal<WorkerState> workers;
    readonly LastNightScenarioCache scenarios = new(256);
    readonly LastNightShardedMemo<StateKey,CachedBattle> scores = new(8192);
    readonly Dictionary<long, ActorMeta> actors;
    readonly string libraryPath;
    readonly double minimumDamage;
    readonly ulong[] seeds;
    bool disposed;
    public string Identity { get; }
    public int Samples => seeds.Length;
    public LastNightExecutionOptions Execution { get; set; } = new();
    long scenarioBuilds, batchTicks;
    public object Diagnostics
    {
        get
        {
            long pHits = 0, sHits = 0, kRuns = 0, pTicks = 0, sTicks = 0, rTicks = 0, fastReplays = 0, boundaryCalls = 0;
            double cbSec = 0;
            ulong skipped = 0;
            foreach (var w in workers.Values)
            {
                pHits += Volatile.Read(ref w.PanelHits);
                sHits += Volatile.Read(ref w.ScoreHits);
                kRuns += Volatile.Read(ref w.KernelRuns);
                pTicks += Volatile.Read(ref w.PanelTicks);
                sTicks += Volatile.Read(ref w.SceneTicks);
                rTicks += Volatile.Read(ref w.RunTicks);
                cbSec += w.Kernel.CallbackSeconds;
                skipped += w.Kernel.SkippedActions;
                fastReplays += w.Kernel.FastReplays;
                boundaryCalls += w.Kernel.InlineBoundaryCallbacks;
            }
            return new
            {
                PanelHits = pHits,
                ScoreHits = sHits,
                ScenarioBuilds = Interlocked.Read(ref scenarioBuilds),
                KernelRuns = kRuns,
                PanelSeconds = pTicks / (double)System.Diagnostics.Stopwatch.Frequency,
                SceneSeconds = sTicks / (double)System.Diagnostics.Stopwatch.Frequency,
                RunSeconds = rTicks / (double)System.Diagnostics.Stopwatch.Frequency,
                CallbackSeconds = cbSec,
                PrefixActionsSkipped = skipped,
                BatchSeconds = Interlocked.Read(ref batchTicks) / (double)System.Diagnostics.Stopwatch.Frequency,
                FastReplays = fastReplays,
                InlineBoundaryCallbacks = boundaryCalls
            };
        }
    }
    readonly record struct ActorMeta(long Owner, int OwnerCharIndex, int CatalogUnit,
        int Character, int Unique, int Type, int Element, int Immune, LastNightCompiledSkill Skill, LastNightCostumeRole Role);
    readonly record struct PanelKey(long Character,int Potential,long A,long B,long C,long D,long E,byte AltMask);
    readonly Dictionary<long, long> ownerByCostume;
    readonly Dictionary<long, LastNightEquipment> gearById;
    IReadOnlyDictionary<long, LastNightSwitchableMainOption> ILastNightExclusiveOptionCatalog.SwitchableMainOptions => panels.SwitchableMainOptions;
    bool ILastNightExclusiveOptionCatalog.TryGetCostumeRole(long costumeId, out LastNightCostumeRole role)
    {
        if (actors.TryGetValue(costumeId, out var meta)) { role = meta.Role; return true; }
        role = default;
        return false;
    }
    readonly struct CachedBattle(int samples, long minDamage, long maxDamage, decimal totalDamage, long[]? actionLongs, decimal[]? actionDecimals)
    {
        internal readonly int Samples = samples;
        internal readonly long MinDamage = minDamage;
        internal readonly long MaxDamage = maxDamage;
        internal readonly decimal TotalDamage = totalDamage;
        internal readonly long[]? ActionLongs = actionLongs;
        internal readonly decimal[]? ActionDecimals = actionDecimals;
        internal decimal MeanDamage => TotalDamage / Samples;
        internal LastNightBattleEvaluation Materialize(long[] fighters, int kernelRuns)
        {
            int n = fighters.Length;
            var actors = new LastNightActorDamage[n];
            if (ActionLongs != null)
                for (int i = 0; i < n; i++) actors[i] = new(fighters[i], ActionLongs[i]);
            else
                for (int i = 0; i < n; i++) actors[i] = new(fighters[i], ActionDecimals![i]);
            return new LastNightBattleEvaluation(Samples, MinDamage, MaxDamage, actors) { KernelRuns = kernelRuns };
        }
    }

    sealed class StateKey : IEquatable<StateKey>
    {
        readonly long[] values;
        int length;
        int hash;
        internal StateKey(long[] values, int length, int hash) { this.values = values; this.length = length; this.hash = hash; }
        internal StateKey(long[] values) : this(values, values.Length, ComputeHash(values.AsSpan())) { }
        internal void Reset(int newLength)
        {
            length = newLength;
            hash = ComputeHash(values.AsSpan(0, newLength));
        }
        internal StateKey Clone()
        {
            var copy = new long[length];
            values.AsSpan(0, length).CopyTo(copy);
            return new StateKey(copy, length, hash);
        }
        static int ComputeHash(ReadOnlySpan<long> items)
        {
            var h = new HashCode();
            for (int i = 0; i < items.Length; i++) h.Add(items[i]);
            return h.ToHashCode();
        }
        public bool Equals(StateKey? other) => other != null && hash == other.hash &&
            values.AsSpan(0, length).SequenceEqual(other.values.AsSpan(0, other.length));
        public override bool Equals(object? other) => other is StateKey key && Equals(key);
        public override int GetHashCode() => hash;
    }

    sealed class WorkerState : IDisposable
    {
        const int PanelCacheCapacity = 4096;
        internal readonly LastNightNativeKernel Kernel;
        readonly Dictionary<PanelKey, LastNightPanel> panelCache = new(256);
        readonly Queue<PanelKey> panelOrder = new(256);
        internal readonly int[] LoadoutHint;
        internal readonly LastNightPanel[] ResolvedPanels;
        internal readonly int[] ResolvedStamp;
        internal int Stamp;
        internal readonly long[] KeyBuffer = new long[20 * 10 + 1];
        internal readonly StateKey ProbeKey;
        internal long PanelHits, ScoreHits, KernelRuns, PanelTicks, SceneTicks, RunTicks;

        internal WorkerState(LastNightNativeKernel kernel, int characterCount)
        {
            Kernel = kernel;
            LoadoutHint = new int[characterCount];
            ResolvedPanels = new LastNightPanel[characterCount];
            ResolvedStamp = new int[characterCount];
            ProbeKey = new StateKey(KeyBuffer, 0, 0);
        }

        internal bool TryGetPanel(PanelKey key, out LastNightPanel panel) => panelCache.TryGetValue(key, out panel);
        internal void AddPanel(PanelKey key, LastNightPanel panel)
        {
            if (panelCache.ContainsKey(key)) return;
            while (panelCache.Count >= PanelCacheCapacity) panelCache.Remove(panelOrder.Dequeue());
            panelCache.Add(key, panel);
            panelOrder.Enqueue(key);
        }
        internal void ClearCaches()
        {
            panelCache.Clear();
            panelCache.TrimExcess();
            panelOrder.Clear();
            panelOrder.TrimExcess();
            Kernel.ClearCaches();
        }
        public void Dispose()
        {
            panelCache.Clear();
            panelOrder.Clear();
            Kernel.Dispose();
        }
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
        actors = new Dictionary<long, ActorMeta>(inputs.Costumes.Length);
        ownerByCostume = new Dictionary<long, long>(inputs.Costumes.Length);
        gearById = inputs.Equipment.ToDictionary(e => e.Id);
        var catalogActors = new List<LastNightCombatActor>(inputs.Costumes.Length);
        var dummyPanel = new LastNightPanel(1, 0, 0, 0, 0, 0, 0, 0, 0);
        for (int idx = 0; idx < inputs.Costumes.Length; idx++)
        {
            var c = inputs.Costumes[idx];
            var character = characters[I(ownedCharacters[c.Character]["id"])];
            var skill = skills.Compile(c.Id); var costume = costumes[skill.CostumeId];
            int charId = I(character["id"]), unique = I(character["uniqueCharId"]),
                type = I(character["type"]), element = I(character["element"]),
                immune = I(costume["buffImmuneGroupID"]);
            int ownerCharIndex = panels.CharacterIndex(c.Character);
            var role = LastNightExclusiveOptions.ClassifyCostume(skill);
            actors.Add(c.Id, new(c.Character, ownerCharIndex, idx, charId, unique, type, element, immune, skill, role));
            ownerByCostume.Add(c.Id, c.Character);
            catalogActors.Add(new LastNightCombatActor(charId, unique, type, element, immune, dummyPanel, skill));
        }
        var battle = LastNightEnemy.Rows(capture.Tables, "BattleDefaultTable").Single(r => I(r["id"]) == 0);
        var limits = LastNightStatLimits.Read(battle);
        minimumDamage = LastNightSkills.D(battle["minAttackDamage"] ?? battle["MinAttackDamage"]
            ?? throw new InvalidDataException("lastnight.battle_rule_missing:minAttackDamage"));
        if (minimumDamage < 0) throw new InvalidDataException("lastnight.battle_rule_invalid");
        seeds = Enumerable.Range(0, samples).Select(i => Seed((ulong)i)).ToArray();
        if (catalogActors.Count is >= 1 and < 2048)
        {
            try
            {
                var catalogData = compiler.BuildCatalog(catalogActors, enemy);
                catalog = LastNightNativeCatalog.TryCreate(this.libraryPath, catalogData, limits, minimumDamage, seeds);
            }
            catch (InvalidDataException) { catalog = null; }
        }
        int charCount = panels.CharacterCount;
        workers = new(() => new WorkerState(new LastNightNativeKernel(this.libraryPath, limits), charCount), trackAllValues: true);
        Identity = "lastnight-settlement-v2/" + samples.ToString(CultureInfo.InvariantCulture) + "/" +
            Convert.ToHexString(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(new
            { Kernel = workers.Value!.Kernel.Identity, inputs.InventoryFingerprint, inputs.RulesFingerprint, Limits = limits }))).ToLowerInvariant();
    }

    public decimal Evaluate(LastNightInputs inputs, LastNightPlan plan, CancellationToken token) =>
        Settle(inputs, plan, 0, token).MeanDamage;

    public void ClearTransientCaches()
    {
        lifetime.EnterWriteLock();
        try
        {
            ObjectDisposedException.ThrowIf(disposed,this);
            scores.Clear();scenarios.Clear();compiler.ClearPrepared();
            foreach(var worker in workers.Values)worker.ClearCaches();
        }
        finally {lifetime.ExitWriteLock();}
    }

    public LastNightBattleEvaluation Settle(LastNightInputs current, LastNightPlan plan, double cheeringRatio, CancellationToken token)
    {
        if (!inputs.SameResources(current)) throw new InvalidDataException("lastnight.evaluation_inputs_changed");
        if (!double.IsFinite(cheeringRatio) || cheeringRatio < 0) throw new ArgumentOutOfRangeException(nameof(cheeringRatio));
        plan = plan.Copy(); validator.Validate(plan);
        lifetime.EnterReadLock();
        try
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            token.ThrowIfCancellationRequested();
            var cached = EvaluateWithWorker(workers.Value!, plan, cheeringRatio, 0, token, out int runs);
            return cached.Materialize(plan.Fighters, runs);
        }
        finally { lifetime.ExitReadLock(); }
    }

    static LastNightLoadout FindLoadout(LastNightLoadout[] loadouts, long characterId, ref int hint)
    {
        int idx = hint;
        if ((uint)idx < (uint)loadouts.Length && loadouts[idx].Character == characterId) return loadouts[idx];
        for (int i = 0; i < loadouts.Length; i++)
        {
            if (loadouts[i].Character == characterId) { hint = i; return loadouts[i]; }
        }
        throw new InvalidDataException("lastnight.loadouts_incomplete");
    }

    CachedBattle EvaluateWithWorker(WorkerState worker, LastNightPlan plan, double cheeringRatio,
        nint batchCancelFlag, CancellationToken token, out int kernelRuns)
    {
        token.ThrowIfCancellationRequested();
        long started = System.Diagnostics.Stopwatch.GetTimestamp();
        long[] fighters = plan.Fighters;
        int n = fighters.Length;
        int stamp = ++worker.Stamp;
        if (stamp == 0) { Array.Clear(worker.ResolvedStamp); stamp = ++worker.Stamp; }

        var mainOptions = plan.MainOptions;
        bool hasMainOptions = mainOptions is { Length: > 0 };
        if (hasMainOptions)
        {
            for (int m = 0; m < mainOptions!.Length; m++)
            {
                var choice = mainOptions[m];
                if (!panels.TryGetSwitchable(choice.Equipment, out var sw) || choice.GroupId != sw.GroupId || choice.OptionId != sw.AlternateOptionId)
                    throw new InvalidDataException("lastnight.main_option_invalid");
                if (!gearById.TryGetValue(choice.Equipment, out var item) || item.AllowedCharacters.Length != 1 ||
                    !LastNightExclusiveOptions.MatchesAnyFrontlineRole(choice.OptionId, item.AllowedCharacters[0], fighters, ownerByCostume,
                        cid => actors[cid].Role))
                    throw new InvalidDataException("lastnight.main_option_invalid");
            }
        }
        Span<double> candidatePanels = stackalloc double[n * 9];
        Span<int> catalogUnits = stackalloc int[n];
        long[] keyBuf = worker.KeyBuffer;
        keyBuf[0] = BitConverter.DoubleToInt64Bits(cheeringRatio);

        for (int i = 0; i < n; i++)
        {
            long fighterId = fighters[i];
            var a = actors[fighterId];
            catalogUnits[i] = a.CatalogUnit;
            int ownerIdx = a.OwnerCharIndex;
            LastNightPanel panel;
            if (worker.ResolvedStamp[ownerIdx] == stamp)
            {
                panel = worker.ResolvedPanels[ownerIdx];
            }
            else
            {
                var load = FindLoadout(plan.Loadouts, a.Owner, ref worker.LoadoutHint[ownerIdx]);
                var e = load.Equipment;
                byte altMask = hasMainOptions ? panels.ResolveAltMask(e, mainOptions) : (byte)0;
                var pKey = new PanelKey(load.Character, load.ConnectPotentialCostume, e[0], e[1], e[2], e[3], e[4], altMask);
                if (worker.TryGetPanel(pKey, out panel))
                {
                    worker.PanelHits++;
                }
                else
                {
                    panel = panels.CalculateByIndex(ownerIdx, load.ConnectPotentialCostume, e, altMask);
                    worker.AddPanel(pKey, panel);
                }
                worker.ResolvedPanels[ownerIdx] = panel;
                worker.ResolvedStamp[ownerIdx] = stamp;
            }
            var panelSlice = candidatePanels.Slice(i * 9, 9);
            panel.CopyTo(panelSlice);
            int keyOffset = 1 + i * 10;
            keyBuf[keyOffset] = fighterId;
            for (int s = 0; s < 9; s++) keyBuf[keyOffset + 1 + s] = BitConverter.DoubleToInt64Bits(panelSlice[s]);
        }

        worker.ProbeKey.Reset(n * 10 + 1);
        worker.PanelTicks += System.Diagnostics.Stopwatch.GetTimestamp() - started;

        if (scores.TryGet(worker.ProbeKey, out var cached))
        {
            worker.ScoreHits++;
            token.ThrowIfCancellationRequested();
            kernelRuns = 0;
            return cached;
        }

        // Fast native catalog path: 0 scenario builds, 1 blittable P/Invoke,
        // exact inline math + self-verifying exact 128-seed replay in C++.
        if (catalog != null && worker.Kernel.SupportsCatalog)
        {
            started = System.Diagnostics.Stopwatch.GetTimestamp();
            if (worker.Kernel.TryEvalCatalog(catalog.Handle, catalogUnits, candidatePanels, 0, cheeringRatio,
                minimumDamage, batchCancelFlag, token, out var catRes))
            {
                worker.KernelRuns += catRes.SamplesExecuted;
                worker.RunTicks += System.Diagnostics.Stopwatch.GetTimestamp() - started;
                var totalsSpan = catRes.ActionTotals.AsSpan();
                long minD = catRes.MinDamage, maxD = catRes.MaxDamage;
                if (minD < 0 || maxD < minD) throw new InvalidDataException("lastnight.evaluation_invalid");
                var actionLongs = new long[n];
                decimal totalD = 0m;
                for (int i = 0; i < n; i++)
                {
                    long v = totalsSpan[i];
                    if (v < 0) throw new InvalidDataException("lastnight.evaluation_invalid");
                    actionLongs[i] = v;
                    totalD = checked(totalD + v);
                }
                if (totalD < (decimal)minD * Samples || totalD > (decimal)maxD * Samples)
                    throw new InvalidDataException("lastnight.evaluation_invalid");
                var entry = new CachedBattle(Samples, minD, maxD, totalD, actionLongs, null);
                scores.Add(worker.ProbeKey.Clone(), entry);
                kernelRuns = catRes.SamplesExecuted;
                return entry;
            }
        }

        // Legacy fallback path (older native DLL, >2047 costumes, or synthetic int64 total overflow).
        var ordered = new LastNightCombatActor[n];
        for (int i = 0; i < n; i++)
        {
            var a = actors[fighters[i]];
            ordered[i] = new LastNightCombatActor(a.Character, a.Unique, a.Type, a.Element, a.Immune,
                worker.ResolvedPanels[a.OwnerCharIndex], a.Skill);
        }
        string templateKey = string.Join(',', fighters);
        started = System.Diagnostics.Stopwatch.GetTimestamp();
        using var scene = scenarios.Acquire(templateKey, () =>
        {
            Interlocked.Increment(ref scenarioBuilds);
            return new LastNightCompiledScenario(libraryPath, compiler.BuildPrepared(ordered, enemy), worker.Kernel);
        });
        worker.SceneTicks += System.Diagnostics.Stopwatch.GetTimestamp() - started;
        started = System.Diagnostics.Stopwatch.GetTimestamp();
        var panelArray = candidatePanels.ToArray();
        var totals = new decimal[n]; long minimum = long.MaxValue, maximum = 0;
        int runsCount = 0;
        foreach (ulong seed in seeds)
        {
            var sample = scene.Scene.RunLeased(worker.Kernel, panelArray, seed, cheeringRatio, minimumDamage, token, runsCount);
            ++runsCount;
            worker.KernelRuns++;
            minimum = Math.Min(minimum, sample.Damage); maximum = Math.Max(maximum, sample.Damage);
            for (int i = 0; i < totals.Length; i++) totals[i] += sample.ActionDamage[i];
            if (runsCount == 1 && !sample.Stochastic)
            {
                for (int i = 0; i < totals.Length; i++) totals[i] *= Samples;
                break;
            }
        }
        token.ThrowIfCancellationRequested();
        worker.RunTicks += System.Diagnostics.Stopwatch.GetTimestamp() - started;
        decimal fallbackTotal = 0m;
        if (minimum < 0 || maximum < minimum) throw new InvalidDataException("lastnight.evaluation_invalid");
        for (int i = 0; i < n; i++)
        {
            if (totals[i] < 0 || totals[i] != decimal.Truncate(totals[i])) throw new InvalidDataException("lastnight.evaluation_invalid");
            fallbackTotal = checked(fallbackTotal + totals[i]);
        }
        if (fallbackTotal < (decimal)minimum * Samples || fallbackTotal > (decimal)maximum * Samples)
            throw new InvalidDataException("lastnight.evaluation_invalid");
        var fallbackEntry = new CachedBattle(Samples, minimum, maximum, fallbackTotal, null, totals);
        scores.Add(worker.ProbeKey.Clone(), fallbackEntry);
        kernelRuns = runsCount;
        return fallbackEntry;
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
        if(plans.Count==0){Interlocked.Add(ref batchTicks,System.Diagnostics.Stopwatch.GetTimestamp()-started);return result;}
        if(!inputs.SameResources(current))
        {
            var mismatch=new InvalidDataException("lastnight.evaluation_inputs_changed");
            for(int i=0;i<plans.Count;i++)result.Errors[i]=mismatch;
            Interlocked.Add(ref batchTicks,System.Diagnostics.Stopwatch.GetTimestamp()-started);
            return result;
        }
        nint batchCancelFlag = 0;
        CancellationTokenRegistration registration = default;
        if (token.CanBeCanceled)
        {
            batchCancelFlag = Marshal.AllocHGlobal(sizeof(int));
            Marshal.WriteInt32(batchCancelFlag, 0);
            nint captured = batchCancelFlag;
            registration = token.Register(() => Marshal.WriteInt32(captured, 1));
            if (token.IsCancellationRequested) Marshal.WriteInt32(batchCancelFlag, 1);
        }
        try
        {
            var partitioner = Partitioner.Create(0, plans.Count);
            var parallelOptions = new ParallelOptions { MaxDegreeOfParallelism = options.EffectiveThreads, CancellationToken = token };
            Parallel.ForEach(partitioner, parallelOptions, range =>
            {
                lifetime.EnterReadLock();
                try
                {
                    ObjectDisposedException.ThrowIf(disposed, this);
                    var worker = workers.Value!;
                    for (int i = range.Item1; i < range.Item2; i++)
                    {
                        if (token.IsCancellationRequested) break;
                        try
                        {
                            var plan = plans[i];
                            if (!prepared) { plan = plan.Copy(); validator.Validate(plan); }
                            result.Scores[i] = EvaluateWithWorker(worker, plan, 0, batchCancelFlag, token, out _).MeanDamage;
                        }
                        catch (OperationCanceledException) when (token.IsCancellationRequested) { break; }
                        catch (Exception error) { result.Errors[i] = error; }
                    }
                }
                catch (OperationCanceledException) when (token.IsCancellationRequested) { }
                catch (Exception error)
                {
                    for (int i = range.Item1; i < range.Item2; i++)
                        if (result.Scores[i] == null && result.Errors[i] == null) result.Errors[i] = error;
                }
                finally { lifetime.ExitReadLock(); }
            });
        }
        catch(OperationCanceledException) when(token.IsCancellationRequested) { }
        finally
        {
            registration.Dispose();
            if (batchCancelFlag != 0) Marshal.FreeHGlobal(batchCancelFlag);
        }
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
        try
        {
            if(disposed)return;disposed=true;
            scenarios.Dispose();scores.Clear();compiler.ClearPrepared();
            foreach(var worker in workers.Values)worker.Dispose();
            workers.Dispose();
            catalog?.Dispose();
        }
        finally { lifetime.ExitWriteLock(); }
    }
}
