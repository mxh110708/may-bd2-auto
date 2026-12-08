using System.Collections.Concurrent;
using System.Numerics;
using System.Text.Json.Nodes;

namespace Dustweave.Soul;

internal sealed class SoulTableCatalog
{
    internal sealed class ItemMeta
    {
        internal int Id;
        internal int Type;
        internal int ItemPrice;
        internal int Refund;
        internal int[] SlotX = [];
        internal int[] SlotY = [];
        internal int[] Tags = [];
        internal ulong TagMask;
        internal bool TagOverflow;
    }

    internal sealed class GroundMeta
    {
        internal int[] Effects = [];
    }

    internal readonly record struct SynergySpec(
        int Dx, int Dy, int SlotType, int Mode, int[] Tags, ulong ReqMask, bool IsEmpty, bool TagOverflow);

    internal sealed class UnitLevelMeta
    {
        internal int[] Effects = [];
        internal int MinDamage;
        internal int MaxDamage;
        internal int DamageType;
        internal float HitRate;
        internal float Cooldown;
        internal float Stamina;
        internal int UpgradePrice;
        internal int[] SocketX = [];
        internal int[] SocketY = [];
        internal SynergySpec[] Synergies = [];
    }

    internal sealed class EquipLevelMeta
    {
        internal int TargetTagId;
        internal ulong TargetTagBit;
        internal bool TargetTagKnown;
        internal int[] MatchEffects = [];
        internal int[] DefaultEffects = [];
        internal int UpgradePrice;
    }

    internal sealed class DeckMeta
    {
        internal int[] UseItemId = [];
        internal int[] InvenPosition = [];
        internal int[] ItemRotate = [];
    }

    internal sealed class StageMeta
    {
        internal int GroupId;
        internal int Id;
        internal int HealthPoint;
        internal int EnemyHp;
        internal int EnemyDeckId;
        internal int EntryGainCredit;
    }

    internal readonly record struct ShapeLink(
        ulong Cell, ulong ReqMask, int Mode, bool IsEmpty, int[] Tags, bool TagOverflow);

    internal sealed class Shape
    {
        internal int Position;
        internal int Rotation;
        internal ulong Mask;
        internal ulong Halo;
        internal ulong NonEmptyLinkMask;
        internal ulong EmptyLinkMask;
        internal bool HasDuplicateEmptyCells;
        internal ShapeLink[] Links = [];
    }

    internal sealed class ShapeSet
    {
        internal required Shape[] All;
        internal required Shape?[] ByPosRot; // [rotation * 49 + position]
        internal required Dictionary<ulong, Shape> ByMask;

        internal Shape? Find(int position, int rotation) =>
            (uint)position < 49u && (uint)rotation < 4u ? ByPosRot[rotation * 49 + position] : null;
    }

    static readonly ConcurrentDictionary<string, SoulTableCatalog> CatalogCache = new(StringComparer.OrdinalIgnoreCase);
    static readonly ConcurrentDictionary<string, (long Ticks, long Length, JsonNode Root)> LibraryCache = new(StringComparer.OrdinalIgnoreCase);

    internal readonly string Root;
    internal readonly string TableSha256;
    internal readonly float DefaultStamina;
    internal readonly float DefaultStaminaRecovery;
    internal readonly float FatigueStart;
    internal readonly float FatigueInterval;
    internal readonly int FatigueDamage;
    internal readonly float FatigueGrowth;
    internal readonly int StartDeckId;

    internal readonly NativeBattleKernel.Config[] Configs;
    internal readonly NativeBattleKernel.Effect[] Effects;
    internal readonly NativeBattleKernel.Trigger[] Triggers;

    internal readonly Dictionary<int, ItemMeta> Items;
    internal readonly Dictionary<int, GroundMeta> Grounds;
    internal readonly Dictionary<(int Id, int Level1), UnitLevelMeta> Units;
    internal readonly Dictionary<(int Id, int Level1), EquipLevelMeta> Equips;
    internal readonly Dictionary<int, DeckMeta> Decks;
    internal readonly Dictionary<(int GroupId, int Id), StageMeta> Stages;
    internal readonly Dictionary<int, int> DungeonGroups;
    internal readonly Dictionary<int, StageMeta[]> StagesByGroup;

