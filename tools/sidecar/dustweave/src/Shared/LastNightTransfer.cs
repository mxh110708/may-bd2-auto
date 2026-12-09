using System;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;

namespace Dustweave.LastNight.Native
{
    [DataContract] public sealed class LastNightNativeName
    {
        [DataMember] public string Kind = "", Cn = "", Tw = "", En = "";
        [DataMember] public int Id;
    }
    [DataContract] public sealed class LastNightNativeView
    {
        [DataMember] public long Revision;
        [DataMember] public string Status = "idle", Error = "", Detail = "";
        [DataMember] public string Account = "", Player = "", Instance = "";
        [DataMember] public int ProcessId;
        [DataMember] public long ProcessStartTicks;
        [DataMember] public bool Dispatched, SaveInFlight, NetworkBusy;
        // Only an accepted native response supplies ModeJson. An empty server
        // configuration is valid; an absent response must not be projected.
        [DataMember] public string ModeJson = "", ModeKey = "", InventoryKey = "", RulesKey = "";
        [DataMember] public string InventoryJson = "";
        [DataMember] public string RulesGzip = "";
        // Optional presentation metadata is deliberately outside planning hashes.
        [DataMember] public LastNightNativeName[] Names = new LastNightNativeName[0];
        [DataMember] public string NameError = "";
        // Optional independent native panel reference; not a planning input or
        // a prerequisite for calculation/save if this diagnostic role changes.
        [DataMember] public string ReferencePanelsJson = "", ReferencePanelsError = "";
    }

    [DataContract] public sealed class LastNightNativeMainOptionSwitch
    {
        [DataMember] public long Equipment;
        [DataMember] public int GroupId, FromOptionId, ToOptionId;
    }

    [DataContract] public sealed class LastNightNativeSaveRequest
    {
        [DataMember] public string ModeKey = "", InventoryKey = "", RulesKey = "", TargetJson = "";
        [DataMember] public LastNightNativeMainOptionSwitch[] MainOptions = new LastNightNativeMainOptionSwitch[0];
    }

    public static class LastNightTransfer
    {
        public const int MaxCommandChars = 131072;
        public const int MaxCatalogBytes = 64 * 1024 * 1024;
        public static string PackCatalog(string json)
        {
            byte[] bytes = Encoding.UTF8.GetBytes(json);
            if (bytes.Length > MaxCatalogBytes) throw new InvalidDataException("lastnight.catalog_too_large");
            using (var output = new MemoryStream())
            {
                using (var gzip = new GZipStream(output, CompressionLevel.Fastest, true)) gzip.Write(bytes, 0, bytes.Length);
                if (output.Length > 6 * 1024 * 1024) throw new InvalidDataException("lastnight.catalog_too_large");
                return Convert.ToBase64String(output.ToArray());
            }
        }
        public static string UnpackCatalog(string packed)
        {
            if (packed == null || packed.Length > 8 * 1024 * 1024) throw new InvalidDataException("lastnight.catalog_too_large");
            using (var input = new MemoryStream(Convert.FromBase64String(packed)))
            using (var gzip = new GZipStream(input, CompressionMode.Decompress))
            using (var output = new MemoryStream())
            {
                byte[] buffer = new byte[8192]; int count;
                while ((count = gzip.Read(buffer, 0, buffer.Length)) != 0)
                {
                    if (output.Length + count > MaxCatalogBytes) throw new InvalidDataException("lastnight.catalog_too_large");
                    output.Write(buffer, 0, count);
                }
                return new UTF8Encoding(false, true).GetString(output.ToArray());
            }
        }
        public static long[] Encode(LastNightNativeSaveRequest value)
        {
            Validate(value);
            using (var stream = new MemoryStream())
            {
                new DataContractJsonSerializer(typeof(LastNightNativeSaveRequest)).WriteObject(stream, value);
                var text = Encoding.UTF8.GetString(stream.ToArray());
                if (text.Length > MaxCommandChars) throw new InvalidDataException("lastnight.save_too_large");
                return text.Select(c => (long)c).ToArray();
            }
        }
        public static LastNightNativeSaveRequest Decode(long[] values)
        {
            if (values == null || values.Length == 0 || values.Length > MaxCommandChars || values.Any(v => v < 0 || v > char.MaxValue))
                throw new InvalidDataException("lastnight.save_input_invalid");
            using (var stream = new MemoryStream(Encoding.UTF8.GetBytes(new string(values.Select(v => (char)v).ToArray()))))
            {
                var value = (LastNightNativeSaveRequest)new DataContractJsonSerializer(typeof(LastNightNativeSaveRequest)).ReadObject(stream);
                Validate(value); return value;
            }
        }
        static void Validate(LastNightNativeSaveRequest value)
        {
            if (value == null || !Key(value.ModeKey) || !Key(value.InventoryKey) || !Key(value.RulesKey) || string.IsNullOrEmpty(value.TargetJson))
                throw new InvalidDataException("lastnight.save_input_invalid");
            if (value.MainOptions == null) value.MainOptions = new LastNightNativeMainOptionSwitch[0];
            if (value.MainOptions.Length > 20)
                throw new InvalidDataException("lastnight.save_input_invalid");
            for (int i = 0; i < value.MainOptions.Length; i++)
            {
                var sw = value.MainOptions[i];
                if (sw == null || sw.Equipment <= 0 || sw.GroupId <= 0 || !IsOffensivePair(sw.FromOptionId, sw.ToOptionId))
                    throw new InvalidDataException("lastnight.save_input_invalid");
                for (int j = 0; j < i; j++)
                    if (value.MainOptions[j].Equipment == sw.Equipment)
                        throw new InvalidDataException("lastnight.save_input_invalid");
            }
        }
        static bool IsOffensivePair(int a, int b)
        {
            return (a == 3 && b == 4) || (a == 4 && b == 3) ||
                (a == 5 && b == 6) || (a == 6 && b == 5) ||
                (a == 9 && b == 10) || (a == 10 && b == 9);
        }
        static bool Key(string value) { return value != null && value.Length == 64 && value.All(c => c >= '0' && c <= '9' || c >= 'a' && c <= 'f'); }
    }
}
