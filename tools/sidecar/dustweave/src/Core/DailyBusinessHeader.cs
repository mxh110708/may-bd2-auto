using System.Buffers;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.Win32.SafeHandles;
namespace Dustweave;

internal readonly record struct JournalStamp(long Length, long Written, long Created, long ChangeTime, uint Volume, ulong FileId);

internal sealed record JournalHeader(JournalStamp Stamp, JsonObject Summary, bool FieldTalentOwns = false, bool PopupClosed = false);

/// <summary>Zero-DOM streaming header parser and NTFS-ChangeTime-verified persistent index for business journals.</summary>
internal static class DailyBusinessHeader
{
    private const int FileBasicInfoClass = 0;
    private const uint IndexMagic = 0x494A5744; // "DWJI"
    private const int IndexVersion = 1;
    private const int MaxPooledBytes = 4 * 1024 * 1024;
    private const int MaxIndexEntries = 200_000;

    [StructLayout(LayoutKind.Sequential)]
    private struct JournalFileInfo
    {
        public uint Attributes;
        public System.Runtime.InteropServices.ComTypes.FILETIME Created, Accessed, Written;
        public uint Volume, SizeHigh, SizeLow, Links, IdHigh, IdLow;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct FileBasicInfo
    {
        public long CreationTime;
        public long LastAccessTime;
        public long LastWriteTime;
        public long ChangeTime;
        public uint FileAttributes;
    }

