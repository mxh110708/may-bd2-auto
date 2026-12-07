using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;

namespace BD2Territory;

/// <summary>
/// Deterministic, lossless, dependency-free Pure BIC (Binary Interpolative Coding)
/// binary layout format (.dwlayout / DWTL v1) and single-line share code (BD2L1.).
/// </summary>
public static class LayoutCodec
{
    public const string FileExtension = ".dwlayout";
    public const string ShareCodePrefix = "BD2L1.";
    public const byte CurrentVersion = 1;
    public const int MaxBinaryBytes = 65536;
    public const int MaxJsonBytes = 2_000_000;
    public const int MaxShareCodeLength = 16384;
    public const int MaxObjects = 2000;
    public const int MaxChunks = 256;
    public const int MaxNameLength = 160;
    public const int MaxNameUtf8Bytes = 480;

    private static readonly byte[] Magic = [(byte)'D', (byte)'W', (byte)'T', (byte)'L'];
    private static readonly Encoding StrictUtf8 = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);

    public static bool IsBinary(ReadOnlySpan<byte> data) =>
        data.Length >= 4 && data[0] == Magic[0] && data[1] == Magic[1] && data[2] == Magic[2] && data[3] == Magic[3];

    public static byte[] EncodeBinary(LayoutDocument document)
    {
        LayoutPlanner.Validate(document);
        var entries = document.Objects;
        var chunks = entries.Select(e => e.ChunkId).Distinct().OrderBy(id => id).ToArray();
        if (chunks.Length == 0 || chunks.Length > MaxChunks)
            throw new InvalidDataException("布局区域数量无效。");
        var chunkIndex = new Dictionary<int, int>(chunks.Length);
        for (int i = 0; i < chunks.Length; i++)
            chunkIndex[chunks[i]] = i;

        var byObject = new SortedDictionary<int, List<int>?[]>();
        foreach (var entry in entries)
        {
            if (!byObject.TryGetValue(entry.ObjectId, out var rotLists))
            {
                rotLists = new List<int>?[4];
                byObject[entry.ObjectId] = rotLists;
            }
            int rotIdx = entry.Rotate - 1;
            var list = rotLists[rotIdx];
            if (list == null)
            {
                list = new List<int>();
                rotLists[rotIdx] = list;
            }
            list.Add(chunkIndex[entry.ChunkId] * 100 + entry.Y * 10 + entry.X);
        }

        byte[] nameBytes = StrictUtf8.GetBytes(document.Name);
        if (nameBytes.Length > MaxNameUtf8Bytes)
            throw new InvalidDataException("布局名称过长。");

        using var ms = new MemoryStream(Math.Max(64, entries.Length * 2));
        ms.Write(Magic, 0, Magic.Length);
        ms.WriteByte(CurrentVersion);
        ms.WriteByte(0); // Flags = 0 (Pure BIC canonical v1)

        WriteVarInt(ms, (uint)document.WorldId);
        WriteVarInt(ms, (uint)nameBytes.Length);
        if (nameBytes.Length > 0)
            ms.Write(nameBytes, 0, nameBytes.Length);

        WriteVarInt(ms, (uint)chunks.Length);
        int prevChunk = -1;
        for (int i = 0; i < chunks.Length; i++)
        {
            uint delta = i == 0 ? (uint)chunks[i] : (uint)(chunks[i] - prevChunk - 1);
            WriteVarInt(ms, delta);
            prevChunk = chunks[i];
        }

        WriteVarInt(ms, (uint)byObject.Count);
        int prevObjectId = 0;
        foreach (int objectId in byObject.Keys)
        {
            WriteVarInt(ms, (uint)(objectId - prevObjectId - 1));
            prevObjectId = objectId;
        }

        int space = chunks.Length * 100;
        var bits = new BitWriter();
        foreach (var pair in byObject)
        {
            var rotLists = pair.Value;
            int mask = 0;
            for (int r = 0; r < 4; r++)
                if (rotLists[r] != null && rotLists[r]!.Count > 0)
                    mask |= 1 << r;

            if (mask == 1)
            {
                bits.Write(0, 1);
            }
            else
            {
                bits.Write(1, 1);
                bits.Write((uint)mask, 4);
            }

            for (int r = 0; r < 4; r++)
            {
                if ((mask & (1 << r)) == 0) continue;
                var list = rotLists[r]!;
                list.Sort();
                WriteEliasGamma(bits, list.Count);
                BicEncode(bits, list, 0, list.Count, 0, space - 1);
            }
        }

        byte[] packed = bits.ToArray();
        ms.Write(packed, 0, packed.Length);

        byte[] body = ms.ToArray();
        uint crc = Crc32(body, body.Length);
        var finalBytes = new byte[body.Length + 4];
        Buffer.BlockCopy(body, 0, finalBytes, 0, body.Length);
        finalBytes[body.Length] = (byte)crc;
        finalBytes[body.Length + 1] = (byte)(crc >> 8);
        finalBytes[body.Length + 2] = (byte)(crc >> 16);
        finalBytes[body.Length + 3] = (byte)(crc >> 24);
        return finalBytes;
    }

    public static LayoutDocument DecodeBinary(byte[] data)
    {
        if (data == null || data.Length < 14 || data.Length > MaxBinaryBytes)
            throw new InvalidDataException("领地布局文件无效或已损坏。");
        if (!IsBinary(data))
            throw new InvalidDataException("不是有效的织尘领地布局文件。");

        byte version = data[4];
        if (version != CurrentVersion)
            throw new InvalidDataException($"不支持的领地布局格式版本（v{version}），请更新织尘后重试。");

        byte flags = data[5];
        if (flags != 0)
            throw new InvalidDataException("领地布局文件包含当前版本不支持的扩展标记，请更新织尘后重试。");

        int payloadEnd = data.Length - 4;
        uint expectedCrc = (uint)(data[payloadEnd] | (data[payloadEnd + 1] << 8) | (data[payloadEnd + 2] << 16) | (data[payloadEnd + 3] << 24));
        if (Crc32(data, payloadEnd) != expectedCrc)
            throw new InvalidDataException("领地布局校验失败，文件或分享码可能已被截断或损坏。");

        int offset = 6;
        int worldId = ReadPositiveInt(data, ref offset, payloadEnd);
        int nameByteLength = ReadNonNegativeInt(data, ref offset, payloadEnd);
        if (nameByteLength > MaxNameUtf8Bytes || offset + nameByteLength > payloadEnd)
            throw new InvalidDataException("领地布局名称数据无效。");
        string name;
        try
        {
            name = nameByteLength == 0 ? "" : StrictUtf8.GetString(data, offset, nameByteLength);
        }
        catch (DecoderFallbackException)
        {
            throw new InvalidDataException("领地布局名称编码无效。");
        }
        if (name.Length > MaxNameLength)
            throw new InvalidDataException("领地布局名称超过长度限制。");
        offset += nameByteLength;

        int chunkCount = ReadPositiveInt(data, ref offset, payloadEnd);
        if (chunkCount > MaxChunks)
            throw new InvalidDataException("领地布局区域数量超出限制。");
        var chunks = new int[chunkCount];
        long prevChunk = -1;
        for (int i = 0; i < chunkCount; i++)
        {
            long delta = ReadVarInt(data, ref offset, payloadEnd);
            long cid = i == 0 ? delta : prevChunk + 1 + delta;
            if (cid < 0 || cid > int.MaxValue)
                throw new InvalidDataException("领地布局区域编号无效。");
            chunks[i] = (int)cid;
            prevChunk = cid;
        }

        int uniqueObjects = ReadPositiveInt(data, ref offset, payloadEnd);
        if (uniqueObjects > MaxObjects)
            throw new InvalidDataException("领地布局设施种类超出限制。");
        var objectIds = new int[uniqueObjects];
        long prevObjectId = 0;
        for (int i = 0; i < uniqueObjects; i++)
        {
            long delta = ReadVarInt(data, ref offset, payloadEnd);
            long oid = prevObjectId + 1 + delta;
            if (oid <= 0 || oid > int.MaxValue)
                throw new InvalidDataException("领地布局设施编号无效。");
            objectIds[i] = (int)oid;
            prevObjectId = oid;
        }

        int space = chunkCount * 100;
        var bits = new BitReader(data, offset, payloadEnd - offset);
        var entries = new List<LayoutEntry>();
        var posBuffer = new List<int>();
        var usedChunks = new bool[chunkCount];

        for (int i = 0; i < uniqueObjects; i++)
        {
            int objectId = objectIds[i];
            int mask;
            if (bits.Read(1) == 0)
            {
                mask = 1;
            }
            else
            {
                mask = (int)bits.Read(4);
                // Reject 0 (empty) and 1 (must use 1-bit fast path for canonical encoding).
                if (mask < 2 || mask > 15)
                    throw new InvalidDataException("领地布局朝向掩码无效。");
            }

            for (int r = 0; r < 4; r++)
            {
                if ((mask & (1 << r)) == 0) continue;
                int count = ReadEliasGamma(bits, MaxObjects - entries.Count);
                if (count <= 0 || count > space || entries.Count + count > MaxObjects)
                    throw new InvalidDataException("领地布局设施数量超出限制。");

                posBuffer.Clear();
                if (posBuffer.Capacity < count) posBuffer.Capacity = count;
                for (int k = 0; k < count; k++) posBuffer.Add(0);
                BicDecode(bits, posBuffer, 0, count, 0, space - 1);

                int rotate = r + 1;
                for (int k = 0; k < count; k++)
                {
                    int pos = posBuffer[k];
                    int cIdx = pos / 100;
                    int cell = pos - cIdx * 100;
                    usedChunks[cIdx] = true;
                    entries.Add(new LayoutEntry
                    {
                        ObjectId = objectId,
                        ChunkId = chunks[cIdx],
                        X = cell % 10,
                        Y = cell / 10,
                        Rotate = rotate
                    });
                }
            }
        }

        bits.EnsureConsumedWithZeroPadding();
        for (int i = 0; i < chunkCount; i++)
            if (!usedChunks[i])
                throw new InvalidDataException("领地布局包含未使用的区域索引。");

        var doc = new LayoutDocument
        {
            Schema = 1,
            Name = name,
            WorldId = worldId,
            Objects = entries.ToArray()
        };
        LayoutPlanner.Validate(doc);
        return doc;
    }

    public static string EncodeCode(LayoutDocument document)
    {
        byte[] bytes = EncodeBinary(document);
        string b64 = Convert.ToBase64String(bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_');
        return ShareCodePrefix + b64;
    }

    public static LayoutDocument DecodeCode(string code)
    {
        if (string.IsNullOrWhiteSpace(code) || code.Length > MaxShareCodeLength)
            throw new InvalidDataException("领地分享码为空或长度超出限制。");

        // Strip ASCII whitespace/line wraps from chat/issue pasting.
        var sb = new StringBuilder(code.Length);
        for (int i = 0; i < code.Length; i++)
        {
            char c = code[i];
            if (c is ' ' or '\t' or '\r' or '\n') continue;
            sb.Append(c);
        }
        string compact = sb.ToString();
        if (!compact.StartsWith(ShareCodePrefix, StringComparison.Ordinal))
        {
            if (compact.StartsWith("BD2L", StringComparison.Ordinal))
                throw new InvalidDataException("领地分享码版本不受支持，请更新织尘后重试。");
            throw new InvalidDataException("领地分享码格式无效（应以 BD2L1. 开头）。");
        }

        string payload = compact.Substring(ShareCodePrefix.Length);
        if (payload.Length == 0 || (payload.Length % 4) == 1)
            throw new InvalidDataException("领地分享码格式无效。");
        for (int i = 0; i < payload.Length; i++)
        {
            char c = payload[i];
            bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_';
            if (!ok)
                throw new InvalidDataException("领地分享码包含无效字符。");
        }

        byte[] bytes;
        try
        {
            string standard = payload.Replace('-', '+').Replace('_', '/');
            int pad = (4 - (standard.Length % 4)) % 4;
            if (pad > 0) standard = standard.PadRight(standard.Length + pad, '=');
            bytes = Convert.FromBase64String(standard);
            // Reject non-canonical Base64 trailing bits.
            string canonicalB64 = Convert.ToBase64String(bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_');
            if (!string.Equals(canonicalB64, payload, StringComparison.Ordinal))
                throw new InvalidDataException("领地分享码编码不规范或已损坏。");
        }
        catch (FormatException)
        {
            throw new InvalidDataException("领地分享码格式无效。");
        }

        return DecodeBinary(bytes);
    }

    /// <summary>
    /// Auto-detects .dwlayout binary (DWTL), text share code (BD2L1.), or legacy JSON (.json).
    /// </summary>
    public static LayoutDocument DecodeFile(byte[] rawBytes)
    {
        if (rawBytes == null || rawBytes.Length == 0)
            throw new InvalidDataException("布局文件为空。");
        if (IsBinary(rawBytes))
            return DecodeBinary(rawBytes);

        if (rawBytes.Length > MaxJsonBytes)
            throw new InvalidDataException("布局文件不能超过 2 MB。");

        string text;
        try
        {
            text = Encoding.UTF8.GetString(rawBytes);
        }
        catch (Exception)
        {
            throw new InvalidDataException("布局文件格式无效。");
        }
        if (text.Length > 0 && text[0] == '\uFEFF')
            text = text.Substring(1);
        string trimmed = text.Trim();
        if (trimmed.StartsWith("BD2L", StringComparison.Ordinal))
            return DecodeCode(trimmed);

        LayoutDocument? doc;
        try
        {
            doc = JsonSerializer.Deserialize<LayoutDocument>(trimmed);
        }
        catch (JsonException)
        {
            throw new InvalidDataException("无法识别的领地布局文件格式。");
        }
        if (doc == null)
            throw new InvalidDataException("布局文件为空。");
        LayoutPlanner.Validate(doc);
        return doc;
    }

    private static void BicEncode(BitWriter bits, List<int> arr, int start, int count, int lo, int hi)
    {
        if (count == 0 || hi - lo + 1 == count) return;
        int mid = count / 2;
        int val = arr[start + mid];
        int minVal = lo + mid;
        int maxVal = hi - (count - 1 - mid);
        WriteMinimalBinary(bits, val - minVal, maxVal - minVal + 1);
        BicEncode(bits, arr, start, mid, lo, val - 1);
        BicEncode(bits, arr, start + mid + 1, count - mid - 1, val + 1, hi);
    }

    private static void BicDecode(BitReader bits, List<int> arr, int start, int count, int lo, int hi)
    {
        if (count == 0) return;
        if (hi - lo + 1 == count)
        {
            for (int i = 0; i < count; i++)
                arr[start + i] = lo + i;
            return;
        }
        int mid = count / 2;
        int minVal = lo + mid;
        int maxVal = hi - (count - 1 - mid);
        int val = minVal + ReadMinimalBinary(bits, maxVal - minVal + 1);
        arr[start + mid] = val;
        BicDecode(bits, arr, start, mid, lo, val - 1);
        BicDecode(bits, arr, start + mid + 1, count - mid - 1, val + 1, hi);
    }

    private static void WriteMinimalBinary(BitWriter bits, int value, int range)
    {
        if (range <= 1) return;
        int b = BitLength(range - 1);
        int u = (1 << b) - range;
        if (value < u)
        {
            bits.Write((uint)value, b - 1);
        }
        else
        {
            int x = value + u;
            bits.Write((uint)(x >> 1), b - 1);
            bits.Write((uint)(x & 1), 1);
        }
    }

    private static int ReadMinimalBinary(BitReader bits, int range)
    {
        if (range <= 1) return 0;
        int b = BitLength(range - 1);
        int u = (1 << b) - range;
        int prefix = (int)bits.Read(b - 1);
        if (prefix < u) return prefix;
        int lsb = (int)bits.Read(1);
        int value = ((prefix << 1) | lsb) - u;
        if (value < 0 || value >= range)
            throw new InvalidDataException("领地布局坐标编码无效。");
        return value;
    }

    private static void WriteEliasGamma(BitWriter bits, int value)
    {
        int b = BitLength(value) - 1;
        for (int i = 0; i < b; i++)
            bits.Write(1, 1);
        bits.Write(0, 1);
        if (b > 0)
            bits.Write((uint)(value - (1 << b)), b);
    }

    private static int ReadEliasGamma(BitReader bits, int maxAllowed)
    {
        int b = 0;
        while (bits.Read(1) != 0)
        {
            b++;
            if (b > 16)
                throw new InvalidDataException("领地布局数量编码无效。");
        }
        int rem = b == 0 ? 0 : (int)bits.Read(b);
        int value = (1 << b) + rem;
        if (value <= 0 || value > maxAllowed)
            throw new InvalidDataException("领地布局设施数量超出限制。");
        return value;
    }

    private static int BitLength(int value)
    {
        int n = 0;
        uint u = (uint)value;
        while (u > 0)
        {
            n++;
            u >>= 1;
        }
        return n;
    }

    private static void WriteVarInt(Stream stream, uint value)
    {
        while (true)
        {
            byte b = (byte)(value & 0x7F);
            value >>= 7;
            if (value != 0)
                stream.WriteByte((byte)(b | 0x80));
            else
            {
                stream.WriteByte(b);
                break;
            }
        }
    }

    private static uint ReadVarInt(byte[] data, ref int offset, int end)
    {
        uint result = 0;
        for (int i = 0; i < 5; i++)
        {
            if (offset >= end)
                throw new InvalidDataException("领地布局数据不完整。");
            byte b = data[offset++];
            if (i == 4 && b > 0x0F)
                throw new InvalidDataException("领地布局数值溢出。");
            // Reject overlong non-canonical varint (e.g. 0x80 0x00).
            if (i > 0 && b == 0)
                throw new InvalidDataException("领地布局整数编码不规范。");
            result |= (uint)(b & 0x7F) << (i * 7);
            if ((b & 0x80) == 0)
                return result;
        }
        throw new InvalidDataException("领地布局整数编码无效。");
    }

    private static int ReadNonNegativeInt(byte[] data, ref int offset, int end)
    {
        uint v = ReadVarInt(data, ref offset, end);
        if (v > int.MaxValue)
            throw new InvalidDataException("领地布局整数超出范围。");
        return (int)v;
    }

    private static int ReadPositiveInt(byte[] data, ref int offset, int end)
    {
        int v = ReadNonNegativeInt(data, ref offset, end);
        if (v <= 0)
            throw new InvalidDataException("领地布局整数必须为正数。");
        return v;
    }

    private static uint Crc32(byte[] bytes, int length)
    {
        uint crc = 0xFFFFFFFFu;
        for (int i = 0; i < length; i++)
        {
            crc ^= bytes[i];
            for (int b = 0; b < 8; b++)
                crc = (crc >> 1) ^ ((crc & 1) != 0 ? 0xEDB88320u : 0u);
        }
        return ~crc;
    }

    private sealed class BitWriter
    {
        private readonly List<byte> bytes = new();
        private byte current;
        private int bitCount;

        public void Write(uint value, int count)
        {
            for (int i = 0; i < count; i++)
            {
                if (((value >> i) & 1u) != 0)
                    current |= (byte)(1 << bitCount);
                bitCount++;
                if (bitCount == 8)
                {
                    bytes.Add(current);
                    current = 0;
                    bitCount = 0;
                }
            }
        }

        public byte[] ToArray()
        {
            if (bitCount > 0)
            {
                bytes.Add(current);
                current = 0;
                bitCount = 0;
            }
            return bytes.ToArray();
        }
    }

    private sealed class BitReader
    {
        private readonly byte[] data;
        private readonly int startByte;
        private readonly int totalBits;
        private int bitPosition;

        public BitReader(byte[] data, int offset, int length)
        {
            this.data = data;
            startByte = offset;
            totalBits = length * 8;
        }

        public uint Read(int count)
        {
            if (bitPosition + count > totalBits)
                throw new InvalidDataException("领地布局位流不完整。");
            uint value = 0;
            for (int i = 0; i < count; i++, bitPosition++)
            {
                int byteIdx = startByte + (bitPosition >> 3);
                int bitIdx = bitPosition & 7;
                if (((data[byteIdx] >> bitIdx) & 1) != 0)
                    value |= 1u << i;
            }
            return value;
        }

        public void EnsureConsumedWithZeroPadding()
        {
            int remaining = totalBits - bitPosition;
            if (remaining < 0 || remaining >= 8)
                throw new InvalidDataException("领地布局包含多余的尾部数据。");
            if (remaining > 0 && Read(remaining) != 0)
                throw new InvalidDataException("领地布局填充位异常。");
        }
    }
}
