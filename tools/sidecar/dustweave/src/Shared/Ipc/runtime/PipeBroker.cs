using System;
using System.IO;
using System.IO.Pipes;
using System.Collections.Generic;
using System.Diagnostics;
using System.Threading;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

namespace BD2.LocalIpc
{
    // In-process mailbox. Unity calls remain exclusively in each component's frame callback.
    // The delegate is stored in AppDomain data, so all dynamically loaded versions share one server.
    public static class PipeBroker
    {
        const string Key = "BD2.LocalIpc.Broker.v1";
        const int Revision = 11; // Direct in-process mailbox fast-path, cached SDDL descriptor, throttled eviction, channel activity stats.
        const int MaximumEntries = 2048, MaximumBytes = 64 * 1024 * 1024;
        static readonly char[] InvalidNameChars = new[] { '/', '\\', ':' };
        static readonly byte[] Empty = new byte[0];
        static readonly object sddlSync = new object();
        static IntPtr cachedDescriptor;
        static volatile Func<string, string, byte[], byte[]> cachedDispatch;
        static Func<string, string, string, string, byte[], byte[]> cachedLocal;
        static Func<string, string, byte[]> cachedPeek;
        static Func<string, int, long> cachedStat;
        sealed class Entry { internal byte[] Value; internal DateTime At; }
        sealed class ChannelState
        {
            internal string Generation = Wire.Nonce(), Ticket = "", Fingerprint;
            internal bool Revoked, Ready;
            internal HashSet<string> Names, Prefixes;
            internal Dictionary<string, Entry> Values = new Dictionary<string, Entry>(StringComparer.OrdinalIgnoreCase);
            internal int Bytes, ExpirableCount;
            internal long WriteSequence, LastRemoteAccessTicks, NextEvictTicks;
            internal static bool IsExpirable(string key)
            {
                return key.StartsWith("receipt-", StringComparison.OrdinalIgnoreCase)
                    || key.StartsWith("receipts~", StringComparison.OrdinalIgnoreCase)
                    || key.StartsWith("events~", StringComparison.OrdinalIgnoreCase);
            }
            internal bool Allows(string name)
            {
                if (name.IndexOfAny(InvalidNameChars) >= 0 || name.Length > 160) return false;
                if (Names.Contains(name)) return true;
                foreach (var prefix in Prefixes) if (name.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) return true;
                return false;
            }
            internal bool Writable(string name)
            {
                // This is a command mailbox, not a general remote filesystem. Snapshot/status
                // entries are runtime-owned. Read-only capture registers no input entries.
                var leaf = name.Substring(name.LastIndexOf('~') + 1);
                if (Names.Contains(name) && (leaf == "tool-inventory-request.json" || leaf == "plugin-tool-request.json")) return true;
                return Names.Contains(name) && (leaf == "control.json" || leaf == "config-control.json" || leaf == "ui-command.json" || leaf == "ui-observe" || leaf == "command.json" || leaf == "stop" || leaf == "pause" || leaf == "enabled-until.txt" || leaf == "execution-lease.json" || leaf == "run-command.json" || leaf == "layout-request.json" || leaf == "evidence-config.json" || leaf == "observation-request.json" || leaf == "catalog-request.json" || leaf == "legacy-observation" || leaf == "lease.json" || leaf == "startup-permit.json" || leaf == "guild-command.json" || leaf == "auto-defense-lease.json" || leaf == "settings-control.json" || leaf == "request.json" || leaf == "preview-request.json" || leaf == "mutation-request.json" || leaf == "native-save-capture-request.json" || leaf == "dice-lease.json" || leaf == "capture_settings.json" || leaf == "capture_settings.member.json" || leaf == "equipment_inventory.request" || leaf == "costume_inventory.request" || leaf == "monster_hunt_unified_inventory.request");
            }
        }
        sealed class Broker
        {
            readonly object sync = new object();
            readonly Dictionary<string, ChannelState> channels = new Dictionary<string, ChannelState>();
            readonly string endpoint;
            readonly object transportSync = new object();
            readonly HashSet<NamedPipeServerStream> serving = new HashSet<NamedPipeServerStream>();
            NamedPipeServerStream listening;
            Thread listener;
            volatile bool stopping;
            internal Broker(object saved = null)
            {
                LoadingTrace.Start();
                using (var p = Process.GetCurrentProcess()) endpoint = Wire.Endpoint(p.Id, p.StartTime.ToUniversalTime().Ticks);
                // Create the first instance synchronously: do not report success if another process owns the name.
                if(saved!=null)Import(saved);
                listening = Create(endpoint, true);
                listener = new Thread(Listen) { IsBackground = true, Name = "BD2 local IPC" }; listener.Start();
            }
            void Listen()
            {
                while (!stopping)
                {
                    NamedPipeServerStream pipe=null;
                    try
                    {
                        lock(transportSync){if(stopping)return;if(listening==null)listening=Create(endpoint,false);pipe=listening;}
                        pipe.WaitForConnection();
                        lock(transportSync){if(stopping){pipe.Dispose();return;}listening=null;serving.Add(pipe);}
                        var connected=pipe; pipe=null;
                        ThreadPool.QueueUserWorkItem(_ => {try{Serve(connected);}finally{lock(transportSync)serving.Remove(connected);}});
                    }
                    catch(Exception){if(stopping)return;lock(transportSync){if(pipe!=null)pipe.Dispose();if(listening==pipe)listening=null;}Thread.Sleep(100);}
                }
            }
            internal void StopTransport()
            {
                stopping=true;
                lock(transportSync){if(listening!=null){listening.Dispose();listening=null;}foreach(var pipe in serving)try{pipe.Dispose();}catch{}}
                if(!listener.Join(2000))throw new IOException("Local communication is still stopping; reconnect after it finishes.");
            }
            internal object Export()
            {
                lock(sync){var saved=new Dictionary<string,object>();foreach(var pair in channels){var c=pair.Value;
                    var values=new Dictionary<string,object>();foreach(var entry in c.Values)values[entry.Key]=new object[]{entry.Value.Value,entry.Value.At.Ticks};
                    saved[pair.Key]=new object[]{c.Generation,c.Ticket,c.Fingerprint,c.Revoked,new List<string>(c.Names).ToArray(),new List<string>(c.Prefixes).ToArray(),values,c.Ready};
                }return saved;}
            }
            void Import(object saved)
            {
                foreach(var pair in (Dictionary<string,object>)saved){var data=(object[])pair.Value;
                    var c=new ChannelState{Generation=(string)data[0],Ticket=(string)data[1],Fingerprint=(string)data[2],Revoked=(bool)data[3],Ready=data.Length<8||(bool)data[7],Names=new HashSet<string>((string[])data[4],StringComparer.OrdinalIgnoreCase),Prefixes=new HashSet<string>((string[])data[5],StringComparer.OrdinalIgnoreCase)};
                    foreach(var entry in (Dictionary<string,object>)data[6]){var value=(object[])entry.Value;var bytes=(byte[])value[0];c.Values[entry.Key]=new Entry{Value=bytes,At=new DateTime((long)value[1],DateTimeKind.Utc)};c.Bytes+=bytes.Length;if(ChannelState.IsExpirable(entry.Key))c.ExpirableCount++;}
                    channels[pair.Key]=c;
                }
            }
            void Serve(NamedPipeServerStream pipe)
            {
                // A broken or stalled client cannot retain a worker/pipe indefinitely.
                using (pipe)
                using (var deadline = new Timer(_ => { try { pipe.Dispose(); } catch { } }, null, Wire.TimeoutMilliseconds, Timeout.Infinite))
                {
                    long trace=LoadingTrace.Begin("ipc.serve");
                    try { long read=LoadingTrace.Begin("ipc.read");var request = Wire.ReadFrame(pipe);LoadingTrace.End("ipc.read",read);var reply=Dispatch("request", "", request);long write=LoadingTrace.Begin("ipc.write");Wire.WriteFrame(pipe,reply);LoadingTrace.End("ipc.write",write); }
                    catch (Exception e) { LoadingTrace.Note("ipc-failure",e.GetType().Name); /* Listener remains usable. */ }
                    finally
                    {
                        LoadingTrace.End("ipc.serve",trace);
                        // A fast reply can finish before the acceptor creates its next
                        // instance. Keep the endpoint present before closing this one;
                        // otherwise WaitNamedPipe may report FILE_NOT_FOUND mid-run.
                        lock (transportSync)
                        {
                            if (!stopping && listening == null)
                                try { listening = Create(endpoint, false); }
                                catch (Exception) { /* Capacity/OS failure: the acceptor retains its bounded recovery loop. */ }
                        }
                    }
                }
            }
            internal byte[] Dispatch(string operation, string channel, byte[] input)
            {
                if (!LoadingTrace.Enabled) return DispatchCore(operation, channel, input);
                long trace = LoadingTrace.Begin("ipc.dispatch." + operation);
                try { return DispatchCore(operation, channel, input); }
                finally { LoadingTrace.End("ipc.dispatch." + operation, trace); }
            }
            internal byte[] Local(string channel, string generation, string verb, string name, byte[] value)
            {
                if (!LoadingTrace.Enabled) return LocalCore(channel, generation, verb, name, value);
                long trace = LoadingTrace.Begin("ipc.dispatch.local");
                try { return LocalCore(channel, generation, verb, name, value); }
                finally { LoadingTrace.End("ipc.dispatch.local", trace); }
            }
            byte[] LocalCore(string channel, string generation, string verb, string name, byte[] value)
            {
                lock (sync)
                {
                    ChannelState state;
                    if (!channels.TryGetValue(channel, out state) || state.Generation != generation) return null;
                    return Access(state, verb, name, value ?? Empty);
                }
            }
            internal byte[] Peek(string channel, string name)
            {
                lock (sync)
                {
                    ChannelState state;
                    if (!channels.TryGetValue(channel, out state)) return null;
                    return Access(state, "read", name, Empty);
                }
            }
            internal long Stat(string channel, int kind)
            {
                lock (sync)
                {
                    ChannelState state;
                    if (!channels.TryGetValue(channel, out state)) return 0;
                    return kind == 0 ? state.WriteSequence : state.LastRemoteAccessTicks;
                }
            }
            byte[] DispatchCore(string operation, string channel, byte[] input)
            {
                lock (sync)
                {
                    if (operation == "register")
                    {
                        using (var r = new BinaryReader(new MemoryStream(input)))
                        {
                            var c = new ChannelState { Fingerprint = r.ReadString(), Names = new HashSet<string>(StringComparer.OrdinalIgnoreCase), Prefixes = new HashSet<string>(StringComparer.OrdinalIgnoreCase) };
                            foreach (var n in r.ReadString().Split('|')) if (n.Length > 0) { if(n.EndsWith("*",StringComparison.Ordinal)) c.Prefixes.Add(n.Substring(0,n.Length-1)); else c.Names.Add(n); }
                            foreach (var n in r.ReadString().Split('|')) if (n.Length > 0) c.Prefixes.Add(n);
                            c.Ready=r.ReadBoolean();Wire.End(r); channels[channel] = c; return System.Text.Encoding.UTF8.GetBytes(c.Generation);
                        }
                    }
                    ChannelState state;
                    if(operation=="activate"){
                        if(channels.TryGetValue(channel,out state)&&System.Text.Encoding.UTF8.GetString(input)==state.Generation&&!state.Revoked)state.Ready=true;
                        return new byte[0];
                    }
                    if (operation == "revoke")
                    {
                        if (channels.TryGetValue(channel, out state) && System.Text.Encoding.UTF8.GetString(input) == state.Generation)
                        {
                            state.Revoked = true; state.Ticket = "";
                            foreach (var name in new List<string>(state.Values.Keys)) if (state.Writable(name)) Remove(state, name);
                        }
                        return new byte[0];
                    }
                    if(operation=="peek"){
                        if(!channels.TryGetValue(channel,out state))return null;
                        return Access(state,"read",System.Text.Encoding.UTF8.GetString(input),new byte[0]);
                    }
                    if (operation == "local")
                    {
                        using (var r = new BinaryReader(new MemoryStream(input)))
                        {
                            string generation = r.ReadString(), verb = r.ReadString(), name = r.ReadString(); byte[] value = Wire.ReadBytes(r); Wire.End(r);
                            if (!channels.TryGetValue(channel, out state) || state.Generation != generation) return null;
                            // Old engines may finish a callback after retirement. They cannot write into the new generation.
                            return Access(state, verb, name, value);
                        }
                    }
                    if (operation != "request") throw new InvalidDataException("Unknown local IPC operation");
                    try
                    {
                        using (var r = new BinaryReader(new MemoryStream(input)))
                        {
                            if (r.ReadInt32() != Wire.Version) return Reply("protocol", "", "", new byte[0]);
                            string verb = r.ReadString(); channel = r.ReadString();
                            string generation = r.ReadString(), ticket = r.ReadString(), name = r.ReadString(); byte[] value = Wire.ReadBytes(r); Wire.End(r);
                            if (!channels.TryGetValue(channel, out state)) return Reply("missing", "", "", new byte[0]);
                            if (verb == "info") return Reply(state.Revoked ? "revoked" : state.Ready ? "ok" : "waiting", state.Generation, "", System.Text.Encoding.UTF8.GetBytes(state.Fingerprint));
                            if (state.Revoked && verb != "read" && verb != "list") return Reply("revoked", state.Generation, "", new byte[0]);
                            if (verb == "open")
                            {
                                if(!state.Ready)return Reply("waiting",state.Generation,"",new byte[0]);
                                if (name != state.Fingerprint) return Reply("version", state.Generation, "", new byte[0]);
                                state.Ticket = Wire.Nonce();
                                state.LastRemoteAccessTicks = DateTime.UtcNow.Ticks;
                                // Explicit ownership change invalidates a previous window's commands/lease.
                                foreach (var key in new List<string>(state.Values.Keys)) if (state.Writable(key)&&key!="settings-control.json"&&key!="evidence-config.json"&&key!="capture_settings.json"&&key!="capture_settings.member.json") Remove(state, key);
                                return Reply("ok", state.Generation, state.Ticket, Empty);
                            }
                            if (verb != "read" && verb != "list" && (generation != state.Generation || ticket.Length == 0 || ticket != state.Ticket))
                                return Reply("revoked", state.Generation, "", Empty);
                            if ((verb == "read" || verb == "list") && ticket.Length > 0 && (state.Revoked || ticket != state.Ticket)) return Reply("revoked", state.Generation, "", Empty);
                            if ((verb == "read" || verb == "list") && generation.Length > 0 && generation != state.Generation) return Reply("revoked", state.Generation, "", Empty);
                            if (verb != "read" && verb != "list" && !state.Writable(name)) return Reply("read-only", state.Generation, "", Empty);
                            state.LastRemoteAccessTicks = DateTime.UtcNow.Ticks;
                            var result = Access(state, verb, name, value);
                            return Reply(result == null ? "empty" : "ok", state.Generation, "", result ?? Empty);
                        }
                    }
                    catch (InvalidDataException) { return Reply("invalid", "", "", new byte[0]); }
                    catch (EndOfStreamException) { return Reply("invalid", "", "", new byte[0]); }
                }
            }
            static byte[] Access(ChannelState c, string verb, string name, byte[] value)
            {
                if(verb=="list"){
                    if(name.IndexOfAny(InvalidNameChars)>=0)throw new InvalidDataException("Invalid entry prefix");
                    var result=new List<string>();foreach(var key in c.Values.Keys)if(key.StartsWith(name,StringComparison.OrdinalIgnoreCase))result.Add(key);
                    return Wire.Encode(w=>{w.Write(result.Count);foreach(var key in result)w.Write(key);});
                }
                if (!c.Allows(name)) throw new InvalidDataException("Unknown IPC channel entry: " + name);
                Entry entry;
                if (verb == "exists") return c.Values.ContainsKey(name) ? Empty : null;
                if (verb == "read") return c.Values.TryGetValue(name, out entry) ? entry.Value : null;
                if (verb == "take") { if(!c.Values.TryGetValue(name,out entry))return null; var taken=entry.Value;Remove(c,name);return taken; }
                if(verb=="delete-if"){if(!c.Values.TryGetValue(name,out entry))return null;if(entry.Value.Length!=value.Length)return null;for(int i=0;i<value.Length;i++)if(entry.Value[i]!=value[i])return null;Remove(c,name);return Empty;}
                if (verb == "delete") { Remove(c, name); return Empty; }
                if (verb != "write" && verb != "create") throw new InvalidDataException("Unknown IPC verb");
                if (verb == "create" && c.Values.ContainsKey(name)) throw new InvalidDataException("IPC command is already pending");
                if (value.Length > MaximumBytes) throw new InvalidDataException("IPC value too large");
                // Evict old receipts only; never silently discard a pending command or current snapshot.
                var now = DateTime.UtcNow;
                long nowTicks = now.Ticks;
                if (c.ExpirableCount > 0 && (nowTicks >= c.NextEvictTicks || c.Values.Count >= MaximumEntries - 16))
                {
                    c.NextEvictTicks = nowTicks + TimeSpan.FromSeconds(5).Ticks;
                    List<string> expired = null;
                    foreach (var pair in c.Values)
                    {
                        var key = pair.Key;
                        if (((key.StartsWith("receipt-", StringComparison.OrdinalIgnoreCase) || key.StartsWith("receipts~", StringComparison.OrdinalIgnoreCase)) && now - pair.Value.At > TimeSpan.FromMinutes(4))
                            || (key.StartsWith("events~", StringComparison.OrdinalIgnoreCase) && now - pair.Value.At > TimeSpan.FromMinutes(2)))
                        {
                            if (expired == null) expired = new List<string>();
                            expired.Add(key);
                        }
                    }
                    if (expired != null) foreach (var key in expired) Remove(c, key);
                }
                bool existed = c.Values.TryGetValue(name, out entry);
                int previous = existed ? entry.Value.Length : 0;
                if (c.Bytes - previous + value.Length > MaximumBytes || (!existed && c.Values.Count >= MaximumEntries)) throw new InvalidDataException("IPC mailbox capacity exceeded");
                if (existed) { entry.Value = value; entry.At = now; }
                else { c.Values[name] = new Entry { Value = value, At = now }; if (ChannelState.IsExpirable(name)) c.ExpirableCount++; }
                c.Bytes += value.Length - previous; c.WriteSequence++; return Empty;
            }
            static void Remove(ChannelState c, string name) { Entry old; if (c.Values.TryGetValue(name, out old)) { c.Bytes -= old.Value.Length; c.Values.Remove(name); if (ChannelState.IsExpirable(name)) c.ExpirableCount = Math.Max(0, c.ExpirableCount - 1); c.WriteSequence++; } }
        }
        internal static byte[] Reply(string status, string generation, string ticket, byte[] value)
        { return Wire.Encode(w => { w.Write(status); w.Write(generation); w.Write(ticket); Wire.Bytes(w, value); }); }
        static void EnsureBroker()
        {
            var current = AppDomain.CurrentDomain.GetData(Key) as Func<string, string, byte[], byte[]>;
            if (current != null && ReferenceEquals(current, cachedDispatch)) return;
            LoadingTrace.Start();
            lock (AppDomain.CurrentDomain)
            {
                var existing = AppDomain.CurrentDomain.GetData(Key) as Func<string, string, byte[], byte[]>;
                var revision = AppDomain.CurrentDomain.GetData(Key + ".revision");
                if (existing != null && revision != null && (int)revision >= Revision)
                {
                    cachedLocal = AppDomain.CurrentDomain.GetData(Key + ".local") as Func<string, string, string, string, byte[], byte[]>;
                    cachedPeek = AppDomain.CurrentDomain.GetData(Key + ".peek") as Func<string, string, byte[]>;
                    cachedStat = AppDomain.CurrentDomain.GetData(Key + ".stat") as Func<string, int, long>;
                    cachedDispatch = existing;
                    return;
                }
                object saved = null;
                if (existing != null)
                {
                    var stop = AppDomain.CurrentDomain.GetData(Key + ".stop") as Action;
                    var export = AppDomain.CurrentDomain.GetData(Key + ".export") as Func<object>;
                    if (stop == null || export == null) throw new IOException("An older communication component has no hot-transfer interface. Stop that component before reconnecting.");
                    stop(); saved = export();
                }
                var broker = new Broker(saved);
                Func<string, string, byte[], byte[]> next = broker.Dispatch;
                Func<string, string, string, string, byte[], byte[]> local = broker.Local;
                Func<string, string, byte[]> peek = broker.Peek;
                Func<string, int, long> stat = broker.Stat;
                AppDomain.CurrentDomain.SetData(Key + ".local", local);
                AppDomain.CurrentDomain.SetData(Key + ".peek", peek);
                AppDomain.CurrentDomain.SetData(Key + ".stat", stat);
                AppDomain.CurrentDomain.SetData(Key + ".stop", (Action)broker.StopTransport);
                AppDomain.CurrentDomain.SetData(Key + ".export", (Func<object>)broker.Export);
                AppDomain.CurrentDomain.SetData(Key + ".revision", Revision);
                AppDomain.CurrentDomain.SetData(Key, next);
                cachedLocal = local; cachedPeek = peek; cachedStat = stat; cachedDispatch = next;
            }
        }
        static Func<string, string, byte[], byte[]> Dispatch { get { EnsureBroker(); return cachedDispatch; } }
        public static byte[] ReadCurrent(string root, string name)
        {
            EnsureBroker();
            var peek = cachedPeek;
            if (peek != null) return peek(Wire.Channel(root), name);
            return cachedDispatch("peek", Wire.Channel(root), System.Text.Encoding.UTF8.GetBytes(name));
        }
        public static RuntimeChannel Register(string root, string fingerprint, string names, string prefixes, bool ready = true)
        {
            EnsureBroker();
            string key = Wire.Channel(root);
            var result = cachedDispatch("register", key, Wire.Encode(w => { w.Write(fingerprint); w.Write(names); w.Write(prefixes); w.Write(ready); }));
            return new RuntimeChannel(key, System.Text.Encoding.UTF8.GetString(result),
                (verb, id, bytes) => { EnsureBroker(); return cachedDispatch(verb, id, bytes); },
                (ch, gen, verb, name, value) => { EnsureBroker(); var loc = cachedLocal; return loc != null ? loc(ch, gen, verb, name, value) : cachedDispatch("local", ch, Wire.Encode(w => { w.Write(gen); w.Write(verb); w.Write(name); Wire.Bytes(w, value ?? Empty); })); },
                (ch, kind) => { EnsureBroker(); var st = cachedStat; return st != null ? st(ch, kind) : 0; });
        }
        [StructLayout(LayoutKind.Sequential)] struct SecurityAttributes { public int Length; public IntPtr Descriptor; public int Inherit; }
        [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool ConvertStringSecurityDescriptorToSecurityDescriptor(string sddl, uint revision, out IntPtr descriptor, out uint size);
        [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr pointer);
        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern SafePipeHandle CreateNamedPipe(string name, uint mode, uint pipeMode, uint instances, uint output, uint input, uint timeout, ref SecurityAttributes security);
        [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
        [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
        [DllImport("advapi32.dll",SetLastError=true)] static extern bool OpenProcessToken(IntPtr process,uint access,out IntPtr token);
        [DllImport("advapi32.dll",SetLastError=true)] static extern bool GetTokenInformation(IntPtr token,int kind,IntPtr buffer,int length,out int required);
        [DllImport("advapi32.dll",CharSet=CharSet.Unicode,SetLastError=true)] static extern bool ConvertSidToStringSid(IntPtr sid,out IntPtr value);
        static string CurrentSid(){
            IntPtr token;if(!OpenProcessToken(GetCurrentProcess(),8,out token))throw new System.ComponentModel.Win32Exception();
            try{int size;GetTokenInformation(token,1,IntPtr.Zero,0,out size);if(size<=0||size>65536)throw new System.ComponentModel.Win32Exception();
                var buffer=Marshal.AllocHGlobal(size);try{if(!GetTokenInformation(token,1,buffer,size,out size))throw new System.ComponentModel.Win32Exception();
                    IntPtr text;if(!ConvertSidToStringSid(Marshal.ReadIntPtr(buffer),out text))throw new System.ComponentModel.Win32Exception();
                    try{return Marshal.PtrToStringUni(text);}finally{LocalFree(text);}
                }finally{Marshal.FreeHGlobal(buffer);}
            }finally{CloseHandle(token);}
        }
        static IntPtr GetDescriptor()
        {
            var descriptor = cachedDescriptor;
            if (descriptor != IntPtr.Zero) return descriptor;
            lock (sddlSync)
            {
                if (cachedDescriptor != IntPtr.Zero) return cachedDescriptor;
                // Same account and SYSTEM only. Medium integrity permits a normal desktop to
                // communicate with its elevated game. Remote clients are rejected by Windows.
                string sddl = "D:P(A;;GA;;;" + CurrentSid() + ")(A;;GA;;;SY)S:(ML;;NW;;;ME)";
                uint size;
                if (!ConvertStringSecurityDescriptorToSecurityDescriptor(sddl, 1, out descriptor, out size)) throw new System.ComponentModel.Win32Exception();
                cachedDescriptor = descriptor;
                return descriptor;
            }
        }
        static NamedPipeServerStream Create(string endpoint, bool first)
        {
            var security = new SecurityAttributes { Length = Marshal.SizeOf(typeof(SecurityAttributes)), Descriptor = GetDescriptor() };
            var handle = CreateNamedPipe("\\\\.\\pipe\\" + endpoint, 3u | 0x40000000u | (first ? 0x00080000u : 0u), 8u, 16, 65536, 65536, 0, ref security);
            if (handle.IsInvalid) { int error = Marshal.GetLastWin32Error(); handle.Dispose(); throw new System.ComponentModel.Win32Exception(error); }
            try { return new NamedPipeServerStream(PipeDirection.InOut, true, false, handle); } catch { handle.Dispose(); throw; }
        }
    }
    public sealed class RuntimeChannel
    {
        static readonly byte[] Empty = new byte[0];
        readonly string channel, generation;
        readonly Func<string, string, byte[], byte[]> dispatch;
        readonly Func<string, string, string, string, byte[], byte[]> local;
        readonly Func<string, int, long> stat;
        internal RuntimeChannel(string channel, string generation, Func<string, string, byte[], byte[]> dispatch, Func<string, string, string, string, byte[], byte[]> local = null, Func<string, int, long> stat = null)
        { this.channel = channel; this.generation = generation; this.dispatch = dispatch; this.local = local; this.stat = stat; }
        byte[] Call(string verb, string name, byte[] value)
        {
            if (local != null) return local(channel, generation, verb, name, value);
            return dispatch("local", channel, Wire.Encode(w => { w.Write(generation); w.Write(verb); w.Write(name); Wire.Bytes(w, value); }));
        }
        public bool Exists(string name) { return Call("exists", name, Empty) != null; }
        public long WriteSequence { get { return stat != null ? stat(channel, 0) : 0; } }
        public long LastRemoteAccessTicks { get { return stat != null ? stat(channel, 1) : 0; } }
        public byte[] Read(string name) { return Call("read", name, Empty); }
        public byte[] Take(string name) { return Call("take", name, Empty); }
        public void Write(string name, byte[] value) { Call("write", name, value ?? Empty); }
        public void Delete(string name) { Call("delete", name, Empty); }
        public void Activate(){dispatch("activate",channel,System.Text.Encoding.UTF8.GetBytes(generation));}
        public void Revoke() { dispatch("revoke", channel, System.Text.Encoding.UTF8.GetBytes(generation)); }
    }
}