    [DllImport("kernel32.dll", EntryPoint = "CreateFileW", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern SafeFileHandle OpenJournalMetadata(string path, uint access, uint share, IntPtr security, uint creation, uint flags, IntPtr template);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetFileInformationByHandle(SafeFileHandle handle, out JournalFileInfo info);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetFileInformationByHandleEx(SafeFileHandle handle, int fileInfoClass, out FileBasicInfo info, uint bufferSize);

    internal static JournalStamp Stamp(string path)
    {
        // Atomic replacement can preserve length and timestamps on a coarse Windows clock.
        // Query file identity AND NTFS ChangeTime without requesting data access; existing
        // readers/writers stay shared and Windows AV content scanning is not triggered.
        // ChangeTime advances even on in-place same-length writes followed by SetLastWriteTimeUtc.
        using var handle = OpenJournalMetadata(path, 0, 7, IntPtr.Zero, 3, 0x80, IntPtr.Zero);
        if (handle.IsInvalid || !GetFileInformationByHandle(handle, out var info))
            throw new IOException("无法读取业务记录的文件身份：" + Path.GetFileName(path), new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error()));
        long changeTime = GetFileInformationByHandleEx(handle, FileBasicInfoClass, out var basic, (uint)Marshal.SizeOf<FileBasicInfo>())
            ? basic.ChangeTime : 0;
        static long Ticks(System.Runtime.InteropServices.ComTypes.FILETIME time) => ((long)(uint)time.dwHighDateTime << 32) | (uint)time.dwLowDateTime;
        return new(((long)info.SizeHigh << 32) | info.SizeLow, Ticks(info.Written), Ticks(info.Created), changeTime, info.Volume, ((ulong)info.IdHigh << 32) | info.IdLow);
    }

    private static byte[]? ReadFileBytes(string path, out int length, out bool pooled)
    {
        length = 0;
        pooled = false;
        for (int attempt = 0; attempt < 6; attempt++)
        {
            byte[]? rented = null;
            try
            {
                using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
                long fileLength = stream.Length;
                if (fileLength <= 0 || fileLength > int.MaxValue) return null;
                int size = (int)fileLength;
                byte[] buffer;
                if (size <= MaxPooledBytes)
                {
                    rented = ArrayPool<byte>.Shared.Rent(size);
                    buffer = rented;
                }
                else
                {
                    buffer = new byte[size];
                }
                int read = 0;
                while (read < size)
                {
                    int n = stream.Read(buffer, read, size - read);
                    if (n == 0) break;
                    read += n;
                }
                length = read;
                pooled = rented != null;
                return buffer;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            {
                if (rented != null) ArrayPool<byte>.Shared.Return(rented);
                int code = e.HResult & 0xffff;
                if (attempt == 5 || code is not (2 or 5 or 32 or 33))
                    return null;
                Thread.Sleep(5 * (attempt + 1));
            }
            catch
            {
                if (rented != null) ArrayPool<byte>.Shared.Return(rented);
                throw;
            }
        }
        return null;
    }

    private static ReadOnlySpan<byte> TrimBom(ReadOnlySpan<byte> span)
        => span.Length >= 3 && span[0] == 0xEF && span[1] == 0xBB && span[2] == 0xBF ? span[3..] : span;

    private static JsonNode? ReadJsonNode(ref Utf8JsonReader reader)
    {
        return reader.TokenType switch
        {
            JsonTokenType.String => JsonValue.Create(reader.GetString()),
            JsonTokenType.True => JsonValue.Create(true),
            JsonTokenType.False => JsonValue.Create(false),
            JsonTokenType.Null => null,
            JsonTokenType.Number or JsonTokenType.StartObject or JsonTokenType.StartArray => JsonNode.Parse(ref reader),
            _ => throw new JsonException("Unexpected token in journal header")
        };
    }

    /// <summary>Reads routing/recovery metadata from a business journal without materializing large snapshot DOM trees.</summary>
    internal static (JsonObject Summary, bool FieldTalentOwns, bool PopupClosed)? TryReadHeader(string path)
    {
        byte[]? buffer = ReadFileBytes(path, out int length, out bool pooled);
        if (buffer == null) return null;
        try
        {
            var span = TrimBom(buffer.AsSpan(0, length));
            if (span.IsEmpty) return null;
            return ParseHeaderBytes(span);
        }
        catch (JsonException) { return null; }
        finally { if (pooled) ArrayPool<byte>.Shared.Return(buffer); }
    }

    internal static (JsonObject Summary, bool FieldTalentOwns, bool PopupClosed)? ParseHeaderBytes(ReadOnlySpan<byte> utf8)
    {
        var reader = new Utf8JsonReader(utf8, new JsonReaderOptions { CommentHandling = JsonCommentHandling.Disallow, AllowTrailingCommas = false });
        if (!reader.Read() || reader.TokenType != JsonTokenType.StartObject)
            return null;

        JsonNode? id = null, role = null, account = null, player = null, server = null, cycle = null, state = null,
            presentation = null, presentationClosed = null, confirmationNotSubmitted = null, previewCleanup = null;
        bool scopeIsObject = false, scopeHasTradeSession = false, scopeHasTrade = false;
        string? scopeProofKind = null;
        JsonNode? scopeKind = null;
        string? actionOperation = null;
        bool popupClosed = false;

        while (reader.Read())
        {
            if (reader.TokenType == JsonTokenType.EndObject) break;
            if (reader.TokenType != JsonTokenType.PropertyName) return null;

            if (reader.ValueTextEquals("id"u8)) { if (!reader.Read()) return null; id = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("role"u8)) { if (!reader.Read()) return null; role = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("account"u8)) { if (!reader.Read()) return null; account = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("player"u8)) { if (!reader.Read()) return null; player = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("server"u8)) { if (!reader.Read()) return null; server = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("cycle"u8)) { if (!reader.Read()) return null; cycle = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("state"u8)) { if (!reader.Read()) return null; state = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("presentation"u8)) { if (!reader.Read()) return null; presentation = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("presentation_closed"u8)) { if (!reader.Read()) return null; presentationClosed = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("confirmation_not_submitted"u8)) { if (!reader.Read()) return null; confirmationNotSubmitted = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("preview_cleanup"u8)) { if (!reader.Read()) return null; previewCleanup = ReadJsonNode(ref reader); }
            else if (reader.ValueTextEquals("scope"u8))
            {
                if (!reader.Read()) return null;
                if (reader.TokenType == JsonTokenType.StartObject)
                {
                    scopeIsObject = true;
                    while (reader.Read() && reader.TokenType != JsonTokenType.EndObject)
                    {
                        if (reader.TokenType != JsonTokenType.PropertyName) return null;
                        if (reader.ValueTextEquals("trade_session"u8)) { scopeHasTradeSession = true; if (!reader.Read() || !reader.TrySkip()) return null; }
                        else if (reader.ValueTextEquals("trade"u8)) { scopeHasTrade = true; if (!reader.Read() || !reader.TrySkip()) return null; }
                        else if (reader.ValueTextEquals("kind"u8)) { if (!reader.Read()) return null; scopeKind = ReadJsonNode(ref reader); }
                        else if (reader.ValueTextEquals("_proof"u8))
                        {
                            if (!reader.Read()) return null;
                            if (reader.TokenType == JsonTokenType.StartObject)
                            {
                                while (reader.Read() && reader.TokenType != JsonTokenType.EndObject)
                                {
                                    if (reader.TokenType != JsonTokenType.PropertyName) return null;
                                    if (reader.ValueTextEquals("kind"u8))
                                    {
                                        if (!reader.Read()) return null;
                                        if (reader.TokenType == JsonTokenType.String) scopeProofKind = reader.GetString();
                                        else if (!reader.TrySkip()) return null;
                                    }
                                    else { if (!reader.Read() || !reader.TrySkip()) return null; }
                                }
                            }
                            else if (!reader.TrySkip()) return null;
                        }
                        else { if (!reader.Read() || !reader.TrySkip()) return null; }
                    }
                }
                else if (!reader.TrySkip()) return null;
            }
            else if (reader.ValueTextEquals("action"u8))
            {
                if (!reader.Read()) return null;
                if (reader.TokenType == JsonTokenType.StartObject)
                {
                    while (reader.Read() && reader.TokenType != JsonTokenType.EndObject)
                    {
                        if (reader.TokenType != JsonTokenType.PropertyName) return null;
                        if (reader.ValueTextEquals("operation"u8))
                        {
                            if (!reader.Read()) return null;
                            if (reader.TokenType == JsonTokenType.String) actionOperation = reader.GetString();
                            else if (!reader.TrySkip()) return null;
                        }
                        else { if (!reader.Read() || !reader.TrySkip()) return null; }
                    }
                }
                else if (!reader.TrySkip()) return null;
            }
            else if (reader.ValueTextEquals("recovery_cleanup"u8))
            {
                if (!reader.Read()) return null;
                if (reader.TokenType == JsonTokenType.StartObject)
                {
                    while (reader.Read() && reader.TokenType != JsonTokenType.EndObject)
                    {
                        if (reader.TokenType != JsonTokenType.PropertyName) return null;
                        if (reader.ValueTextEquals("popup_closed"u8))
                        {
                            if (!reader.Read()) return null;
                            if (reader.TokenType == JsonTokenType.True) popupClosed = true;
                            else if (reader.TokenType == JsonTokenType.False) popupClosed = false;
                            else if (!reader.TrySkip()) return null;
                        }
                        else { if (!reader.Read() || !reader.TrySkip()) return null; }
                    }
                }
                else if (!reader.TrySkip()) return null;
            }
            else
            {
                // Skip before, after, last_observation, events, preview_frame, etc. with zero DOM allocation.
                if (!reader.Read() || !reader.TrySkip()) return null;
            }
        }

        // Reject trailing garbage so corrupt/truncated JSON fails identically to JsonNode.Parse.
        if (reader.Read()) return null;

        string roleText = role is JsonValue rv && rv.TryGetValue<string>(out var rs) ? rs : "";
        bool isTrade = roleText.StartsWith("trade.", StringComparison.Ordinal)
            || roleText == "dispatch.start" && scopeIsObject
                && (scopeHasTradeSession || scopeHasTrade || string.Equals(scopeProofKind, "bargain", StringComparison.Ordinal));
        bool fieldTalentOwns = roleText == "dispatch.start"
            && DailyFieldTalentProof.IsFieldTalentOperation(actionOperation)
            && scopeKind is JsonValue kv && kv.TryGetValue<int>(out int kn) && kn is 2 or 3 or 4 or 6 or 13 or 17 or 20;

        var summary = new JsonObject
        {
            ["id"] = id,
            ["role"] = role,
            ["account"] = account,
            ["player"] = player,
            ["server"] = server,
            ["cycle"] = cycle,
            ["state"] = state,
            ["presentation"] = presentation,
            ["presentation_closed"] = presentationClosed,
            ["confirmation_not_submitted"] = confirmationNotSubmitted,
            ["preview_cleanup"] = previewCleanup,
            ["trade"] = isTrade
        };
        if (roleText == "dispatch.start" && scopeIsObject)
            summary["talent_kind"] = scopeKind;

        // Location metadata is only needed to guard unfinished absorption/pickup records.
        // Settled records never materialize the full DOM.
        if (DailyManagedBusiness.Pending(summary) && roleText is "dispatch.start" or "mainline.pickup")
        {
            var full = JsonNode.Parse(utf8) as JsonObject;
            if (full == null) return null;
            if (DailyFieldTalentProof.AbsorptionLocation(full) is { } location)
                summary["absorption_map"] = location.Map;
            if (DailyPickupRecovery.Location(full) is { } pickup)
                summary["pickup_map"] = pickup.Map;
        }

        return (summary, fieldTalentOwns, popupClosed);
    }

    internal static (bool Valid, string? DiagnosticStorage, string? State) PeekCompactionState(string path)
    {
        byte[]? buffer = ReadFileBytes(path, out int length, out bool pooled);
        if (buffer == null) return (false, null, null);
        try
        {
            var span = TrimBom(buffer.AsSpan(0, length));
            if (span.IsEmpty) return (false, null, null);
            var reader = new Utf8JsonReader(span, new JsonReaderOptions { CommentHandling = JsonCommentHandling.Disallow });
            if (!reader.Read() || reader.TokenType != JsonTokenType.StartObject) return (false, null, null);
            string? storage = null, state = null;
            while (reader.Read() && reader.TokenType != JsonTokenType.EndObject)
            {
                if (reader.TokenType != JsonTokenType.PropertyName) return (false, null, null);
                if (reader.ValueTextEquals("diagnostic_storage"u8))
                {
                    if (!reader.Read()) return (false, null, null);
                    if (reader.TokenType == JsonTokenType.String) storage = reader.GetString();
                    else if (!reader.TrySkip()) return (false, null, null);
                }
                else if (reader.ValueTextEquals("state"u8))
                {
                    if (!reader.Read()) return (false, null, null);
                    if (reader.TokenType == JsonTokenType.String) state = reader.GetString();
                    else if (!reader.TrySkip()) return (false, null, null);
                }
                else
                {
                    if (!reader.Read() || !reader.TrySkip()) return (false, null, null);
                }
            }
            if (reader.Read()) return (false, null, null);
            return (true, storage, state);
        }
        catch (JsonException) { return (false, null, null); }
        finally { if (pooled) ArrayPool<byte>.Shared.Return(buffer); }
    }

    /// <summary>Fast prefix peek for diagnostic failure prioritization. Reads only the first 16 KiB when "state" precedes bulky evidence.</summary>
    internal static (bool Valid, string? State) PeekExportState(string path)
    {
        const int PrefixBytes = 16 * 1024;
        byte[] buffer = ArrayPool<byte>.Shared.Rent(PrefixBytes);
        try
        {
            int length = 0;
            bool eof;
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
            {
                if (stream.Length == 0 || stream.Length > 8 * 1024 * 1024) return (false, null);
                while (length < PrefixBytes)
                {
                    int read = stream.Read(buffer, length, PrefixBytes - length);
                    if (read == 0) break;
                    length += read;
                }
                eof = length < PrefixBytes || stream.Position >= stream.Length;
            }
            var span = TrimBom(buffer.AsSpan(0, length));
            if (span.IsEmpty) return (false, null);
            var reader = new Utf8JsonReader(span, isFinalBlock: eof, state: default);
            if (!reader.Read() || reader.TokenType != JsonTokenType.StartObject)
                return eof ? (false, null) : FallbackFull();
            while (reader.Read())
            {
                if (reader.TokenType == JsonTokenType.EndObject)
                    return (true, null);
                if (reader.TokenType != JsonTokenType.PropertyName)
                    return (false, null);
                if (reader.ValueTextEquals("state"u8))
                {
                    if (!reader.Read()) return eof ? (false, null) : FallbackFull();
                    if (reader.TokenType == JsonTokenType.String)
                        return (true, reader.GetString());
                    if (!reader.TrySkip()) return eof ? (false, null) : FallbackFull();
                }
                else
                {
                    if (!reader.Read() || !reader.TrySkip())
                        return eof ? (false, null) : FallbackFull();
                }
            }
            return eof ? (false, null) : FallbackFull();
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException)
        {
            return (false, null);
        }
        finally
        {
            ArrayPool<byte>.Shared.Return(buffer);
        }
        (bool Valid, string? State) FallbackFull()
        {
            var full = PeekCompactionState(path);
            return (full.Valid, full.State);
        }
    }

    internal static string IndexPath(string root) => Path.Combine(root, "live", "journal-index.v1.bin");

    internal static string RelativeKey(string root, string path)
        => Path.GetRelativePath(Path.Combine(root, "live"), path).Replace('/', '\\');

    internal static Dictionary<string, JournalHeader> LoadDiskIndex(string root)
    {
        var result = new Dictionary<string, JournalHeader>(StringComparer.OrdinalIgnoreCase);
        string indexPath = IndexPath(root);
        if (!File.Exists(indexPath)) return result;
        try
        {
            using var stream = new FileStream(indexPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            using var reader = new BinaryReader(stream, Encoding.UTF8, leaveOpen: false);
            if (stream.Length < 12 || reader.ReadUInt32() != IndexMagic || reader.ReadInt32() != IndexVersion)
                return result;
            int count = reader.ReadInt32();
            if (count < 0 || count > MaxIndexEntries) return result;
            for (int i = 0; i < count; i++)
            {
                string key = reader.ReadString();
                long length = reader.ReadInt64();
                long written = reader.ReadInt64();
                long created = reader.ReadInt64();
                long changeTime = reader.ReadInt64();
                uint volume = reader.ReadUInt32();
                ulong fileId = reader.ReadUInt64();
                byte flags = reader.ReadByte();
                string summaryJson = reader.ReadString();
                if (changeTime == 0 || string.IsNullOrEmpty(key) || string.IsNullOrEmpty(summaryJson)) continue;
                var summary = JsonNode.Parse(summaryJson) as JsonObject;
                if (summary == null || DailyManagedBusiness.Pending(summary)) continue;
                var stamp = new JournalStamp(length, written, created, changeTime, volume, fileId);
                result[key] = new JournalHeader(stamp, summary, (flags & 1) != 0, (flags & 2) != 0);
            }
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or EndOfStreamException or JsonException or FormatException or InvalidDataException)
        {
            result.Clear();
        }
        return result;
    }

    internal static void SaveDiskIndex(string root, IEnumerable<KeyValuePair<string, JournalHeader>> entries)
    {
        string live = Path.Combine(root, "live");
        if (!Directory.Exists(live)) return;
        string indexPath = IndexPath(root);
        string tmp = indexPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            var settled = new List<(string Key, JournalHeader Header, string Json)>();
            foreach (var pair in entries)
            {
                var header = pair.Value;
                // Persist only immutable settled records with valid NTFS ChangeTime and valid schema.
                if (header.Stamp.ChangeTime == 0 || DailyManagedBusiness.Pending(header.Summary)) continue;
                if (!IsValidHeader(pair.Key, header.Summary)) continue;
                string key = RelativeKey(root, pair.Key);
                if (key.StartsWith("..", StringComparison.Ordinal)) continue;
                settled.Add((key, header, header.Summary.ToJsonString()));
            }
            if (settled.Count > MaxIndexEntries) return;
            using (var stream = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            using (var writer = new BinaryWriter(stream, Encoding.UTF8, leaveOpen: false))
            {
                writer.Write(IndexMagic);
                writer.Write(IndexVersion);
                writer.Write(settled.Count);
                foreach (var (key, header, json) in settled)
                {
                    writer.Write(key);
                    writer.Write(header.Stamp.Length);
                    writer.Write(header.Stamp.Written);
                    writer.Write(header.Stamp.Created);
                    writer.Write(header.Stamp.ChangeTime);
                    writer.Write(header.Stamp.Volume);
                    writer.Write(header.Stamp.FileId);
                    byte flags = (byte)((header.FieldTalentOwns ? 1 : 0) | (header.PopupClosed ? 2 : 0));
                    writer.Write(flags);
                    writer.Write(json);
                }
                writer.Flush();
            }
            File.Move(tmp, indexPath, overwrite: true);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            // Pure acceleration cache; never fail automation on concurrent index writes.
        }
        finally
        {
            try { if (File.Exists(tmp)) File.Delete(tmp); } catch { }
        }
    }

    internal static bool IsValidHeader(string path, JsonObject summary)
    {
        string id = summary["id"]?.GetValue<string>() ?? "";
        return GuildStore.ValidId(id)
            && Path.GetFileNameWithoutExtension(path) == id
            && summary["account"] is JsonValue
            && summary["player"] is JsonValue
            && summary["server"] is JsonValue
            && summary["cycle"] is JsonValue
            && summary["state"] is JsonValue;
    }

    /// <summary>Fast standalone scanner backed by the NTFS-ChangeTime disk index and zero-DOM header reader.</summary>
    internal static List<(string Path, JournalHeader Header)> EnumerateHeaders(string root, string[]? folders = null, Func<bool>? stopped = null, string unreadableMessage = "Unreadable business record")
    {
        string[] targetFolders = folders ?? ["business", "managed-business"];
        bool fullRoot = folders == null || (targetFolders.Contains("business") && targetFolders.Contains("managed-business"));
        var diskIndex = LoadDiskIndex(root);
        var results = new List<(string Path, JournalHeader Header)>();
        var mergedForSave = fullRoot ? new Dictionary<string, JournalHeader>(StringComparer.OrdinalIgnoreCase) : null;
        bool dirty = false;
        int visited = 0;

        foreach (string name in targetFolders)
        {
            string folder = Path.Combine(root, "live", name);
            if (!Directory.Exists(folder)) continue;
            foreach (string path in Directory.EnumerateFiles(folder, "*.json"))
            {
                if (stopped != null && visited++ % 64 == 0 && stopped())
                    throw new StageHostException("stopped", "已停止核对业务记录。");
                JournalStamp stamp;
                try { stamp = Stamp(path); }
                catch (IOException) when (!File.Exists(path)) { continue; }
                string key = RelativeKey(root, path);
                if (diskIndex.TryGetValue(key, out var cached) && cached.Stamp == stamp && cached.Stamp.ChangeTime != 0 && !DailyManagedBusiness.Pending(cached.Summary))
                {
                    results.Add((path, cached));
                    if (mergedForSave != null) mergedForSave[path] = cached;
                    continue;
                }
                var parsed = TryReadHeader(path) ?? throw new InvalidDataException(unreadableMessage + ": " + Path.GetFileName(path));
                var header = new JournalHeader(stamp, parsed.Summary, parsed.FieldTalentOwns, parsed.PopupClosed);
                results.Add((path, header));
                if (mergedForSave != null) mergedForSave[path] = header;
                if (stamp.ChangeTime != 0 && !DailyManagedBusiness.Pending(parsed.Summary)) dirty = true;
            }
        }

        if (mergedForSave != null && (dirty || mergedForSave.Count != diskIndex.Count))
            SaveDiskIndex(root, mergedForSave);

        return results;
    }
}
