using System.Buffers.Text;
using System.Security.Cryptography;

namespace Dustweave.LastNight;

// Byte-for-byte legacy JSON key, without walking the entire costume inventory
// or allocating a JSON object graph per candidate. Existing checkpoints keep
// their identities, tie ordering and visited history across this optimization.
internal sealed class LastNightCombatKeyWriter : IDisposable
{
    internal sealed class Sha256HexComparer : IEqualityComparer<string>
    {
        internal static readonly Sha256HexComparer Instance = new();
        public bool Equals(string? x, string? y) => string.Equals(x, y, StringComparison.Ordinal);
        public int GetHashCode(string obj)
        {
            if (obj.Length < 8) return StringComparer.Ordinal.GetHashCode(obj);
            // SHA-256 hex prefix is already uniformly distributed; combine first 8 chars
            // in O(1) without hashing all 64 UTF-16 code units.
            uint h = (uint)obj[0] | ((uint)obj[1] << 8) | ((uint)obj[2] << 16) | ((uint)obj[3] << 24);
            uint h2 = (uint)obj[4] | ((uint)obj[5] << 8) | ((uint)obj[6] << 16) | ((uint)obj[7] << 24);
            return (int)(h ^ (h2 * 2654435761u));
        }
    }

    static ReadOnlySpan<byte> PrefixFighters => "{\"Fighters\":["u8;
    static ReadOnlySpan<byte> MidLoadouts => "],\"Loadouts\":["u8;
    static ReadOnlySpan<byte> FieldChar => "{\"Character\":"u8;
    static ReadOnlySpan<byte> FieldPot => ",\"ConnectPotentialCostume\":"u8;
    static ReadOnlySpan<byte> FieldEquip => ",\"Equipment\":["u8;
    static ReadOnlySpan<byte> EndLoadout => "]}"u8;
    static ReadOnlySpan<byte> MidMainOptions => "],\"MainOptions\":["u8;
    static ReadOnlySpan<byte> FieldOptEquip => "{\"Equipment\":"u8;
    static ReadOnlySpan<byte> FieldOptGroup => ",\"GroupId\":"u8;
    static ReadOnlySpan<byte> FieldOptId => ",\"OptionId\":"u8;
    static ReadOnlySpan<byte> EndOpt => "}"u8;
    static ReadOnlySpan<byte> SuffixAll => "]}"u8;

    readonly bool immutablePlans;
    readonly long[] sortedChars;
    readonly Dictionary<long, int> costumeToRank;
    readonly int[] frontStamp;
    int[] frontRanks = new int[32];
    readonly int[] loadoutHint;
    readonly LastNightLoadout?[] cachedLoadout;
    readonly byte[]?[] cachedLoadoutUtf8;
    long[]? cachedFighters;
    int cachedUniqueCount;
    int cachedPrefixLength;
    byte[] cachedPrefixUtf8 = new byte[512];
    byte[] utf8 = new byte[8192];
    int stamp;

    internal LastNightCombatKeyWriter(LastNightInputs inputs, bool immutablePlans = false)
    {
        this.immutablePlans = immutablePlans;
        sortedChars = inputs.Characters.Select(c => c.Id).Order().ToArray();
        var charRank = new Dictionary<long, int>(sortedChars.Length);
        for (int i = 0; i < sortedChars.Length; i++) charRank.Add(sortedChars[i], i);
        costumeToRank = new Dictionary<long, int>(inputs.Costumes.Length);
        foreach (var c in inputs.Costumes) costumeToRank.Add(c.Id, charRank[c.Character]);
        frontStamp = new int[sortedChars.Length];
        loadoutHint = new int[sortedChars.Length];
        cachedLoadout = new LastNightLoadout?[sortedChars.Length];
        cachedLoadoutUtf8 = new byte[]?[sortedChars.Length];
    }