    // Raw tables retained once for NativeGrowthPolicy.Append (cold path).
    internal readonly Dictionary<int, JsonNode> RawItems;
    internal readonly Dictionary<(int, int), JsonNode> RawUnits;

    readonly Dictionary<int, int> tagBits;
    readonly ConcurrentDictionary<(int Id, int Level), ShapeSet> shapeCache = new();

    static int N(JsonNode? row, string key, int fallback = 0) =>
        row?[key] is { } n ? int.Parse(n.ToString()) : fallback;

    static int[] A(JsonNode row, string key) =>
        (row[key]?.AsArray() ?? new JsonArray()).Select(n => int.Parse(n!.ToString())).ToArray();

    static JsonNode[] Load(string root, string name) =>
        JsonNode.Parse(File.ReadAllText(Path.Combine(root, name + ".json")))!.AsArray().Select(n => n!).ToArray();

    static (int X, int Y) Rotate(int x, int y, int r) => (r & 3) switch
    {
        1 => (-y, x),
        2 => (-x, -y),
        3 => (y, -x),
        _ => (x, y)
    };

    static int CopySpan(Span<int> target, int[] values)
    {
        if (values.Length > target.Length) throw new InvalidDataException("Native board capacity exceeded");
        values.CopyTo(target);
        return values.Length;
    }

    internal static SoulTableCatalog Get(string root)
    {
        string full = Path.GetFullPath(root);
        string sha = SoulAssets.TableFingerprint(full);
        string key = full + "|" + sha;
        return CatalogCache.GetOrAdd(key, _ => new SoulTableCatalog(full, sha));
    }

    internal static JsonNode? TryLoadCampaignLibrary(string path)
    {
        if (!File.Exists(path)) return null;
        var info = new FileInfo(path);
        long ticks = info.LastWriteTimeUtc.Ticks, len = info.Length;
        if (LibraryCache.TryGetValue(path, out var entry) && entry.Ticks == ticks && entry.Length == len)
            return entry.Root;
        var parsed = JsonNode.Parse(File.ReadAllText(path))!;
        LibraryCache[path] = (ticks, len, parsed);
        return parsed;
    }

