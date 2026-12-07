using System.Runtime.ExceptionServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

namespace Dustweave.LastNight;

internal sealed record LastNightNativeResult(long Damage, long[] ActionDamage, int Hits, int Chain,
    long EnemyHealth, ulong RandomDraws, bool Stochastic);

/// <summary>Offline-only bridge to the experimental TotalWar kernel. Not a game
/// session and not a complete evaluator: the table/panel compiler must supply
/// a validated, owned immutable scenario for the lifetime of Run.</summary>
internal sealed class LastNightNativeKernel : IDisposable
{
    internal const int AbiVersion = 3;
    [StructLayout(LayoutKind.Sequential)] internal struct ActionRow { public int Unit, Costume; }
    [StructLayout(LayoutKind.Sequential)] record struct Hit
    {
        public int Kind, Critical;
        public double Basis, CriticalRate, Defense, Taken, Amplification, Chain, Cheering;
    }
    [StructLayout(LayoutKind.Sequential)] record struct Stat
    {
        public int Panel, Pressure, Uncapped, Reserved;
        public double Basis, Modifier, CriticalChance;
    }
    [StructLayout(LayoutKind.Sequential)] struct Request
    {
        public uint Size, Abi;
        public int Count, PressureEffect;
        public ulong Seed;
        public double Cheering;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 20)] public ActionRow[] Actions;
        public nint State, Damage, Cancel, Stat;
    }
    [StructLayout(LayoutKind.Sequential)] struct Result
    {
        public uint Size, Abi;
        public int Status, Completed;
        public long Damage;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 20)] public long[] Actions;
        public int Chain, Hits;
        public long EnemyHealth;
        public ulong RandomDraws;
        public int Stochastic, Reserved;
    }
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int Abi();
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int Simulate(nint scene, ref Request request, ref Result result);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int SimulatePanels(nint scene, ref Request request, [In] double[] panels, int count, ref Result result);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate nint CreatePrefix();
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void DestroyPrefix(nint prefix);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate ulong PrefixSkipped(nint prefix);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int SimulatePrepared(nint scene, ref Request request, [In] double[] panels, int count, nint prefix, int reset, ref Result result);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int DamageCallback(nint state, in Hit input, out long damage);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int StatCallback(nint state, in Stat input, out double value);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int CancelCallback(nint state);
    readonly object gate = new();
    readonly nint library;
    readonly Simulate simulate;
    readonly SimulatePanels simulatePanels;
    readonly CreatePrefix createPrefix;
    readonly DestroyPrefix destroyPrefix;
    readonly PrefixSkipped prefixSkipped;
    readonly SimulatePrepared simulatePrepared;
    nint prefix;
    readonly LastNightStatLimits limits;
    readonly Dictionary<Stat,double> statMemo = new();
    readonly Dictionary<(Hit,double),long> damageMemo = new();
    readonly DamageCallback damage;
    readonly StatCallback stat;
    readonly CancelCallback cancel;
    readonly nint damagePointer, statPointer, cancelPointer;
    CancellationToken activeToken;
    double activeMinimum;
    ExceptionDispatchInfo? fault;
    long callbackTicks;
    internal double CallbackSeconds=>callbackTicks/(double)System.Diagnostics.Stopwatch.Frequency;
    internal ulong SkippedActions { get { lock(gate)return prefix==0?0:prefixSkipped(prefix); } }
    bool disposed;
    internal string Identity { get; }
    internal nint LibraryHandle => library;
    internal static int[] Layout => [Marshal.SizeOf<Hit>(), Marshal.SizeOf<Stat>(), Marshal.SizeOf<Request>(), Marshal.SizeOf<Result>()];

    internal LastNightNativeKernel(string path, LastNightStatLimits? limits = null)
    {
        this.limits = limits ?? LastNightStatLimits.Fixture;
        path = Path.GetFullPath(path);
        library = NativeLibrary.Load(path);
        try
        {
            T Get<T>(string name) where T : Delegate => Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(library, name));
            if (Get<Abi>("bd2_last_night_abi_version")() != AbiVersion) throw new InvalidDataException("lastnight.kernel_abi_changed");
            simulate = Get<Simulate>("bd2_last_night_simulate");
            simulatePanels = Get<SimulatePanels>("bd2_last_night_simulate_panels");
            createPrefix = Get<CreatePrefix>("bd2_last_night_prefix_create");
            destroyPrefix = Get<DestroyPrefix>("bd2_last_night_prefix_destroy");
            prefixSkipped = Get<PrefixSkipped>("bd2_last_night_prefix_skipped_actions");
            simulatePrepared = Get<SimulatePrepared>("bd2_last_night_simulate_prepared");
            Identity = "totalwar-experimental-v3/" + Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(path))).ToLowerInvariant();
            damage=ResolveDamage; stat=ResolveStat; cancel=_=>activeToken.IsCancellationRequested?1:0;
            damagePointer=Marshal.GetFunctionPointerForDelegate(damage);
            statPointer=Marshal.GetFunctionPointerForDelegate(stat);
            cancelPointer=Marshal.GetFunctionPointerForDelegate(cancel);
        }
        catch { NativeLibrary.Free(library); throw; }
    }

    internal LastNightNativeResult Run(nint scenario, IReadOnlyList<ActionRow> actions, int pressureEffect,
        ulong seed, double cheering, double minimumDamage, CancellationToken token = default,double[]? panels = null,int sampleIndex = -1)
    {
        if (scenario == 0 || actions.Count is < 1 or > 20 || pressureEffect < 0 ||
            actions.Any(a => a.Unit < 0 || a.Costume <= 0) || actions.Select(a => a.Unit).Distinct().Count() != actions.Count ||
            !double.IsFinite(cheering) || cheering < 0 || !double.IsFinite(minimumDamage) || minimumDamage < 0)
            throw new InvalidDataException("lastnight.kernel_request_invalid");
        lock (gate)
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            token.ThrowIfCancellationRequested();
            activeToken=token; activeMinimum=minimumDamage; fault=null;
            var rows = new ActionRow[20];
            for (int i = 0; i < actions.Count; i++) rows[i] = actions[i];
            var request = new Request
            {
                Size = (uint)Marshal.SizeOf<Request>(), Abi = AbiVersion, Count = actions.Count,
                PressureEffect = pressureEffect, Seed = seed, Cheering = cheering, Actions = rows,
                Damage = damagePointer, Cancel = cancelPointer, Stat = statPointer
            };
            var result = new Result { Size = (uint)Marshal.SizeOf<Result>(), Actions = new long[20] };
            int status;
            try
            {
                if(panels!=null&&panels.Length!=actions.Count*9)throw new InvalidDataException("lastnight.kernel_request_invalid");
                if (panels != null && sampleIndex >= 0)
                {
                    if(prefix==0)prefix=createPrefix();
                    if(prefix==0)throw new OutOfMemoryException();
                    status=simulatePrepared(scenario,ref request,panels,actions.Count,prefix,sampleIndex==0?1:0,ref result);
                }
                else status = panels==null?simulate(scenario, ref request, ref result):simulatePanels(scenario,ref request,panels,actions.Count,ref result);
            }
            finally { activeToken=default; GC.KeepAlive(this); }
            fault?.Throw();
            token.ThrowIfCancellationRequested();
            if (status != 0 || result.Status != 0 || result.Abi != AbiVersion || result.Completed != actions.Count)
                throw new InvalidDataException("lastnight.kernel_evaluation_incomplete",new InvalidDataException(
                    $"status={status}; completed={result.Completed}/{actions.Count}; costume="+
                    (result.Completed>=0&&result.Completed<actions.Count?actions[result.Completed].Costume:0)+$"; seed={seed}"));
            var breakdown = result.Actions.Take(actions.Count).ToArray();
            if (breakdown.Any(v => v < 0) || breakdown.Aggregate(0L, (sum, v) => checked(sum + v)) != result.Damage ||
                result.Hits < 0 || result.Chain < 0 || result.Stochastic is < 0 or > 1)
                throw new InvalidDataException("lastnight.kernel_result_invalid");
            return new(result.Damage, breakdown, result.Hits, result.Chain, result.EnemyHealth, result.RandomDraws, result.Stochastic != 0);
        }
    }

    int ResolveDamage(nint _,in Hit hit,out long value)
    {
        long started=System.Diagnostics.Stopwatch.GetTimestamp();
        value=0;
        try
        {
            activeToken.ThrowIfCancellationRequested();
            if(damageMemo.TryGetValue((hit,activeMinimum),out value))return 0;
            value=LastNightDamage.Resolve(new((LastNightDamageKind)hit.Kind,hit.Basis,activeMinimum)
            {Critical=hit.Critical!=0,CriticalDamageRate=hit.CriticalRate,Defense=hit.Defense,
                TakenMultiplier=hit.Taken,AmplificationMultiplier=hit.Amplification,ChainMultiplier=hit.Chain},hit.Cheering).Damage;
            if(damageMemo.Count>=8192)damageMemo.Clear();
            damageMemo.Add((hit,activeMinimum),value);return 0;
        }
        catch(Exception error){fault??=ExceptionDispatchInfo.Capture(error);return -1;}
        finally{callbackTicks+=System.Diagnostics.Stopwatch.GetTimestamp()-started;}
    }
    int ResolveStat(nint _,in Stat input,out double value)
    {
        long started=System.Diagnostics.Stopwatch.GetTimestamp();
        value=0;
        try
        {
            activeToken.ThrowIfCancellationRequested();
            if(statMemo.TryGetValue(input,out value))return 0;
            value=LastNightStats.Resolve(input.Panel,input.Basis,input.Modifier,input.Pressure!=0,input.Uncapped!=0,input.CriticalChance,limits);
            if(statMemo.Count>=8192)statMemo.Clear();
            statMemo.Add(input,value);return 0;
        }
        catch(Exception error){fault??=ExceptionDispatchInfo.Capture(error);return -1;}
        finally{callbackTicks+=System.Diagnostics.Stopwatch.GetTimestamp()-started;}
    }

    internal void ClearCaches(){lock(gate){statMemo.Clear();statMemo.TrimExcess();damageMemo.Clear();damageMemo.TrimExcess();fault=null;if(prefix!=0){destroyPrefix(prefix);prefix=0;}}}

    public void Dispose()
    {
        lock (gate) { if (disposed) return; disposed = true;statMemo.Clear();damageMemo.Clear();if(prefix!=0){destroyPrefix(prefix);prefix=0;}NativeLibrary.Free(library); }
    }
}
