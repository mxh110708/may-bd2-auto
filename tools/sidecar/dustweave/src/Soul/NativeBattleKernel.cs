using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json.Nodes;
namespace Dustweave.Soul;

// Independent .NET table/board compiler for the calibrated C++ combat kernel.
// Offline only: no game connection, commands, account data or Python runtime.
internal sealed unsafe class NativeBattleKernel : IDisposable
{
    [InlineArray(4)] internal struct I4 { int value; }
    [InlineArray(9)] internal struct I9 { int value; }
    [InlineArray(20)] internal struct I20 { int value; }
    [InlineArray(2)] internal struct I2 { int value; }
    [StructLayout(LayoutKind.Sequential)] internal struct Config { public int Id, Type, Group, Count, Ratio, ResultType, Trigger, Reserved; }
    [StructLayout(LayoutKind.Sequential)] internal struct Effect { public int Group, Id, Count, SubType, Tag, Target, Type, Value, Value2, Reserved; }
    [StructLayout(LayoutKind.Sequential)] internal struct Trigger { public int Id, Timing, Logic, Count; public I2 Types, Values1, Values2; }
    [StructLayout(LayoutKind.Sequential)] internal struct TablesInput {
        public float Stamina, Recovery, FatigueStart, FatigueInterval; public int FatigueDamage; public float FatigueGrowth;
        public int ConfigCount, EffectCount, TriggerCount, Reserved; public Config* Configs; public Effect* Effects; public Trigger* Triggers;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Synergy { public int Type, Target, Notify, Reserved; }
    [StructLayout(LayoutKind.Sequential)] internal struct Reverse { public int Source, Type; }
    [InlineArray(20)] internal struct S20 { Synergy value; }
    [InlineArray(20)] internal struct R20 { Reverse value; }
    [StructLayout(LayoutKind.Sequential)] internal struct Item {
        public int Type, Inventory, Id, Position, ConfigCount; public I4 Configs;
        public int TagCount; public I20 Tags; public int CellCount; public I9 Cells;
        public int Minimum, Maximum, DamageType; public float HitRate, CritChance, CritMultiplier, Cooldown, Stamina;
        public int FloorCount; public I9 Floors; public int EquipmentCount; public I4 Equipment;
        public int SynergyCount; public S20 Synergies; public int ReverseCount; public R20 Reverses;
        public int Target, FloorUnitCount; public I9 FloorUnits; public I4 Reserved;
    }
    [InlineArray(128)] internal struct Item128 { Item value; }
    [StructLayout(LayoutKind.Sequential)] internal struct Team { public int Count, Reserved1, Reserved2, Reserved3; public Item128 Items; }
    [StructLayout(LayoutKind.Sequential)] internal struct Battle { public int BlueHp, RedHp; public float MaxSeconds; public int Reserved; public Team Blue, Red; }
    [StructLayout(LayoutKind.Sequential)] internal struct SideResult {
        public int Hp, MaxHp, Guard; public float Stamina; public int Attacks, Hits; public long Damage; public int StaminaMisses, Reserved;
    }
    [StructLayout(LayoutKind.Sequential)] internal struct Result {
        public int Status, Winner; public float Seconds; public int Reserved; public ulong RngDraws; public SideResult Blue, Red;
    }
    internal readonly record struct CombatHashKey(ulong A, ulong B, ulong C, ulong D, int SeedTag);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int Abi();
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate nint Create(TablesInput* tables);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate void Destroy(nint context);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] delegate int Simulate(nint context, Battle* battle, int* seeds, int count, Result* output);

    sealed class SharedNativeHandle
    {
        internal readonly nint Library;
        internal readonly nint Context;
        internal readonly Destroy Destroy;
        internal readonly Simulate Simulate;
        internal readonly SoulTableCatalog Catalog;
        internal readonly string KernelSha256;
        internal readonly string TableSha256;
        int refCount = 1;