    SoulTableCatalog(string root, string tableSha256)
    {
        Root = root;
        TableSha256 = tableSha256;

        var rawItems = Load(root, "IBItemTable");
        var rawGrounds = Load(root, "IBGroundItemTable");
        var rawUnits = Load(root, "IBUnitItemTable");
        var rawEquips = Load(root, "IBEquipItemTable");
        var rawDecks = Load(root, "IBDeckTable");
        var rawStages = Load(root, "IBStageTable");
        var rawDungeons = Load(root, "IBDungeonTable");
        var defaults = Load(root, "IBDefaultTable")[0];

        DefaultStamina = (float)(N(defaults, "defaultStamina") * .001);
        DefaultStaminaRecovery = (float)(N(defaults, "defaultStaminaRecovery") * .001);
        FatigueStart = (float)(N(defaults, "fatigueStartTime") * .01);
        FatigueInterval = (float)(N(defaults, "fatigueIntervalTime") * .01);
        FatigueDamage = N(defaults, "fatigueStartDamage");
        FatigueGrowth = (float)(1 + N(defaults, "fatigueIntervalAddDamage") * .01);
        StartDeckId = N(defaults, "startDeckId");

        RawItems = rawItems.ToDictionary(r => N(r, "id"));
        RawUnits = rawUnits.ToDictionary(r => (N(r, "groupId"), N(r, "id")));

        // Map all distinct item tags onto 64-bit bitmask indices (fallback cleanly if >64).
        tagBits = new Dictionary<int, int>();
        var parsedItemTags = new Dictionary<int, int[]>(rawItems.Length);
        foreach (var r in rawItems)
        {
            int id = N(r, "id");
            var t = A(r, "itemTag").Distinct().Order().ToArray();
            parsedItemTags[id] = t;
            foreach (int tag in t)
            {
                if (!tagBits.ContainsKey(tag) && tagBits.Count < 64)
                    tagBits[tag] = tagBits.Count;
            }
        }

        Items = new Dictionary<int, ItemMeta>(rawItems.Length);
        foreach (var r in rawItems)
        {
            int id = N(r, "id");
            int price = N(r, "itemPrice");
            var tags = parsedItemTags[id];
            ulong mask = 0;
            bool overflow = false;
            foreach (int tag in tags)
            {
                if (tagBits.TryGetValue(tag, out int bit)) mask |= 1UL << bit;
                else overflow = true;
            }
            Items[id] = new ItemMeta
            {
                Id = id,
                Type = N(r, "itemType"),
                ItemPrice = price,
                Refund = (price + 1) / 2,
                SlotX = A(r, "slotPositionX"),
                SlotY = A(r, "slotPositionY"),
                Tags = tags,
                TagMask = mask,
                TagOverflow = overflow
            };
        }

        Grounds = new Dictionary<int, GroundMeta>(rawGrounds.Length);
        foreach (var r in rawGrounds)
            Grounds[N(r, "id")] = new GroundMeta { Effects = A(r, "itemEffectId") };

        Units = new Dictionary<(int, int), UnitLevelMeta>(rawUnits.Length);
        foreach (var r in rawUnits)
        {
            var sxs = A(r, "socketSlotPositionX");
            var sys = A(r, "socketSlotPositionY");
            if (sxs.Length != sys.Length) throw new InvalidDataException("Invalid sockets");
            var fx = new List<int>(sxs.Length);
            var fy = new List<int>(sys.Length);
            for (int i = 0; i < sxs.Length; i++)
            {
                if (sxs[i] == 0 && sys[i] == 0) continue;
                fx.Add(sxs[i]);
                fy.Add(sys[i]);
            }

            var lx = A(r, "slotPositionX");
            var ly = A(r, "slotPositionY");
            var lt = A(r, "slotType");
            int synCount = Math.Min(lt.Length, Math.Min(lx.Length, ly.Length));
            var synList = new List<SynergySpec>(synCount);
            var activeTagCache = new (int Mode, int[] Tags, ulong ReqMask, bool IsEmpty, bool Overflow)[4];
            for (int type = 1; type <= 3; type++)
            {
                var stags = A(r, $"slotType{type}ActiveTag");
                int mode = N(r, $"slotType{type}ActiveTagType");
                bool isEmpty = stags.Contains(999);
                ulong rmask = 0;
                bool ov = false;
                if (!isEmpty)
                {
                    foreach (int tag in stags)
                    {
                        if (tagBits.TryGetValue(tag, out int bit)) rmask |= 1UL << bit;
                        else ov = true;
                    }
                }
                activeTagCache[type] = (mode, stags, rmask, isEmpty, ov);
            }
            for (int n = 0; n < synCount; n++)
            {
                int type = lt[n];
                if (type < 1 || type > 3) continue;
                var info = activeTagCache[type];
                synList.Add(new SynergySpec(lx[n], ly[n], type, info.Mode, info.Tags, info.ReqMask, info.IsEmpty, info.Overflow));
            }

            Units[(N(r, "groupId"), N(r, "id"))] = new UnitLevelMeta
            {
                Effects = A(r, "itemEffectId"),
                MinDamage = N(r, "minDamage"),
                MaxDamage = N(r, "maxDamage"),
                DamageType = N(r, "damageType"),
                HitRate = (float)(N(r, "hitRate") / 100.0),
                Cooldown = N(r, "coolTime") / 1000f,
                Stamina = N(r, "useStamina") * .001f,
                UpgradePrice = N(r, "upgradePrice"),
                SocketX = fx.ToArray(),
                SocketY = fy.ToArray(),
                Synergies = synList.ToArray()
            };
        }

        Equips = new Dictionary<(int, int), EquipLevelMeta>(rawEquips.Length);
        foreach (var r in rawEquips)
        {
            int targetTag = N(r, "targetTagId");
            bool known = tagBits.TryGetValue(targetTag, out int bit);
            Equips[(N(r, "groupId"), N(r, "id"))] = new EquipLevelMeta
            {
                TargetTagId = targetTag,
                TargetTagBit = known ? (1UL << bit) : 0UL,
                TargetTagKnown = known,
                MatchEffects = A(r, "matchEffectId"),
                DefaultEffects = A(r, "defaultEffectId"),
                UpgradePrice = N(r, "upgradePrice")
            };
        }

        Decks = new Dictionary<int, DeckMeta>(rawDecks.Length);
        foreach (var r in rawDecks)
        {
            Decks[N(r, "id")] = new DeckMeta
            {
                UseItemId = A(r, "useItemId"),
                InvenPosition = A(r, "invenPosition"),
                ItemRotate = A(r, "itemRotate")
            };
        }

        Stages = new Dictionary<(int, int), StageMeta>(rawStages.Length);
        var byGroup = new Dictionary<int, List<StageMeta>>();
        foreach (var r in rawStages)
        {
            var meta = new StageMeta
            {
                GroupId = N(r, "groupId"),
                Id = N(r, "id"),
                HealthPoint = N(r, "healthPoint"),
                EnemyHp = N(r, "enemyHP"),
                EnemyDeckId = N(r, "enemyDeckId"),
                EntryGainCredit = N(r, "entryGainCredit")
            };
            Stages[(meta.GroupId, meta.Id)] = meta;
            if (!byGroup.TryGetValue(meta.GroupId, out var list)) byGroup[meta.GroupId] = list = [];
            list.Add(meta);
        }
        StagesByGroup = new Dictionary<int, StageMeta[]>(byGroup.Count);
        foreach (var (g, list) in byGroup)
        {
            list.Sort((a, b) => a.Id.CompareTo(b.Id));
            StagesByGroup[g] = list.ToArray();
        }

        DungeonGroups = new Dictionary<int, int>(rawDungeons.Length);
        foreach (var r in rawDungeons) DungeonGroups[N(r, "id")] = N(r, "stageGroupId");

        Configs = Load(root, "IBEffectConfigTable").OrderBy(r => N(r, "id")).Select(r => new NativeBattleKernel.Config
        {
            Id = N(r, "id"),
            Type = N(r, "effectType"),
            Group = N(r, "effectGroupId"),
            Count = N(r, "resultCount", 999),
            Ratio = N(r, "resultRatio", 10000),
            ResultType = N(r, "resultType"),
            Trigger = N(r, "triggerId")
        }).ToArray();

        Effects = Load(root, "IBEffectTable").OrderBy(r => N(r, "groupId")).ThenBy(r => N(r, "id")).Select(r => new NativeBattleKernel.Effect
        {
            Group = N(r, "groupId"),
            Id = N(r, "id"),
            Count = N(r, "effectCount"),
            SubType = N(r, "effectSubType"),
            Tag = N(r, "effectTargetTagId"),
            Target = N(r, "effectTargetType", 1),
            Type = N(r, "effectType"),
            Value = N(r, "effectValue"),
            Value2 = N(r, "effectValue2")
        }).ToArray();

        Triggers = Load(root, "IBTriggerTable").OrderBy(r => N(r, "id")).Select(r =>
        {
            var t = new NativeBattleKernel.Trigger
            {
                Id = N(r, "id"),
                Timing = N(r, "triggerTimingType"),
                Logic = N(r, "triggerLogicalType", 2)
            };
            t.Count = CopySpan(t.Types, A(r, "triggerType"));
            CopySpan(t.Values1, A(r, "triggerValue1"));
            CopySpan(t.Values2, A(r, "triggerValue2"));
            return t;
        }).ToArray();
    }

