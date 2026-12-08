using System.Runtime.InteropServices;

namespace Dustweave.LastNight;

// Owned binding to native/bd2arena-core/include/bd2arena_core.h ABI 32.
// These are input records only; no game/client assembly is loaded here.
internal static class LastNightScenarioAbi
{
    internal const uint Version = 32;
    [StructLayout(LayoutKind.Sequential)] internal struct Effect
    {
        public double Value, Magic;
        public int Id, Opcode, Subtype, Stat, Owner, Apply, CountType, BuffType, Maker,
            Turns, Overlap, Maximum, Reduce, Order, Condition, Linked, Auxiliary, Continuation;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public int[] Groups;
        public int GroupCount;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Condition
    {
        public int Id, Logic, BuffId, Overlap, BuffMore, BuffLess, DebuffMore, DebuffLess,
            ChainMore, ChainLess, ChainMultiple, MainTarget, SubTarget;
        public uint AttackMask, ElementMask;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 16)] public int[] Groups;
        public int GroupCount;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Immunity { public int Group, Opcode, Subtype, BuffGroup; }
    [StructLayout(LayoutKind.Sequential)] internal struct Costume
    {
        public int Owner, Action, Id, AttackType, AttackMove, Target, MainTarget, MainTargetValue,
            Range, RangeCount, Repeat, Sp, Cooldown, EffectOffset, EffectCount;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Unit
    {
        public uint Size;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 9)] public double[] Panel;
        public long Health;
        public int Side, Grid, Sequence, Character, Unique, Type, Element, SummonCaster, Chain,
            AttackType, AttackMove, Target, MainTarget, MainTargetValue, Range, RangeCount,
            SpGain, KnockbackSubtype, KnockbackStat, KnockbackTurns;
        public double KnockbackValue, KnockbackMagic;
        public nint Ordinary;
        public int OrdinaryCount, OrdinaryAvailable;
        public nint Priority;
        public int PriorityCount;
        public nint Cooldowns;
        public int CooldownCount, CostumeOffset, CostumeCount, Tie, ImmuneGroup, CurrentCostume;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Input
    {
        public uint Size, Abi;
        public int Width, Height;
        public uint Disabled;
        public int FirstSide, InitialTurn, EndTurn, ChainMaximum;
        public double ChainDamage;
        public int SpMaximum;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 2)] public int[] Sp;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 2)] public int[] PendingSp;
        [MarshalAs(UnmanagedType.ByValArray, SizeConst = 2)] public int[] TurnSp;
        public ulong Seed;
        public nint Units; public int UnitCount;
        public nint Summons; public int SummonCount;
        public nint Costumes; public int CostumeCount;
        public nint Effects; public int EffectCount;
        public nint Conditions; public int ConditionCount;
        public nint Immunities; public int ImmunityCount;
        public nint Opening; public int OpeningCount;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Info
    {
        public uint Size, Abi;
        public int Status, Units, Summons, Costumes, Effects, Conditions, Immunities, Opening;
        public ulong Hash, Bytes;
    }
    internal static int[] Layout => [Marshal.SizeOf<Unit>(), Marshal.SizeOf<Costume>(), Marshal.SizeOf<Effect>(),
        Marshal.SizeOf<Condition>(), Marshal.SizeOf<Immunity>(), Marshal.SizeOf<Input>(), Marshal.SizeOf<Info>()];
}

/// <summary>Owns one immutable native scenario and its library reference.
/// Input buffers exist only during compile; the native compiler copies them.
/// Disposal waits for an in-flight evaluation and cannot unload its callback code.</summary>
internal sealed class LastNightCompiledScenario : IDisposable
{
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate nint Compile(ref LastNightScenarioAbi.Input input, ref LastNightScenarioAbi.Info info);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void Destroy(nint scenario);
    readonly object gate = new();
    readonly nint library;
    readonly Destroy destroy;
    readonly LastNightNativeKernel kernel;
    readonly bool ownsKernel;
    readonly LastNightNativeKernel.ActionRow[] actions;
    nint scenario;
    internal ulong OwnedBytes { get; }