    internal string Key(LastNightPlan plan)
    {
        long[] fighters = plan.Fighters;
        int uniqueCount;
        int pos = 0;
        if (immutablePlans && ReferenceEquals(fighters, cachedFighters))
        {
            uniqueCount = cachedUniqueCount;
            WriteBytes(ref pos, cachedPrefixUtf8.AsSpan(0, cachedPrefixLength));
        }
        else
        {
            int curStamp = ++stamp;
            if (curStamp == 0) { Array.Clear(frontStamp); curStamp = ++stamp; }
            uniqueCount = 0;
            int[] ranks = frontRanks;
            for (int i = 0; i < fighters.Length; i++)
            {
                if (costumeToRank.TryGetValue(fighters[i], out int rank) && frontStamp[rank] != curStamp)
                {
                    frontStamp[rank] = curStamp;
                    if (uniqueCount == frontRanks.Length) Array.Resize(ref frontRanks, frontRanks.Length * 2);
                    frontRanks[uniqueCount++] = rank;
                }
            }
            for (int i = 1; i < uniqueCount; i++)
            {
                int key = ranks[i];
                int j = i - 1;
                while (j >= 0 && ranks[j] > key) { ranks[j + 1] = ranks[j]; j--; }
                ranks[j + 1] = key;
            }
            WriteBytes(ref pos, PrefixFighters);
            for (int i = 0; i < fighters.Length; i++)
            {
                if (i > 0) WriteByte(ref pos, (byte)',');
                WriteInt64(ref pos, fighters[i]);
            }
            WriteBytes(ref pos, MidLoadouts);
            if (immutablePlans)
            {
                if (cachedPrefixUtf8.Length < pos) Array.Resize(ref cachedPrefixUtf8, Math.Max(pos, cachedPrefixUtf8.Length * 2));
                utf8.AsSpan(0, pos).CopyTo(cachedPrefixUtf8);
                cachedPrefixLength = pos;
                cachedUniqueCount = uniqueCount;
                cachedFighters = fighters;
            }
        }

        var loadouts = plan.Loadouts;
        var mainOptions = plan.MainOptions;
        bool hasMainOptions = mainOptions is { Length: > 0 };
        HashSet<long>? frontEquip = hasMainOptions ? new HashSet<long>() : null;
        bool wroteLoadout = false;
        for (int i = 0; i < uniqueCount; i++)
        {
            int rank = frontRanks[i];
            var load = FindLoadout(loadouts, sortedChars[rank], ref loadoutHint[rank]);
            if (load == null) continue;
            if (frontEquip != null)
            {
                long[] feq = load.Equipment;
                for (int s = 0; s < feq.Length; s++) if (feq[s] != 0) frontEquip.Add(feq[s]);
            }
            if (wroteLoadout) WriteByte(ref pos, (byte)',');
            wroteLoadout = true;
            if (immutablePlans && ReferenceEquals(load, cachedLoadout[rank]) && cachedLoadoutUtf8[rank] is byte[] snippet)
            {
                WriteBytes(ref pos, snippet);
                continue;
            }
            int itemStart = pos;
            WriteBytes(ref pos, FieldChar);
            WriteInt64(ref pos, load.Character);
            WriteBytes(ref pos, FieldPot);
            WriteInt32(ref pos, load.ConnectPotentialCostume);
            WriteBytes(ref pos, FieldEquip);
            long[] eq = load.Equipment;
            for (int s = 0; s < eq.Length; s++)
            {
                if (s > 0) WriteByte(ref pos, (byte)',');
                WriteInt64(ref pos, eq[s]);
            }
            WriteBytes(ref pos, EndLoadout);
            if (immutablePlans)
            {
                cachedLoadout[rank] = load;
                cachedLoadoutUtf8[rank] = utf8.AsSpan(itemStart, pos - itemStart).ToArray();
            }
        }
        if (hasMainOptions && frontEquip != null)
        {
            LastNightMainOptionOverride[] sorted = mainOptions!.Length == 1 ? mainOptions : mainOptions.OrderBy(x => x.Equipment).ToArray();
            bool wroteOpt = false;
            for (int i = 0; i < sorted.Length; i++)
            {
                var opt = sorted[i];
                if (!frontEquip.Contains(opt.Equipment)) continue;
                if (!wroteOpt) { WriteBytes(ref pos, MidMainOptions); wroteOpt = true; }
                else WriteByte(ref pos, (byte)',');
                WriteBytes(ref pos, FieldOptEquip);
                WriteInt64(ref pos, opt.Equipment);
                WriteBytes(ref pos, FieldOptGroup);
                WriteInt32(ref pos, opt.GroupId);
                WriteBytes(ref pos, FieldOptId);
                WriteInt32(ref pos, opt.OptionId);
                WriteBytes(ref pos, EndOpt);
            }
        }
        WriteBytes(ref pos, SuffixAll);

        Span<byte> hash = stackalloc byte[32];
        SHA256.HashData(utf8.AsSpan(0, pos), hash);
        return Convert.ToHexString(hash);
    }

    static LastNightLoadout? FindLoadout(LastNightLoadout[] loadouts, long characterId, ref int hint)
    {
        int idx = hint;
        if ((uint)idx < (uint)loadouts.Length && loadouts[idx].Character == characterId) return loadouts[idx];
        for (int i = 0; i < loadouts.Length; i++)
        {
            if (loadouts[i].Character == characterId) { hint = i; return loadouts[i]; }
        }
        return null;
    }

    void Ensure(int pos, int extra)
    {
        if (pos + extra <= utf8.Length) return;
        int next = utf8.Length * 2;
        while (next < pos + extra) next *= 2;
        Array.Resize(ref utf8, next);
    }

    void WriteByte(ref int pos, byte b)
    {
        Ensure(pos, 1);
        utf8[pos++] = b;
    }

    void WriteBytes(ref int pos, ReadOnlySpan<byte> src)
    {
        Ensure(pos, src.Length);
        src.CopyTo(utf8.AsSpan(pos));
        pos += src.Length;
    }

    void WriteInt64(ref int pos, long value)
    {
        Ensure(pos, 24);
        Utf8Formatter.TryFormat(value, utf8.AsSpan(pos), out int written);
        pos += written;
    }

    void WriteInt32(ref int pos, int value)
    {
        Ensure(pos, 16);
        Utf8Formatter.TryFormat(value, utf8.AsSpan(pos), out int written);
        pos += written;
    }

    public void Dispose() { }
}
