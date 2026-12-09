using System;
using System.IO;
using System.Collections.Generic;

namespace BD2.LocalIpc
{
    public static class RuntimeFiles
    {
        static string root, rootPrefix;
        static HashSet<string> names;
        static string[] prefixes = new string[0];
        static RuntimeChannel channel;
        public static void Start(string dataRoot, string fingerprint, string liveNames)
        {
            root = Path.GetFullPath(dataRoot).TrimEnd('\\', '/');
            rootPrefix = root + Path.DirectorySeparatorChar;
            names = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            var list = new List<string>();
            foreach (var entry in liveNames.Split('|'))
            {
                if (entry.Length == 0) continue;
                names.Add(entry);
                if (entry.EndsWith("*", StringComparison.Ordinal)) list.Add(entry.Substring(0, entry.Length - 1));
            }
            prefixes = list.ToArray();
            channel = PipeBroker.Register(root, fingerprint, liveNames, "", false);
        }
        static string Name(string path)
        {
            if (root == null || string.IsNullOrEmpty(path)) return null;
            if (!path.StartsWith(rootPrefix, StringComparison.OrdinalIgnoreCase)
                || path.IndexOf("..", rootPrefix.Length, StringComparison.Ordinal) >= 0
                || path.IndexOf('/', rootPrefix.Length) >= 0
                || path.IndexOf("\\\\", rootPrefix.Length, StringComparison.Ordinal) >= 0
                || path.IndexOf("\\.", rootPrefix.Length, StringComparison.Ordinal) >= 0)
            {
                path = Path.GetFullPath(path);
                if (!path.StartsWith(rootPrefix, StringComparison.OrdinalIgnoreCase)) return null;
            }
            var relative = path.Substring(rootPrefix.Length);
            var name = relative.IndexOf('\\') < 0 && relative.IndexOf('/') < 0 ? relative : relative.Replace('\\', '~').Replace('/', '~');
            if (names.Contains(name)) return name;
            for (int i = 0; i < prefixes.Length; i++) if (name.StartsWith(prefixes[i], StringComparison.OrdinalIgnoreCase)) return name;
            return null;
        }
        public static bool Write(string path, byte[] bytes)
        { var name = Name(path); if (name == null) return false; channel.Write(name, bytes); return true; }
        public static byte[] Read(string path)
        { var name = Name(path); if (name == null || channel == null) return null; return channel.Read(name); }
        public static bool Exists(string path)
        { var name = Name(path); return name != null && channel != null && channel.Exists(name); }
        public static long WriteSequence { get { return channel == null ? 0 : channel.WriteSequence; } }
        public static long LastRemoteAccessTicks { get { return channel == null ? 0 : channel.LastRemoteAccessTicks; } }
        public static void Activate(){if(channel!=null)channel.Activate();}
        public static void Revoke() { if (channel != null) channel.Revoke(); }
        public static bool TryClaim(string id,long expires)
        {
            lock(AppDomain.CurrentDomain){const string key="BD2.LocalIpc.Claims.v1";
                var claims=AppDomain.CurrentDomain.GetData(key) as Dictionary<string,long>;
                if(claims==null){claims=new Dictionary<string,long>();AppDomain.CurrentDomain.SetData(key,claims);}
                var now=DateTime.UtcNow.Ticks;
                List<string> expired = null;
                foreach (var pair in claims) if (pair.Value < now) { if (expired == null) expired = new List<string>(); expired.Add(pair.Key); }
                if (expired != null) for (int i = 0; i < expired.Count; i++) claims.Remove(expired[i]);
                var name=Wire.Channel(root)+":"+id;if(claims.ContainsKey(name))return false;
                if(claims.Count>=10000)throw new IOException("Too many pending command identities");
                claims[name]=Math.Max(expires,now+TimeSpan.FromMinutes(10).Ticks);return true;
            }
        }
        public static bool Handles(string path) { return Name(path) != null; }
        public static byte[] Take(string path) { var name=Name(path);return name==null||channel==null?null:channel.Take(name); }
    }
}