    internal LastNightCompiledScenario(string path, LastNightScenarioData data, LastNightNativeKernel? sharedKernel = null)
    {
        library = sharedKernel?.LibraryHandle ?? NativeLibrary.Load(Path.GetFullPath(path));
        ownsKernel = sharedKernel == null;
        LastNightNativeKernel? ownedKernel = null;
        try
        {
            T Export<T>(string name) where T : Delegate => Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(library, name));
            destroy = Export<Destroy>("bd2_mirror_scenario_destroy");
            var compile = Export<Compile>("bd2_mirror_scenario_compile");
            ownsKernel = sharedKernel == null;
            ownedKernel = sharedKernel ?? new LastNightNativeKernel(path);
            using var buffers = new Buffers();
            var input = new LastNightScenarioAbi.Input
            {
                Size = (uint)Marshal.SizeOf<LastNightScenarioAbi.Input>(), Abi = LastNightScenarioAbi.Version,
                Width = 5, Height = 5, FirstSide = 0, InitialTurn = 1, EndTurn = 2,
                ChainMaximum = int.MaxValue, ChainDamage = data.ChainDamage, SpMaximum = 20,
                Sp = [0, 0], PendingSp = [0, 0], TurnSp = [0, 0],
                Units = buffers.Put(data.Units), UnitCount = data.Units.Length,
                Costumes = buffers.Put(data.Costumes), CostumeCount = data.Costumes.Length,
                Effects = buffers.Put(data.Effects), EffectCount = data.Effects.Length,
                Conditions = buffers.Put(data.Conditions), ConditionCount = data.Conditions.Length,
                Immunities = buffers.Put(data.Immunities), ImmunityCount = data.Immunities.Length
            };
            var info = new LastNightScenarioAbi.Info { Size = (uint)Marshal.SizeOf<LastNightScenarioAbi.Info>() };
            scenario = compile(ref input, ref info);
            if (scenario == 0 || info.Status != 0 || info.Abi != LastNightScenarioAbi.Version ||
                info.Units != data.Units.Length || info.Effects != data.Effects.Length)
                throw new InvalidDataException("lastnight.scenario_compile_failed:" + info.Status);
            kernel = ownedKernel;
            actions = data.Actions.ToArray();
            OwnedBytes = info.Bytes;
        }
        catch
        {
            if (scenario != 0) { destroy!(scenario); scenario = 0; }
            if (ownsKernel) { ownedKernel?.Dispose(); NativeLibrary.Free(library); } throw;
        }
    }

    internal LastNightNativeResult Run(ulong seed, double cheering, double minimumDamage, CancellationToken token = default)
    {
        lock (gate)
        {
            ObjectDisposedException.ThrowIf(scenario == 0, this);
            return kernel.Run(scenario, actions, 0, seed, cheering, minimumDamage, token);
        }
    }

    // The scenario-cache lease owns lifetime. Each parallel worker supplies
    // its own callback kernel; candidate panels modify only its fresh runtime.
    internal LastNightNativeResult RunLeased(LastNightNativeKernel worker,double[] panels,ulong seed,double cheering,double minimumDamage,CancellationToken token,int sampleIndex)
        =>worker.Run(scenario,actions,0,seed,cheering,minimumDamage,token,panels,sampleIndex);

    public void Dispose()
    {
        lock (gate)
        {
            if (scenario == 0) return;
            destroy(scenario); scenario = 0; if (ownsKernel) { kernel.Dispose(); NativeLibrary.Free(library); }
        }
    }

    sealed class Buffers : IDisposable
    {
        readonly List<nint> allocated = [];
        internal nint Put<T>(T[] rows) where T : struct
        {
            if (rows.Length == 0) return 0;
            int size = Marshal.SizeOf<T>();
            nint pointer = Marshal.AllocHGlobal(checked(size * rows.Length)); allocated.Add(pointer);
            for (int i = 0; i < rows.Length; i++) Marshal.StructureToPtr(rows[i], pointer + checked(i * size), false);
            return pointer;
        }
        public void Dispose() { foreach (nint pointer in allocated) Marshal.FreeHGlobal(pointer); }
    }
}

/// <summary>One compiled account-wide Last Night catalog owning every costume's
/// skill graph, battle stat limits and precomputed RNG sample roll table.</summary>
internal sealed class LastNightNativeCatalog : IDisposable
{
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    delegate nint CompileCatalog(ref LastNightScenarioAbi.Input input, ref LastNightNativeKernel.Rules rules,
        [In] ulong[] seeds, int sampleCount, ref LastNightScenarioAbi.Info info);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    delegate void DestroyCatalog(nint catalog);

    readonly object gate = new();
    readonly nint library;
    readonly DestroyCatalog destroy;
    nint handle;
    internal nint Handle => handle;

