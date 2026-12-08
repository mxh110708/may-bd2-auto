namespace Dustweave.LastNight;

public enum LastNightComputeIntensity { Light, Balanced, Full }

/// <summary>Resource controls never change the numerical sample set or scoring.
/// The private workstation uses the same engine, with a measured thread preset.</summary>
public sealed record LastNightExecutionOptions(int Threads = 0, LastNightComputeIntensity Intensity = LastNightComputeIntensity.Balanced)
{
    public int EffectiveThreads => Threads == 0 ? Math.Max(1, Math.Min(16, Environment.ProcessorCount / 2))
        : Math.Clamp(Threads, 1, Math.Min(64, Environment.ProcessorCount));
    public int DutyPercent => Intensity switch { LastNightComputeIntensity.Light => 35, LastNightComputeIntensity.Balanced => 65, _ => 100 };
    public bool IsValid => Threads is >= 0 and <= 64 && Enum.IsDefined(Intensity);
    public static LastNightExecutionOptions Workstation5950X => new(16, LastNightComputeIntensity.Full);
}

// A batch exposes completed slots independently. The coordinator commits them
// in generation order; cancellation never consumes an unfinished candidate.
public interface ILastNightBatchEvaluator : ILastNightFrontlineEvaluator
{
    LastNightExecutionOptions Execution { get; set; }
    LastNightBatchEvaluation EvaluateBatch(LastNightInputs inputs, IReadOnlyList<LastNightPlan> plans, CancellationToken token);
}
public sealed record LastNightBatchEvaluation(decimal?[] Scores, Exception?[] Errors);

/// <summary>Bounded exact-state memoization. No rounded panel keys and no
/// merging by damage alone: future buff/chain effects may distinguish states.</summary>
internal sealed class LastNightMemo<TKey,TValue>(int capacity) where TKey:notnull
{
    readonly object gate = new();
    readonly Dictionary<TKey,TValue> values = new();
    readonly Queue<TKey> order = new();
    internal bool TryGet(TKey key, out TValue value) { lock(gate) return values.TryGetValue(key,out value!); }
    internal TValue Add(TKey key,TValue value)
    {
        lock(gate)
        {
            if(values.TryGetValue(key,out var found))return found;
            while(values.Count>=capacity)values.Remove(order.Dequeue());
            values.Add(key,value);order.Enqueue(key);return value;
        }
    }
    internal void Clear(){lock(gate){values.Clear();values.TrimExcess();order.Clear();order.TrimExcess();}}
}

/// <summary>64-stripe bounded exact-state memo eliminating cross-worker lock
/// contention during parallel batch evaluation.</summary>
internal sealed class LastNightShardedMemo<TKey, TValue> where TKey : notnull
{
    const int ShardCount = 64;
    const int ShardMask = ShardCount - 1;
    readonly LastNightMemo<TKey, TValue>[] shards;

    internal LastNightShardedMemo(int totalCapacity)
    {
        int perShard = Math.Max(1, (totalCapacity + ShardCount - 1) / ShardCount);
        shards = new LastNightMemo<TKey, TValue>[ShardCount];
        for (int i = 0; i < ShardCount; i++) shards[i] = new(perShard);
    }

    static int ShardIndex(TKey key) => (int)((uint)key.GetHashCode() & ShardMask);
    internal bool TryGet(TKey key, out TValue value) => shards[ShardIndex(key)].TryGet(key, out value);
    internal TValue Add(TKey key, TValue value) => shards[ShardIndex(key)].Add(key, value);
    internal void Clear() { foreach (var shard in shards) shard.Clear(); }
}
