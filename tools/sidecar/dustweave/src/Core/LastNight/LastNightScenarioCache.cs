namespace Dustweave.LastNight;

// Bounded immutable scenario reuse. Eviction releases native memory only after
// the final active borrower finishes; parallel battles never share mutable state.
internal sealed class LastNightScenarioCache(int capacity) : IDisposable
{
    sealed class Entry(LastNightCompiledScenario scene)
    {internal readonly LastNightCompiledScenario Scene=scene;internal int Users;internal bool Retired;}
    readonly object gate=new();
    readonly Dictionary<string,Entry> entries=new(StringComparer.Ordinal);
    readonly Queue<string> order=new();
    bool disposed;
    internal sealed class Lease(LastNightCompiledScenario scene,Action release):IDisposable
    {
        internal LastNightCompiledScenario Scene=>scene;
        Action? release=release;
        public void Dispose()=>Interlocked.Exchange(ref release,null)?.Invoke();
    }
    internal Lease Acquire(string key,Func<LastNightCompiledScenario> create)
    {
        // Compile under the short cache gate once per composition/order.
        // Native runs occur outside it; equipment candidates share no run lock.
        lock(gate)
        {
            ObjectDisposedException.ThrowIf(disposed,this);
            if(!entries.TryGetValue(key,out var entry))
            {
                var scene=create();
                while(entries.Count>=capacity)
                {
                    string oldKey=order.Dequeue();var old=entries[oldKey];entries.Remove(oldKey);old.Retired=true;
                    if(old.Users==0)old.Scene.Dispose();
                }
                entries.Add(key,entry=new(scene));order.Enqueue(key);
            }
            entry.Users++;
            return new(entry.Scene,()=>Release(entry));
        }
    }
    void Release(Entry entry)
    {lock(gate){if(--entry.Users==0&&entry.Retired)entry.Scene.Dispose();}}
    public void Dispose()
    {
        lock(gate)
        {
            if(disposed)return;disposed=true;
            Clear();
        }
    }
    internal void Clear()
    {
        lock(gate)
        {
            foreach(var entry in entries.Values){entry.Retired=true;if(entry.Users==0)entry.Scene.Dispose();}
            entries.Clear();entries.TrimExcess();order.Clear();order.TrimExcess();
        }
    }
}
