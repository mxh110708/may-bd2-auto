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
    internal const int StatusCancelled = -90;
    internal const int StatusCapacity = -23;
    [StructLayout(LayoutKind.Sequential)] internal struct ActionRow { public int Unit, Costume; }
    [StructLayout(LayoutKind.Sequential)] internal struct Int20
    {
        public int V0, V1, V2, V3, V4, V5, V6, V7, V8, V9, V10, V11, V12, V13, V14, V15, V16, V17, V18, V19;
        public Span<int> AsSpan() => MemoryMarshal.CreateSpan(ref V0, 20);
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Long20
    {
        public long V0, V1, V2, V3, V4, V5, V6, V7, V8, V9, V10, V11, V12, V13, V14, V15, V16, V17, V18, V19;
        public Span<long> AsSpan() => MemoryMarshal.CreateSpan(ref V0, 20);
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Rules
    {
        public uint Size, Reserved;
        public double AtkMin, AtkMax, DefMin, DefMax, CriMin, CriMax, CriDMin, CriDMax, CriOverflow, MinDamage;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct CatalogEvalRequest
    {
        public uint Size, Abi;
        public int ActionCount, PressureEffect;
        public double Cheering;
        public Int20 CatalogUnits;
        public nint State, Damage, Stat, CancelFlag;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct CatalogEvalResult
    {
        public uint Size, Abi;
        public int Status, SamplesExecuted, Stochastic, FastReplayed;
        public long TotalDamage, MinDamage, MaxDamage;
        public Long20 ActionTotals;
        public ulong CallbackCount;
    }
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
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate nint CreateWorkspace();
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void DestroyWorkspace(nint workspace);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int EvalCatalogFn(nint catalog, nint workspace, ref CatalogEvalRequest request, ref double panels, int count, ref CatalogEvalResult result);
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
    readonly CreateWorkspace? createWorkspace;
    readonly DestroyWorkspace? destroyWorkspace;
    readonly EvalCatalogFn? evalCatalog;
    nint prefix;
    nint workspace;
    nint localCancelFlag;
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
    long fastReplays;
    long inlineBoundaryCallbacks;
    internal double CallbackSeconds=>callbackTicks/(double)System.Diagnostics.Stopwatch.Frequency;
    internal ulong SkippedActions { get { lock(gate)return prefix==0?0:prefixSkipped(prefix); } }
    internal long FastReplays => Volatile.Read(ref fastReplays);
    internal long InlineBoundaryCallbacks => Volatile.Read(ref inlineBoundaryCallbacks);
    internal bool SupportsCatalog => evalCatalog != null;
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
            if (NativeLibrary.TryGetExport(library, "bd2_last_night_workspace_create", out nint wsCreate) &&
                NativeLibrary.TryGetExport(library, "bd2_last_night_workspace_destroy", out nint wsDestroy) &&
                NativeLibrary.TryGetExport(library, "bd2_last_night_eval_catalog", out nint evalCat))
            {
                createWorkspace = Marshal.GetDelegateForFunctionPointer<CreateWorkspace>(wsCreate);
                destroyWorkspace = Marshal.GetDelegateForFunctionPointer<DestroyWorkspace>(wsDestroy);
                evalCatalog = Marshal.GetDelegateForFunctionPointer<EvalCatalogFn>(evalCat);
                localCancelFlag = Marshal.AllocHGlobal(sizeof(int));
                Marshal.WriteInt32(localCancelFlag, 0);
            }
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

    internal bool TryEvalCatalog(nint catalogHandle, ReadOnlySpan<int> catalogUnits, ReadOnlySpan<double> panels,
        int pressureEffect, double cheering, double minimumDamage, nint externalCancelFlag, CancellationToken token,
        out CatalogEvalResult result)
    {
        result = default;
        if (evalCatalog == null || catalogHandle == 0) return false;
        int count = catalogUnits.Length;
        if (count is < 1 or > 20 || panels.Length != count * 9 || pressureEffect < 0 ||
            !double.IsFinite(cheering) || cheering < 0 || !double.IsFinite(minimumDamage) || minimumDamage < 0)
            throw new InvalidDataException("lastnight.kernel_request_invalid");
        lock (gate)
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            token.ThrowIfCancellationRequested();
            if (workspace == 0)
            {
                workspace = createWorkspace!();
                if (workspace == 0) throw new OutOfMemoryException();
            }
            nint cancelPtr = externalCancelFlag;
            CancellationTokenRegistration registration = default;
            if (cancelPtr == 0 && token.CanBeCanceled)
            {
                cancelPtr = localCancelFlag;
                Marshal.WriteInt32(cancelPtr, 0);
                nint captured = cancelPtr;
                registration = token.Register(() => Marshal.WriteInt32(captured, 1));
                if (token.IsCancellationRequested) Marshal.WriteInt32(cancelPtr, 1);
            }
            activeToken = token;
            activeMinimum = minimumDamage;
            fault = null;
            var request = new CatalogEvalRequest
            {
                Size = (uint)Marshal.SizeOf<CatalogEvalRequest>(),
                Abi = AbiVersion,
                ActionCount = count,
                PressureEffect = pressureEffect,
                Cheering = cheering,
                Damage = damagePointer,
                Stat = statPointer,
                CancelFlag = cancelPtr
            };
            catalogUnits.CopyTo(request.CatalogUnits.AsSpan());
            result.Size = (uint)Marshal.SizeOf<CatalogEvalResult>();
            int status;
            try
            {
                status = evalCatalog(catalogHandle, workspace, ref request, ref MemoryMarshal.GetReference(panels), count, ref result);
            }
            finally
            {
                registration.Dispose();
                activeToken = default;
                GC.KeepAlive(this);
            }
            fault?.Throw();
            if (status == StatusCancelled) token.ThrowIfCancellationRequested();
            token.ThrowIfCancellationRequested();
            if (status == StatusCapacity) return false;
            if (status != 0 || result.Status != 0 || result.Abi != AbiVersion || result.SamplesExecuted < 1)
                throw new InvalidDataException("lastnight.kernel_evaluation_incomplete",
                    new InvalidDataException($"catalog status={status}; result={result.Status}; count={count}"));
            if (result.FastReplayed != 0) Interlocked.Increment(ref fastReplays);
            if (result.CallbackCount != 0) Interlocked.Add(ref inlineBoundaryCallbacks, (long)result.CallbackCount);
            return true;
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

    internal void ClearCaches(){lock(gate){statMemo.Clear();statMemo.TrimExcess();damageMemo.Clear();damageMemo.TrimExcess();fault=null;if(prefix!=0){destroyPrefix(prefix);prefix=0;}if(workspace!=0){destroyWorkspace!(workspace);workspace=0;}}}

    public void Dispose()
    {
        lock (gate)
        {
            if (disposed) return; disposed = true;
            statMemo.Clear(); damageMemo.Clear();
            if (prefix != 0) { destroyPrefix(prefix); prefix = 0; }
            if (workspace != 0) { destroyWorkspace!(workspace); workspace = 0; }
            if (localCancelFlag != 0) { Marshal.FreeHGlobal(localCancelFlag); localCancelFlag = 0; }
            NativeLibrary.Free(library);
        }
    }
}