    internal static bool ItemHasTag(ItemMeta item, int tagId, ulong tagBit, bool tagKnown) =>
        tagKnown && !item.TagOverflow ? (item.TagMask & tagBit) != 0 : item.Tags.Contains(tagId);

    internal static bool MatchSynergy(int mode, int[] query, ulong reqMask, bool tagOverflow, ItemMeta other)
    {
        if (query.Length == 0) return false;
        if (!tagOverflow && !other.TagOverflow)
        {
            return mode == 1
                ? (other.TagMask & reqMask) == reqMask
                : mode == 2 && (other.TagMask & reqMask) != 0;
        }
        return mode == 1
            ? query.All(other.Tags.Contains)
            : mode == 2 && query.Any(other.Tags.Contains);
    }

    internal ShapeSet GetShapes(int itemId, int level) =>
        shapeCache.GetOrAdd((itemId, level), key => BuildShapes(key.Id, key.Level));

    ShapeSet BuildShapes(int itemId, int level)
    {
        var item = Items[itemId];
        var xs = item.SlotX;
        var ys = item.SlotY;
        Units.TryGetValue((itemId, level + 1), out var unit);
        var syns = unit?.Synergies ?? [];

        var result = new List<Shape>(196);
        var byPosRot = new Shape?[4 * 49];
        var byMask = new Dictionary<ulong, Shape>();
        var seen = new HashSet<ulong>();

        for (int r = 0; r < 4; r++)
        {
            for (int pos = 0; pos < 49; pos++)
            {
                int px = pos % 7, py = pos / 7;
                ulong mask = 0, halo = 0;
                bool valid = true;
                for (int n = 0; n < xs.Length; n++)
                {
                    var (dx, dy) = Rotate(xs[n], ys[n], r);
                    int x = px + dx, y = py + dy;
                    if ((uint)x >= 7u || (uint)y >= 7u) { valid = false; break; }
                    mask |= 1UL << (y * 7 + x);
                    if (x > 0) halo |= 1UL << (y * 7 + x - 1);
                    if (x < 6) halo |= 1UL << (y * 7 + x + 1);
                    if (y > 0) halo |= 1UL << ((y - 1) * 7 + x);
                    if (y < 6) halo |= 1UL << ((y + 1) * 7 + x);
                }
                if (!valid) continue;
                if (item.Type == 0)
                {
                    if (!seen.Add(mask)) continue;
                }

                ulong nonEmptyMask = 0, emptyMask = 0;
                bool dupEmpty = false;
                var links = new List<ShapeLink>(syns.Length);
                for (int n = 0; n < syns.Length; n++)
                {
                    ref readonly var syn = ref syns[n];
                    var (dx, dy) = Rotate(syn.Dx, syn.Dy, r);
                    int x = px + dx, y = py + dy;
                    if ((uint)x >= 7u || (uint)y >= 7u) continue;
                    ulong bit = 1UL << (y * 7 + x);
                    if ((mask & bit) != 0) continue;
                    links.Add(new ShapeLink(bit, syn.ReqMask, syn.Mode, syn.IsEmpty, syn.Tags, syn.TagOverflow));
                    if (syn.IsEmpty)
                    {
                        if ((emptyMask & bit) != 0) dupEmpty = true;
                        emptyMask |= bit;
                    }
                    else
                    {
                        nonEmptyMask |= bit;
                    }
                }

                var shape = new Shape
                {
                    Position = pos,
                    Rotation = r,
                    Mask = mask,
                    Halo = halo,
                    NonEmptyLinkMask = nonEmptyMask,
                    EmptyLinkMask = emptyMask,
                    HasDuplicateEmptyCells = dupEmpty,
                    Links = links.ToArray()
                };
                result.Add(shape);
                byPosRot[r * 49 + pos] = shape;
                byMask.TryAdd(mask, shape);
            }
        }

        // Fill byPosRot for equivalent floor rotations so ShapeOf is always O(1).
        if (item.Type == 0)
        {
            for (int r = 0; r < 4; r++)
            {
                for (int pos = 0; pos < 49; pos++)
                {
                    if (byPosRot[r * 49 + pos] is not null) continue;
                    int px = pos % 7, py = pos / 7;
                    ulong mask = 0;
                    bool valid = true;
                    for (int n = 0; n < xs.Length; n++)
                    {
                        var (dx, dy) = Rotate(xs[n], ys[n], r);
                        int x = px + dx, y = py + dy;
                        if ((uint)x >= 7u || (uint)y >= 7u) { valid = false; break; }
                        mask |= 1UL << (y * 7 + x);
                    }
                    if (valid && byMask.TryGetValue(mask, out var canon))
                        byPosRot[r * 49 + pos] = canon;
                }
            }
        }

        return new ShapeSet { All = result.ToArray(), ByPosRot = byPosRot, ByMask = byMask };
    }
}