        internal SharedNativeHandle(string root, string dll)
        {
            Catalog = SoulTableCatalog.Get(root);
            TableSha256 = Catalog.TableSha256;
            string fullDll = Path.GetFullPath(dll);
            Library = NativeLibrary.Load(fullDll);
            T Get<T>(string name) where T : Delegate => Marshal.GetDelegateForFunctionPointer<T>(NativeLibrary.GetExport(Library, name));
            try
            {
                Destroy = Get<Destroy>("bd2_ib_context_destroy");
                Simulate = Get<Simulate>("bd2_ib_simulate_batch");
                if (Get<Abi>("bd2_ib_native_abi_version")() != 1) throw new InvalidDataException("Unexpected native ABI");
                fixed (Config* cp = Catalog.Configs)
                fixed (Effect* ep = Catalog.Effects)
                fixed (Trigger* tp = Catalog.Triggers)
                {
                    var input = new TablesInput
                    {
                        Stamina = Catalog.DefaultStamina,
                        Recovery = Catalog.DefaultStaminaRecovery,
                        FatigueStart = Catalog.FatigueStart,
                        FatigueInterval = Catalog.FatigueInterval,
                        FatigueDamage = Catalog.FatigueDamage,
                        FatigueGrowth = Catalog.FatigueGrowth,
                        ConfigCount = Catalog.Configs.Length,
                        EffectCount = Catalog.Effects.Length,
                        TriggerCount = Catalog.Triggers.Length,
                        Configs = cp,
                        Effects = ep,
                        Triggers = tp
                    };
                    Context = Get<Create>("bd2_ib_context_create")(&input);
                    if (Context == 0) throw new InvalidDataException("Native table context rejected");
                }
                KernelSha256 = Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(fullDll)));
            }
            catch
            {
                NativeLibrary.Free(Library);
                throw;
            }
        }

        internal SharedNativeHandle Retain()
        {
            if (Interlocked.Increment(ref refCount) <= 1)
                throw new ObjectDisposedException(nameof(NativeBattleKernel));
            return this;
        }

        internal void Release()
        {
            if (Interlocked.Decrement(ref refCount) == 0)
            {
                Destroy(Context);
                NativeLibrary.Free(Library);
            }
        }
    }

    sealed class CompileScratch
    {
        internal const int MaxSocketsPerUnit = 8;
        internal readonly int[] NodeType = new int[128];
        internal readonly int[] SortPos = new int[128];
        internal readonly SoulTableCatalog.ItemMeta[] ItemMetas = new SoulTableCatalog.ItemMeta[128];
        internal readonly SoulTableCatalog.GroundMeta?[] GroundMetas = new SoulTableCatalog.GroundMeta?[128];
        internal readonly SoulTableCatalog.UnitLevelMeta?[] UnitMetas = new SoulTableCatalog.UnitLevelMeta?[128];
        internal readonly SoulTableCatalog.EquipLevelMeta?[] EquipMetas = new SoulTableCatalog.EquipLevelMeta?[128];
        internal readonly int[]?[] ConfigIds = new int[]?[128];

        internal readonly int[] FloorGrid = new int[49];
        internal readonly int[] UnitGrid = new int[49];
        internal readonly ulong[] CellMask = new ulong[128];
        internal readonly byte[] CellCount = new byte[128];
        internal readonly int[] Cells = new int[128 * 9];

        internal readonly byte[] FloorCount = new byte[128];
        internal readonly int[] Floors = new int[128 * 9];
        internal readonly byte[] FloorUnitCount = new byte[128];
        internal readonly int[] FloorUnits = new int[128 * 9];

        internal readonly byte[] EquipCount = new byte[128];
        internal readonly int[] Equipment = new int[128 * 4];
        internal readonly int[] EquipTarget = new int[128];

        internal readonly byte[] UnitSocketCount = new byte[128];
        internal readonly int[] UnitSocketPos = new int[128 * MaxSocketsPerUnit];
        internal readonly byte[] UnitSocketUsedMask = new byte[128];

        internal readonly int[] Order = new int[128];
        internal readonly int[] SortedIndexOfOrig = new int[128];

        internal readonly int[] ChosenSlot = new int[128];
        internal readonly int[] ChosenOrder = new int[20];
        internal readonly int[] ChosenType = new int[20];
        internal readonly int[] ChosenDx = new int[20];
        internal readonly int[] ChosenDy = new int[20];

        internal readonly byte[] ReverseCount = new byte[128];
        internal readonly Reverse[] Reverses = new Reverse[128 * 20];

        internal readonly byte[] HashBuffer = new byte[sizeof(int) + 128 * sizeof(Item)];
    }

    readonly SharedNativeHandle handle;
    readonly CompileScratch scratch = new();
    internal SoulTableCatalog Catalog => handle.Catalog;
    internal string KernelSha256 => handle.KernelSha256;
    internal string TableSha256 => handle.TableSha256;
    bool disposed;

    static int N(JsonNode? row, string key, int fallback = 0) => row?[key] is { } n ? int.Parse(n.ToString()) : fallback;

    static int Copy(Span<int> target, int[] values)
    {
        if (values.Length > target.Length) throw new InvalidDataException("Native board capacity exceeded");
        values.CopyTo(target);
        return values.Length;
    }

    internal NativeBattleKernel(string root, string dll)
    {
        handle = new SharedNativeHandle(root, dll);
    }

    NativeBattleKernel(SharedNativeHandle shared)
    {
        handle = shared.Retain();
    }

    internal NativeBattleKernel CreateSharedView()
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        return new NativeBattleKernel(handle);
    }

    internal byte[] Compile(JsonNode input)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        var stage = handle.Catalog.Stages[(N(input["stage"], "groupId", N(input, "stageGroupId", 1)), N(input["stage"], "id", N(input, "stageId", 1)))];
        var bytes = new byte[sizeof(Battle)];
        fixed (byte* p = bytes)
        {
            var b = (Battle*)p;
            b->BlueHp = N(input["blue"], "hp", stage.HealthPoint);
            b->RedHp = N(input["red"], "hp", stage.EnemyHp);
            b->MaxSeconds = input["maxSeconds"]?.GetValue<float>() ?? 600;
            CompileTeam(Placements(input["blue"], handle.Catalog.StartDeckId), ref b->Blue);
            CompileTeam(Placements(input["red"], stage.EnemyDeckId), ref b->Red);
        }
        return bytes;
    }

    internal byte[] CompileStageTemplate(int groupId, int stageId)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        var stage = handle.Catalog.Stages[(groupId, stageId)];
        var bytes = new byte[sizeof(Battle)];
        fixed (byte* p = bytes)
        {
            var b = (Battle*)p;
            b->BlueHp = stage.HealthPoint;
            b->RedHp = stage.EnemyHp;
            b->MaxSeconds = 600;
            CompileTeam(DeckPlacements(stage.EnemyDeckId), ref b->Red);
        }
        return bytes;
    }

    internal CancellationToken Cancellation { get; set; }
    internal int BatchLimit { get; set; }

    internal Result[] Run(byte[] battle, int[] seeds)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        if (battle.Length != sizeof(Battle) || seeds.Length == 0) throw new InvalidDataException("Invalid batch");
        var result = new Result[seeds.Length];
        fixed (byte* b = battle)
        fixed (int* s = seeds)
        fixed (Result* r = result)
        {
            int batch = BatchLimit > 0 ? BatchLimit : seeds.Length;
            for (int offset = 0; offset < seeds.Length; offset += batch)
            {
                Cancellation.ThrowIfCancellationRequested();
                int code = handle.Simulate(handle.Context, (Battle*)b, s + offset, Math.Min(batch, seeds.Length - offset), r + offset);
                if (code != 0) throw new InvalidOperationException("Native batch failed: " + code);
            }
        }
        Cancellation.ThrowIfCancellationRequested();
        for (int i = 0; i < result.Length; i++)
            if (result[i].Status != 0) throw new InvalidOperationException("Native batch failed");
        return result;
    }

    // For one fixed opponent and seed set only. Keep resolved actor order,
    // effects, sockets and graph edges; erase diagnostic IDs/coordinates.
    internal CombatHashKey ComputeCombatHashKey(byte[] battle, int seedTag)
    {
        if (battle.Length != sizeof(Battle)) throw new InvalidDataException("Invalid battle template");
        int byteLen = FillCombatHashBuffer(battle);
        Span<byte> digest = stackalloc byte[32];
        SHA256.HashData(scratch.HashBuffer.AsSpan(0, byteLen), digest);
        return new CombatHashKey(
            MemoryMarshal.Read<ulong>(digest),
            MemoryMarshal.Read<ulong>(digest[8..]),
            MemoryMarshal.Read<ulong>(digest[16..]),
            MemoryMarshal.Read<ulong>(digest[24..]),
            seedTag);
    }

    internal string CombatKey(byte[] battle)
    {
        if (battle.Length != sizeof(Battle)) throw new InvalidDataException("Invalid battle template");
        int byteLen = FillCombatHashBuffer(battle);
        Span<byte> digest = stackalloc byte[32];
        SHA256.HashData(scratch.HashBuffer.AsSpan(0, byteLen), digest);
        return Convert.ToHexString(digest);
    }

    int FillCombatHashBuffer(byte[] battle)
    {
        fixed (byte* p = battle)
        fixed (byte* dst = scratch.HashBuffer)
        {
            var blue = &((Battle*)p)->Blue;
            int count = blue->Count;
            *(int*)dst = count;
            var outItems = (Item*)(dst + sizeof(int));
            for (int n = 0; n < count; n++)
            {
                Item item = blue->Items[n];
                item.Inventory = item.Id = item.Position = item.CellCount = 0;
                item.Cells = default;
                outItems[n] = item;
            }
            return sizeof(int) + count * sizeof(Item);
        }
    }

    internal byte[] CompileBlue(byte[] template, IReadOnlyList<Placement> placements)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        if (template.Length != sizeof(Battle)) throw new InvalidDataException("Invalid battle template");
        var bytes = (byte[])template.Clone();
        RebuildBlue(bytes, placements);
        return bytes;
    }

    // A planner owns this workspace exclusively. Native simulation reads it
    // without retaining or changing it; every rebuild clears the entire active side.
    internal void RebuildBlue(byte[] workspace, IReadOnlyList<Placement> placements)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        if (workspace.Length != sizeof(Battle)) throw new InvalidDataException("Invalid battle workspace");
        fixed (byte* p = workspace)
        {
            var b = (Battle*)p;
            int prev = b->Blue.Count;
            if (prev > 0)
            {
                int clearCount = Math.Min(prev, 128);
                Unsafe.InitBlockUnaligned(ref Unsafe.As<Item, byte>(ref b->Blue.Items[0]), 0, (uint)(clearCount * sizeof(Item)));
            }
            b->Blue.Count = 0;
            b->Blue.Reserved1 = b->Blue.Reserved2 = b->Blue.Reserved3 = 0;
            CompileTeam(placements, ref b->Blue);
        }
    }

    internal static JsonObject Describe(Result result, int seed)
    {
        JsonObject Side(SideResult s) => new() { ["hp"] = s.Hp, ["maxHp"] = s.MaxHp, ["energyGuard"] = s.Guard, ["stamina"] = s.Stamina, ["attacks"] = s.Attacks, ["hits"] = s.Hits, ["damage"] = s.Damage, ["staminaMisses"] = s.StaminaMisses };
        return new() { ["seed"] = seed, ["winner"] = result.Winner == 1 ? "BLUE" : result.Winner == 2 ? "RED" : "TIMEOUT", ["seconds"] = result.Seconds, ["rngDrawCount"] = result.RngDraws, ["blue"] = Side(result.Blue), ["red"] = Side(result.Red) };
    }

    public void Dispose()
    {
        if (disposed) return;
        disposed = true;
        handle.Release();
    }

    internal record Placement(int Inventory, int Id, int Position, int Rotation, int Level, int Target = -1, int Socket = -1);

    [MethodImpl(MethodImplOptions.AggressiveInlining)]
    static (int, int) Rotate(int x, int y, int rotation) => (rotation % 4) switch { 1 => (-y, x), 2 => (-x, -y), 3 => (y, -x), _ => (x, y) };

    List<Placement> DeckPlacements(int deckId)
    {
        var deck = handle.Catalog.Decks[deckId];
        var ids = deck.UseItemId;
        var positions = deck.InvenPosition;
        var rotations = deck.ItemRotate;
        if (ids.Length != positions.Length) throw new InvalidDataException("Invalid table deck");
        var list = new List<Placement>(ids.Length);
        for (int n = 0; n < ids.Length; n++)
            list.Add(new Placement(n + 1, ids[n], positions[n], n < rotations.Length ? rotations[n] : 0, 0));
        return list;
    }

    List<Placement> Placements(JsonNode? spec, int fallback)
    {
        if (spec?["items"] is JsonArray array)
        {
            var list = new List<Placement>(array.Count);
            for (int n = 0; n < array.Count; n++)
            {
                var r = array[n];
                int target = N(r, "targetUnitInventoryIndex", -1), socket = N(r, "targetSlotIndex", -1);
                if ((target >= 0) != (socket >= 0)) throw new InvalidDataException("Incomplete equipment binding");
                int pos = target >= 0 ? -1 : N(r, "position", -1);
                if (target < 0 && (pos < 0 || pos >= 49)) throw new InvalidDataException("Board position out of range");
                list.Add(new Placement(N(r, "inventoryIndex", n + 1), N(r, "itemId"), pos, ((N(r, "rotation") % 4) + 4) % 4, N(r, "level"), target, socket));
            }
            return list;
        }
        return DeckPlacements(N(spec, "deckId", fallback));
    }

    void CompileTeam(IReadOnlyList<Placement> placements, ref Team target)
    {
        int count = placements.Count;
        if (count > 128) throw new InvalidDataException("Team exceeds native capacity");
        if (count == 0) { target.Count = 0; return; }

        var cat = handle.Catalog;
        var sc = scratch;

        // 1. Validate unique inventory indices and resolve static metadata.
        for (int i = 0; i < count; i++)
        {
            var p = placements[i];
            int inv = p.Inventory;
            for (int j = 0; j < i; j++)
                if (placements[j].Inventory == inv) throw new InvalidDataException("Duplicate inventory identity");

            var meta = cat.Items[p.Id];
            int type = meta.Type;
            sc.ItemMetas[i] = meta;
            sc.NodeType[i] = type;
            sc.SortPos[i] = p.Position;
            sc.CellMask[i] = 0;
            sc.CellCount[i] = 0;
            sc.FloorCount[i] = 0;
            sc.FloorUnitCount[i] = 0;
            sc.EquipCount[i] = 0;
            sc.EquipTarget[i] = -1;
            sc.UnitSocketCount[i] = 0;
            sc.UnitSocketUsedMask[i] = 0;
            sc.ReverseCount[i] = 0;

            if (type == 0)
            {
                var g = cat.Grounds[p.Id];
                sc.GroundMetas[i] = g;
                sc.UnitMetas[i] = null;
                sc.EquipMetas[i] = null;
                sc.ConfigIds[i] = g.Effects;
            }
            else if (type == 1)
            {
                var u = cat.Units[(p.Id, p.Level + 1)];
                sc.GroundMetas[i] = null;
                sc.UnitMetas[i] = u;
                sc.EquipMetas[i] = null;
                sc.ConfigIds[i] = u.Effects;
            }
            else if (type == 2)
            {
                var e = cat.Equips[(p.Id, p.Level + 1)];
                sc.GroundMetas[i] = null;
                sc.UnitMetas[i] = null;
                sc.EquipMetas[i] = e;
                sc.ConfigIds[i] = null;
            }
            else
            {
                throw new InvalidDataException("Unknown item type");
            }
        }

        // 2. Place floors first, then units, preserving exact input order within each type.
        Array.Fill(sc.FloorGrid, -1);
        Array.Fill(sc.UnitGrid, -1);

        for (int passType = 0; passType <= 1; passType++)
        {
            var grid = passType == 0 ? sc.FloorGrid : sc.UnitGrid;
            for (int i = 0; i < count; i++)
            {
                if (sc.NodeType[i] != passType) continue;
                var p = placements[i];
                var meta = sc.ItemMetas[i];
                var xs = meta.SlotX;
                var ys = meta.SlotY;
                if (xs.Length != ys.Length) throw new InvalidDataException("Invalid item shape");
                if (xs.Length > 9) throw new InvalidDataException("Native board capacity exceeded");

                int px = p.Position % 7, py = p.Position / 7;
                int cellBase = i * 9;
                ulong mask = 0;
                for (int n = 0; n < xs.Length; n++)
                {
                    var (dx, dy) = Rotate(xs[n], ys[n], p.Rotation);
                    int cx = px + dx, cy = py + dy;
                    if ((uint)cx >= 7u || (uint)cy >= 7u) throw new InvalidDataException("Overlapping or out-of-board item");
                    int cellIdx = cy * 7 + cx;
                    if (grid[cellIdx] >= 0) throw new InvalidDataException("Overlapping or out-of-board item");
                    grid[cellIdx] = i;
                    sc.Cells[cellBase + n] = cellIdx;
                    mask |= 1UL << cellIdx;

                    if (passType == 1)
                    {
                        int floorOrig = sc.FloorGrid[cellIdx];
                        if (floorOrig < 0) throw new InvalidDataException("Unsupported unit");
                        int fBase = i * 9;
                        byte fCnt = sc.FloorCount[i];
                        bool seenF = false;
                        for (int k = 0; k < fCnt; k++) if (sc.Floors[fBase + k] == floorOrig) { seenF = true; break; }
                        if (!seenF)
                        {
                            if (fCnt >= 9) throw new InvalidDataException("Native board capacity exceeded");
                            sc.Floors[fBase + fCnt] = floorOrig;
                            sc.FloorCount[i] = (byte)(fCnt + 1);
                        }

                        int fuBase = floorOrig * 9;
                        byte fuCnt = sc.FloorUnitCount[floorOrig];
                        bool seenU = false;
                        for (int k = 0; k < fuCnt; k++) if (sc.FloorUnits[fuBase + k] == i) { seenU = true; break; }
                        if (!seenU)
                        {
                            if (fuCnt >= 9) throw new InvalidDataException("Native board capacity exceeded");
                            sc.FloorUnits[fuBase + fuCnt] = i;
                            sc.FloorUnitCount[floorOrig] = (byte)(fuCnt + 1);
                        }
                    }
                }
                sc.CellCount[i] = (byte)xs.Length;
                sc.CellMask[i] = mask;
            }
        }

        // 3. Compute unit socket coordinates.
        for (int i = 0; i < count; i++)
        {
            if (sc.NodeType[i] != 1) continue;
            var p = placements[i];
            var u = sc.UnitMetas[i]!;
            var sxs = u.SocketX;
            var sys = u.SocketY;
            if (sxs.Length > CompileScratch.MaxSocketsPerUnit) throw new InvalidDataException("Socket capacity exceeded");
            int sBase = i * CompileScratch.MaxSocketsPerUnit;
            int px = p.Position % 7, py = p.Position / 7;
            for (int n = 0; n < sxs.Length; n++)
            {
                var (dx, dy) = Rotate(sxs[n], sys[n], p.Rotation);
                sc.UnitSocketPos[sBase + n] = (py + dy) * 7 + px + dx;
            }
            sc.UnitSocketCount[i] = (byte)sxs.Length;
        }

        // 4. Bind equipment items to unit sockets.
        for (int i = 0; i < count; i++)
        {
            if (sc.NodeType[i] != 2) continue;
            var p = placements[i];
            int unitOrig = -1, slot = -1;
            if (p.Target >= 0)
            {
                for (int u = 0; u < count; u++)
                {
                    if (sc.NodeType[u] == 1 && placements[u].Inventory == p.Target) { unitOrig = u; break; }
                }
                if (unitOrig < 0 || (uint)p.Socket >= (uint)sc.UnitSocketCount[unitOrig])
                    throw new InvalidDataException("Unknown equipment owner or socket");
                slot = p.Socket;
            }
            else
            {
                int matches = 0;
                for (int u = 0; u < count; u++)
                {
                    if (sc.NodeType[u] != 1) continue;
                    int sBase = u * CompileScratch.MaxSocketsPerUnit;
                    byte sCnt = sc.UnitSocketCount[u];
                    for (int s = 0; s < sCnt; s++)
                    {
                        if (sc.UnitSocketPos[sBase + s] == p.Position)
                        {
                            unitOrig = u;
                            slot = s;
                            matches++;
                        }
                    }
                }
                if (matches != 1) throw new InvalidDataException("Ambiguous native equipment position");
            }

            byte bit = (byte)(1 << slot);
            if ((sc.UnitSocketUsedMask[unitOrig] & bit) != 0)
                throw new InvalidDataException("Equipment socket occupied");
            sc.UnitSocketUsedMask[unitOrig] |= bit;

            byte eCnt = sc.EquipCount[unitOrig];
            if (eCnt >= 4) throw new InvalidDataException("Native board capacity exceeded");
            sc.Equipment[unitOrig * 4 + eCnt] = i;
            sc.EquipCount[unitOrig] = (byte)(eCnt + 1);

            sc.EquipTarget[i] = unitOrig;
            sc.SortPos[i] = sc.UnitSocketPos[unitOrig * CompileScratch.MaxSocketsPerUnit + slot];
            var em = sc.EquipMetas[i]!;
            bool tagMatch = SoulTableCatalog.ItemHasTag(sc.ItemMetas[unitOrig], em.TargetTagId, em.TargetTagBit, em.TargetTagKnown);
            sc.ConfigIds[i] = tagMatch ? em.MatchEffects : em.DefaultEffects;
        }

        // 5. Stable sort nodes by (Type, SortPos) matching LINQ OrderBy(Type).ThenBy(SortPosition).
        for (int i = 0; i < count; i++) sc.Order[i] = i;
        for (int i = 1; i < count; i++)
        {
            int cur = sc.Order[i];
            int curType = sc.NodeType[cur];
            int curPos = sc.SortPos[cur];
            int j = i - 1;
            while (j >= 0)
            {
                int prev = sc.Order[j];
                int prevType = sc.NodeType[prev];
                if (prevType < curType || (prevType == curType && sc.SortPos[prev] <= curPos)) break;
                sc.Order[j + 1] = prev;
                j--;
            }
            sc.Order[j + 1] = cur;
        }
        for (int s = 0; s < count; s++) sc.SortedIndexOfOrig[sc.Order[s]] = s;

        // 6. Populate static fields and compute synergies in sorted order.
        target.Count = count;
        for (int s = 0; s < count; s++)
        {
            int orig = sc.Order[s];
            var p = placements[orig];
            var meta = sc.ItemMetas[orig];
            int type = sc.NodeType[orig];

            ref var row = ref target.Items[s];
            row = default;
            row.Type = type;
            row.Inventory = p.Inventory;
            row.Id = p.Id;
            row.Position = p.Position;
            row.Target = -1;
            row.ConfigCount = Copy(row.Configs, sc.ConfigIds[orig]!);
            row.TagCount = Copy(row.Tags, meta.Tags);

            byte cCnt = sc.CellCount[orig];
            row.CellCount = cCnt;
            int cBase = orig * 9;
            for (int k = 0; k < cCnt; k++) row.Cells[k] = sc.Cells[cBase + k];

            if (type == 0)
            {
                byte fuCnt = sc.FloorUnitCount[orig];
                row.FloorUnitCount = fuCnt;
                int fuBase = orig * 9;
                for (int k = 0; k < fuCnt; k++) row.FloorUnits[k] = sc.SortedIndexOfOrig[sc.FloorUnits[fuBase + k]];
            }
            else if (type == 2)
            {
                row.Target = sc.SortedIndexOfOrig[sc.EquipTarget[orig]];
            }
            else
            {
                var u = sc.UnitMetas[orig]!;
                row.Minimum = u.MinDamage;
                row.Maximum = u.MaxDamage;
                row.DamageType = u.DamageType;
                row.HitRate = u.HitRate;
                row.CritMultiplier = 1.5f;
                row.Cooldown = u.Cooldown;
                row.Stamina = u.Stamina;

                byte fCnt = sc.FloorCount[orig];
                row.FloorCount = fCnt;
                int fBase = orig * 9;
                for (int k = 0; k < fCnt; k++) row.Floors[k] = sc.SortedIndexOfOrig[sc.Floors[fBase + k]];

                byte eCnt = sc.EquipCount[orig];
                row.EquipmentCount = eCnt;
                int eBase = orig * 4;
                for (int k = 0; k < eCnt; k++) row.Equipment[k] = sc.SortedIndexOfOrig[sc.Equipment[eBase + k]];

                // Compute unit synergies in exact original order: empty links first, then chosen non-empty links in first-insertion order.
                var syns = u.Synergies;
                int synOut = 0;
                int chosenCount = 0;
                int px = p.Position % 7, py = p.Position / 7;
                ulong selfMask = sc.CellMask[orig];
                for (int n = 0; n < syns.Length; n++)
                {
                    ref readonly var spec = ref syns[n];
                    var (dx, dy) = Rotate(spec.Dx, spec.Dy, p.Rotation);
                    int cx = px + dx, cy = py + dy;
                    if ((uint)cx >= 7u || (uint)cy >= 7u) continue;
                    int cellIdx = cy * 7 + cx;
                    if ((selfMask & (1UL << cellIdx)) != 0) continue;

                    int uAt = sc.UnitGrid[cellIdx];
                    int fAt = sc.FloorGrid[cellIdx];
                    int otherOrig = uAt >= 0 ? uAt : fAt;
                    if (otherOrig < 0) continue;

                    bool matches = spec.IsEmpty
                        ? fAt >= 0 && uAt < 0
                        : SoulTableCatalog.MatchSynergy(spec.Mode, spec.Tags, spec.ReqMask, spec.TagOverflow, sc.ItemMetas[otherOrig]);
                    if (!matches) continue;

                    int otherSorted = sc.SortedIndexOfOrig[otherOrig];
                    if (spec.IsEmpty)
                    {
                        if (synOut >= 20) throw new InvalidDataException("Synergy capacity exceeded");
                        row.Synergies[synOut++] = new Synergy { Type = spec.SlotType, Target = otherSorted, Notify = 0 };
                    }
                    else
                    {
                        int existing = -1;
                        for (int k = 0; k < chosenCount; k++)
                        {
                            if (sc.ChosenOrder[k] == otherSorted) { existing = k; break; }
                        }
                        if (existing < 0)
                        {
                            if (chosenCount >= 20) throw new InvalidDataException("Synergy capacity exceeded");
                            sc.ChosenOrder[chosenCount] = otherSorted;
                            sc.ChosenType[chosenCount] = spec.SlotType;
                            sc.ChosenDx[chosenCount] = dx;
                            sc.ChosenDy[chosenCount] = dy;
                            chosenCount++;
                        }
                        else if (dy < sc.ChosenDy[existing] || (dy == sc.ChosenDy[existing] && dx < sc.ChosenDx[existing]))
                        {
                            sc.ChosenType[existing] = spec.SlotType;
                            sc.ChosenDx[existing] = dx;
                            sc.ChosenDy[existing] = dy;
                        }
                    }
                }

                if (synOut + chosenCount > 20) throw new InvalidDataException("Synergy capacity exceeded");
                for (int k = 0; k < chosenCount; k++)
                    row.Synergies[synOut++] = new Synergy { Type = sc.ChosenType[k], Target = sc.ChosenOrder[k], Notify = 1 };
                row.SynergyCount = synOut;

                for (int k = 0; k < synOut; k++)
                {
                    int targetSorted = row.Synergies[k].Target;
                    if (sc.NodeType[sc.Order[targetSorted]] == 1)
                    {
                        byte rCnt = sc.ReverseCount[targetSorted];
                        if (rCnt >= 20) throw new InvalidDataException("Synergy capacity exceeded");
                        sc.Reverses[targetSorted * 20 + rCnt] = new Reverse { Source = s, Type = row.Synergies[k].Type };
                        sc.ReverseCount[targetSorted] = (byte)(rCnt + 1);
                    }
                }
            }
        }

        // 7. Copy accumulated reverse synergies to each target unit.
        for (int s = 0; s < count; s++)
        {
            byte rCnt = sc.ReverseCount[s];
            if (rCnt == 0) continue;
            ref var row = ref target.Items[s];
            row.ReverseCount = rCnt;
            int rBase = s * 20;
            for (int k = 0; k < rCnt; k++) row.Reverses[k] = sc.Reverses[rBase + k];
        }
    }
}