    internal static LastNightNativeCatalog? TryCreate(string path, LastNightScenarioData data,
        LastNightStatLimits limits, double minimumDamage, ulong[] seeds)
    {
        nint lib = NativeLibrary.Load(Path.GetFullPath(path));
        nint cat = 0;
        DestroyCatalog? destroyFn = null;
        try
        {
            if (!NativeLibrary.TryGetExport(lib, "bd2_last_night_catalog_compile", out nint compilePtr) ||
                !NativeLibrary.TryGetExport(lib, "bd2_last_night_catalog_destroy", out nint destroyPtr))
            {
                NativeLibrary.Free(lib);
                return null;
            }
            var compile = Marshal.GetDelegateForFunctionPointer<CompileCatalog>(compilePtr);
            destroyFn = Marshal.GetDelegateForFunctionPointer<DestroyCatalog>(destroyPtr);
            var allocated = new List<nint>();
            nint Put<T>(T[] rows) where T : struct
            {
                if (rows.Length == 0) return 0;
                int size = Marshal.SizeOf<T>();
                nint ptr = Marshal.AllocHGlobal(checked(size * rows.Length)); allocated.Add(ptr);
                for (int i = 0; i < rows.Length; i++) Marshal.StructureToPtr(rows[i], ptr + checked(i * size), false);
                return ptr;
            }
            try
            {
                var input = new LastNightScenarioAbi.Input
                {
                    Size = (uint)Marshal.SizeOf<LastNightScenarioAbi.Input>(), Abi = LastNightScenarioAbi.Version,
                    Width = 5, Height = 5, FirstSide = 0, InitialTurn = 1, EndTurn = 2,
                    ChainMaximum = int.MaxValue, ChainDamage = data.ChainDamage, SpMaximum = 20,
                    Sp = [0, 0], PendingSp = [0, 0], TurnSp = [0, 0],
                    Units = Put(data.Units), UnitCount = data.Units.Length,
                    Costumes = Put(data.Costumes), CostumeCount = data.Costumes.Length,
                    Effects = Put(data.Effects), EffectCount = data.Effects.Length,
                    Conditions = Put(data.Conditions), ConditionCount = data.Conditions.Length,
                    Immunities = Put(data.Immunities), ImmunityCount = data.Immunities.Length
                };
                var rules = new LastNightNativeKernel.Rules
                {
                    Size = (uint)Marshal.SizeOf<LastNightNativeKernel.Rules>(),
                    AtkMin = limits.AttackMin, AtkMax = limits.AttackMax,
                    DefMin = limits.DefenseMin, DefMax = limits.DefenseMax,
                    CriMin = limits.CriticalMin, CriMax = limits.CriticalMax,
                    CriDMin = limits.CriticalDamageMin, CriDMax = limits.CriticalDamageMax,
                    CriOverflow = limits.CriticalOverflow, MinDamage = minimumDamage
                };
                var info = new LastNightScenarioAbi.Info { Size = (uint)Marshal.SizeOf<LastNightScenarioAbi.Info>() };
                cat = compile(ref input, ref rules, seeds, seeds.Length, ref info);
                if (cat == 0 || info.Status != 0 || info.Abi != LastNightScenarioAbi.Version ||
                    info.Units != data.Units.Length || info.Effects != data.Effects.Length)
                    throw new InvalidDataException("lastnight.catalog_compile_failed:" + info.Status);
                return new LastNightNativeCatalog(lib, destroyFn, cat);
            }
            finally { foreach (nint ptr in allocated) Marshal.FreeHGlobal(ptr); }
        }
        catch
        {
            if (cat != 0 && destroyFn != null) destroyFn(cat);
            NativeLibrary.Free(lib);
            throw;
        }
    }

    LastNightNativeCatalog(nint library, DestroyCatalog destroy, nint handle)
    {
        this.library = library;
        this.destroy = destroy;
        this.handle = handle;
    }

    public void Dispose()
    {
        lock (gate)
        {
            if (handle == 0) return;
            destroy(handle);
            handle = 0;
            NativeLibrary.Free(library);
        }
    }
}

internal sealed record LastNightScenarioData(LastNightScenarioAbi.Unit[] Units, LastNightScenarioAbi.Costume[] Costumes,
    LastNightScenarioAbi.Effect[] Effects, LastNightScenarioAbi.Condition[] Conditions, LastNightScenarioAbi.Immunity[] Immunities,
    LastNightNativeKernel.ActionRow[] Actions, double ChainDamage);
