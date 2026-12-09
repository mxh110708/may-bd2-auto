using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using Google.Protobuf;
using Proto.Net;
using Proto.Design.common;
using Dustweave.LastNight.Native;

namespace BD2Daily.Live
{
    // No battle start, regular equip/unequip or default team initialization.
    // All entry points are dispatched through the host's existing live lease.
    internal static class LastNightNative
    {
        static LastNightNativeView state = new LastNightNativeView();
        static LastNightBindings binding;
        static Command owner;
        static DateTime deadline;
        static bool Pending { get { return state.Status == "reading" || state.Status == "saving"; } }
        static bool Actor(Command command)
        {
            var frame = Bridge.CurrentFrame;
            return command != null && frame != null && frame.ProcessId == command.ProcessId && frame.ProcessStartTicks == command.ProcessStartTicks &&
                frame.Instance == command.Instance && frame.AccountKey == command.AccountKey && frame.PlayerKey == command.PlayerKey;
        }
        static bool SafeNetworkBusy()
        {
            try
            {
                if (binding == null) binding = new LastNightBindings();
                return !binding.Protocol.NetworkIdle;
            }
            catch { return false; }
        }
        internal static LastNightNativeView Capture()
        {
            if (owner != null && !Actor(owner)) { state = new LastNightNativeView { Revision = state.Revision + 1 }; owner = null; }
            if (Pending && DateTime.UtcNow >= deadline) Fail(new TimeoutException("lastnight.read_again"));
            state.NetworkBusy = SafeNetworkBusy();
            return state;
        }
        internal static string Preflight(Command command)
        {
            Capture();
            if (Pending || !Actor(command) || !Bridge.DailyActionsActive) return "lastnight.read_again";
            try
            {
                if (binding == null) binding = new LastNightBindings();
                if (!binding.Protocol.NetworkIdle) return "lastnight.network_busy";
                return "";
            }
            catch (Exception error) { return error.GetBaseException().Message; }
        }
        static bool Current(LastNightNativeView expected, Command command)
        { return state == expected && Pending && Actor(command) && Bridge.DailyActionsActive && DateTime.UtcNow < deadline; }
        static void Fail(Exception error)
        {
            state.Status = state.Dispatched ? "uncertain" : "failed";
            state.Error = error.GetBaseException().Message;
            string detail = error.ToString(); state.Detail = detail.Substring(0, Math.Min(4096, detail.Length));
        }
        static void Callback(LastNightNativeView expected, Command command, Action action)
        {
            if (!Current(expected, command)) { if (state == expected && Pending) Fail(new InvalidOperationException("lastnight.session_changed")); return; }
            try { action(); } catch (Exception error) { Fail(error); }
        }
        internal static void Execute(Command command)
        {
            Capture();
            if (Pending || !Actor(command) || !Bridge.DailyActionsActive) throw new InvalidOperationException("lastnight.read_again");
            if (binding == null) binding = new LastNightBindings();
            if (!binding.Protocol.NetworkIdle) throw new InvalidOperationException("lastnight.network_busy");
            bool save = command.Kind == "lastnight_save";
            var request = save ? LastNightTransfer.Decode(command.Items) : null;
            var target = save ? JsonParser.Default.Parse<TotalWarDeckInfoResponse>(request.TargetJson) : null;
            var expected = new LastNightNativeView { Revision = state.Revision + 1, Status = save ? "saving" : "reading",
                Account = command.AccountKey, Player = command.PlayerKey, Instance = command.Instance,
                ProcessId = command.ProcessId, ProcessStartTicks = command.ProcessStartTicks };
            state = expected; owner = command; deadline = DateTime.UtcNow.AddSeconds(75);
            try { Read(expected, command, actual =>
            {
                binding.Observe(expected, actual);
                if (!save) { expected.Status = "ready"; return; }
                bool hasMainOptions = request.MainOptions != null && request.MainOptions.Length > 0;
                if ((hasMainOptions ? 1 : 0) != command.Value) throw new InvalidOperationException("lastnight.save_input_invalid");
                if (expected.ModeKey != request.ModeKey) throw new InvalidOperationException("lastnight.deck_changed");
                if (expected.RulesKey != request.RulesKey || !binding.InventoryMatches(expected.InventoryKey, request.InventoryKey, request.MainOptions))
                    throw new InvalidOperationException("lastnight.recalculate");
                binding.Validate(target, actual);
                List<KeyValuePair<LastNightNativeMainOptionSwitch, EquipDBInfo>> pendingSwitches = hasMainOptions
                    ? binding.ValidateMainOptions(request.MainOptions, target)
                    : new List<KeyValuePair<LastNightNativeMainOptionSwitch, EquipDBInfo>>();
                if (pendingSwitches.Count > 0 && binding.Protocol.ChangeMainOption == null)
                    throw new InvalidOperationException("lastnight.main_option_unavailable");
                var frame = Bridge.CurrentFrame;
                if (!Current(expected, command) || !LivePolicy.GameplayReady(frame) ||
                    !frame.Surfaces.Any(s => s.InputReady && (s.Type == "MenuUI" || s.Type == "TotalWarUI")) ||
                    frame.Surfaces.Any(s => s.Type.StartsWith("BattleUI", StringComparison.Ordinal) || s.Type == "BattleResultUI" || s.Popup && !LivePolicy.PassiveSurface(s.Type)))
                    throw new InvalidOperationException("lastnight.open_lobby");
                // This callback executes on the game thread immediately after
                // authoritative read and inventory validation, without yielding.
                expected.Dispatched = true; expected.SaveInFlight = true;
                Action finishReadback = () =>
                {
                    expected.SaveInFlight = false;
                    Read(expected, command, after =>
                    {
                        binding.Observe(expected, after);
                        if (LastNightBindings.ModeKey(after) != LastNightBindings.ModeKey(target) ||
                            (hasMainOptions && !binding.AllMainOptionsApplied(request.MainOptions)))
                            throw new InvalidOperationException("lastnight.readback_changed");
                        expected.Status = "saved";
                    });
                };
                Action<int> applyNext = null;
                applyNext = idx =>
                {
                    if (idx >= pendingSwitches.Count) { finishReadback(); return; }
                    var pair = pendingSwitches[idx];
                    binding.Protocol.ChangeMainOption.Invoke(null, new object[]
                    {
                        pair.Key.GroupId,
                        pair.Key.ToOptionId,
                        pair.Value,
                        (Action)(() => Callback(expected, command, () => applyNext(idx + 1)))
                    });
                };
                if (LastNightBindings.ModeKey(actual) == LastNightBindings.ModeKey(target) && pendingSwitches.Count > 0)
                {
                    applyNext(0);
                    return;
                }
                binding.Protocol.CombinedSave.Invoke(null, new object[] { target.DeckInfo.Select(r => r.Clone()).ToList(),
                    (Action)(() => Callback(expected, command, () => applyNext(0))),
                    target.ContentsItemInfo.Select(r => r.Clone()).ToList() });
            }); }
            catch (Exception error) { Fail(error); }
        }
        static void Read(LastNightNativeView expected, Command command, Action<TotalWarDeckInfoResponse> done)
        {
            binding.Protocol.Read(() => Current(expected, command), (bytes, code, error) =>
            {
                Callback(expected, command, () =>
                {
                    if (error != 0) throw new InvalidOperationException("lastnight.native_error:" + error);
                    if (bytes == null) throw new InvalidOperationException("lastnight.read_again");
                    done(TotalWarDeckInfoResponse.Parser.ParseFrom(bytes));
                });
                return error == 0;
            });
        }
    }

    internal sealed class LastNightBindings
    {
        internal readonly LastNightNativeProtocol Protocol;
        readonly FieldInfo[] inventories;
        readonly MethodInfo tableReader;
        readonly MethodInfo packTableReader;
        readonly PropertyInfo tableManager;
        readonly PropertyInfo accountStats;
        readonly MethodInfo worldEvents;
        readonly Type[] ruleTables;
        static readonly string[] InventoryNames = { "characters", "awake", "costume", "equipment" };
        // The rule identity is content-derived. A client assembly version alone
        // neither invalidates compatible plans nor makes changed tables safe.
        static readonly string[] RuleNames = { "TotalWarDefaultTable", "BattleDefaultTable", "BattlePowerTable", "CharTable", "CharGrowthTable", "CharAwakeTable",
            "CharLevelTable", "CharAwakeGrowthTable", "CharImprintTable", "CostumeNodeGroupTable",
            "CostumeTable", "CostumeNodeTable", "CostumeBurstTable", "SkillTable", "BuffTable", "BuffConditionTable", "BattleFieldBuffTable",
            "BuffImmuneGroupTable", "EquipmentTable", "EquipmentGrowthTable", "EquipmentRankTable", "EquipmentOptionTable", "WorldBuffTable" };
        internal LastNightBindings()
        {
            var assembly = typeof(UIBase).Assembly;
            var types = assembly.GetTypes();
            Protocol = new LastNightNativeProtocol(types, typeof(TotalWarDeckInfoRequest), typeof(TotalWarDeckSaveRequest), typeof(TotalWarDeckDBInfo), typeof(ContentsCharItemInfo),
                typeof(EquipMainOptChangeRequest), typeof(EquipDBInfo));
            var methods = types.SelectMany(t => t.GetMethods(BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly)).ToArray();
            worldEvents = methods.Single(m => m.ReturnType == typeof(List<EventScheduleDBInfo>) &&
                LastNightNativeProtocol.Args(m, typeof(Define_EventType)));
            var rows = new[] { typeof(CharDBInfo), typeof(CharAwakeDBInfo), typeof(CostumeDBInfo), typeof(EquipDBInfo) };
            var responses = new[] { typeof(CharInfoResponse), typeof(CharAwakeInfoResponse), typeof(CostumeInfoResponse), typeof(EquipInfoResponse) };
            inventories = rows.Select((row, i) => Inventory(methods, row, responses[i])).ToArray();
            var refresh = methods.Single(m => m.ReturnType == typeof(void) && LastNightNativeProtocol.Args(m, typeof(Action)) &&
                LastNightNativeProtocol.Members(m).Contains(typeof(AllCharRefreshRequest).GetConstructor(Type.EmptyTypes)));
            accountStats = refresh.DeclaringType.GetProperties(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.DeclaredOnly)
                .Single(p => p.PropertyType == typeof(List<PictorialBuffStatDBInfo>) && p.GetGetMethod(true) != null);
            tableReader = BD2Equipment.Live.NativeTableReader.Resolve(typeof(RawDataManager));
            packTableReader = typeof(RawDataManager).GetMethods(BindingFlags.Public | BindingFlags.Static | BindingFlags.Instance)
                .Single(m =>
                {
                    if (m.Name != tableReader.Name || !m.IsGenericMethodDefinition || m.GetGenericArguments().Length != 1) return false;
                    var p = m.GetParameters(); var common = tableReader.GetParameters();
                    return p.Length == 5 && p[0].ParameterType == common[0].ParameterType && Enum.IsDefined(p[0].ParameterType, "DB_PACK") &&
                        p[1].ParameterType == typeof(string) && p[2].ParameterType == typeof(int) && p[3].ParameterType == typeof(string) &&
                        p[4].ParameterType == common[3].ParameterType;
                });
            // The database handle check also needs the live manager even if a
            // future compatible table accessor becomes static.
            {
                var properties = new List<PropertyInfo>();
                for (Type t = typeof(RawDataManager); t != null; t = t.BaseType)
                    properties.AddRange(t.GetProperties(BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.DeclaredOnly)
                        .Where(p => p.PropertyType == typeof(RawDataManager) && p.GetIndexParameters().Length == 0 && p.GetGetMethod(true) != null));
                tableManager = properties.Single();
            }
            ruleTables = RuleNames.Select(n => assembly.GetType("Proto.Design.common." + n, true)).ToArray();
        }
        static FieldInfo Inventory(MethodInfo[] methods, Type row, Type response)
        {
            var getter = response.GetProperties().Single(p => p.PropertyType.IsGenericType && p.PropertyType.GetGenericArguments().Contains(row)).GetGetMethod();
            // Equipment uses the byte response overload; character inventories
            // use IMessage handlers. Scope inspection to native response roles
            // so unrelated UI/spreadsheet APIs are never resolved here.
            var readers = methods.Where(m => m.ReturnType == typeof(bool) &&
                (LastNightNativeProtocol.Args(m, typeof(IMessage), typeof(int), typeof(int)) ||
                 LastNightNativeProtocol.Args(m, typeof(byte[]), typeof(int), typeof(int))) &&
                LastNightNativeProtocol.Members(m).Contains(getter)).ToArray();
            Func<FieldInfo, bool> matchesRow = f => f.IsStatic && f.FieldType.IsGenericType &&
                f.FieldType.GetGenericTypeDefinition() == typeof(Dictionary<,>) && f.FieldType.GetGenericArguments()[1] == row;
            var direct = readers.SelectMany(LastNightNativeProtocol.Members).OfType<FieldInfo>().Where(matchesRow).Distinct().ToArray();
            if (direct.Length == 1) return direct[0];
            var handlers = readers.Where(m => m.ReturnType == typeof(bool) && LastNightNativeProtocol.Args(m, typeof(IMessage), typeof(int), typeof(int))).ToArray();
            var reached = new HashSet<MemberInfo>(); var visited = new HashSet<MethodInfo>();
            Action<MethodInfo, int> visit = null;
            visit = (m, depth) =>
            {
                if (!visited.Add(m)) return;
                foreach (var member in LastNightNativeProtocol.Members(m))
                {
                    reached.Add(member);
                    var call = member as MethodInfo;
                    if (depth < 4 && call != null && call.Module == m.Module && call.IsStatic) visit(call, depth + 1);
                }
            };
            foreach (var handler in handlers) visit(handler, 0);
            var matches = reached.OfType<FieldInfo>().Where(f => f.IsStatic && f.FieldType.IsGenericType &&
                f.FieldType.GetGenericTypeDefinition() == typeof(Dictionary<,>) && f.FieldType.GetGenericArguments()[1] == row).Distinct().ToArray();
            if (matches.Length != 1) throw new InvalidOperationException("lastnight.inventory_role_unavailable:" + row.Name + ":" + handlers.Length + ":" + matches.Length);
            return matches[0];
        }
        IEnumerable<IMessage> Table(Type type)
        {
            object manager = tableReader.IsStatic ? null : tableManager.GetValue(null, null);
            if (!tableReader.IsStatic && manager == null) throw new InvalidOperationException("lastnight.tables_unavailable");
            return ((IEnumerable)tableReader.MakeGenericMethod(type).Invoke(manager, BD2Equipment.Live.NativeTableReader.Arguments(tableReader, type.Name))).Cast<IMessage>();
        }
        T[] Inventory<T>(int index) where T : IMessage
        {
            var cache = inventories[index].GetValue(null) as IDictionary;
            if (cache == null) throw new InvalidOperationException("lastnight.inventory_unavailable");
            return cache.Values.Cast<T>().ToArray();
        }
        static string Hash(string text) { using (var hash = SHA256.Create()) return BitConverter.ToString(hash.ComputeHash(Encoding.UTF8.GetBytes(text))).Replace("-", "").ToLowerInvariant(); }
        static string Canonical(IEnumerable<IMessage> rows) { return string.Join("|", rows.Select(r => Convert.ToBase64String(r.ToByteArray())).OrderBy(s => s, StringComparer.Ordinal).ToArray()); }
        internal static IMessage PlanningRow(IMessage row)
        {
            // Current field HP, talent XP, UI sorting and lock markers do not
            // alter a Last Night plan. Keep only actual calculation inputs, so
            // unrelated gameplay does not invalidate a saved optimization.
            var character = row as CharDBInfo;
            if (character != null) return new CharDBInfo { InvenIndex = character.InvenIndex, Id = character.Id,
                Level = character.Level, ConnectPotentialCostume = character.ConnectPotentialCostume };
            var costume = row as CostumeDBInfo;
            if (costume != null)
            {
                var copy = new CostumeDBInfo { InvenIndex = costume.InvenIndex, Id = costume.Id, Level = costume.Level, BurstLevel = costume.BurstLevel };
                copy.PotentialId.Add(costume.PotentialId); return copy;
            }
            var equipment = row as EquipDBInfo;
            if (equipment != null) return new EquipDBInfo { InvenIndex = equipment.InvenIndex, UseChar = equipment.UseChar, BaseInfo = equipment.BaseInfo.Clone() };
            var awake = row as CharAwakeDBInfo;
            if (awake != null) return awake.Clone();
            throw new InvalidOperationException("lastnight.inventory_row_unsupported");
        }
        internal static string ModeKey(TotalWarDeckInfoResponse mode)
        {
            // Sequence of fighters matters. Backstage order and absent empty
            // equipment slots do not; normalize only those native equivalents.
            string front = string.Join("|", mode.DeckInfo.Where(d => d.PlayType == 0).Select(r => Convert.ToBase64String(r.ToByteArray())).ToArray());
            var items = mode.ContentsItemInfo.Select(row => { var copy = row.Clone(); copy.EquipInfo.Clear(); copy.EquipInfo.Add(row.EquipInfo.Where(e => e.EquipInvenIndex != 0).OrderBy(e => e.EquipType)); return (IMessage)copy; });
            return Hash(front + "\n" + Canonical(mode.DeckInfo.Where(d => d.PlayType != 0)) + "\n" + Canonical(items));
        }
        string BuildInventoryJson(Dictionary<long, int> equipmentMainOptionOverrides, out int packId)
        {
            var formatter = new JsonFormatter(new JsonFormatter.Settings(true));
            var components = new List<string>();
            for (int i = 0; i < inventories.Length; i++)
            {
                IEnumerable<IMessage> rows = Inventory<IMessage>(i).Select(r =>
                {
                    if (equipmentMainOptionOverrides != null && i == 3)
                    {
                        var eq = r as EquipDBInfo;
                        int overrideId;
                        if (eq != null && equipmentMainOptionOverrides.TryGetValue(eq.InvenIndex, out overrideId))
                        {
                            var copy = new EquipDBInfo { InvenIndex = eq.InvenIndex, UseChar = eq.UseChar, BaseInfo = eq.BaseInfo.Clone() };
                            if (copy.BaseInfo.MainOption.Count > 0) copy.BaseInfo.MainOption[0].Id = overrideId;
                            return (IMessage)copy;
                        }
                    }
                    return PlanningRow(r);
                });
                // Runtime modifier lookup takes the first buff ID across the
                // character's owned costume list. Preserve that native order;
                // canonical sorting is only safe for the other inventories.
                if (InventoryNames[i] != "costume") rows = rows.OrderBy(r => Convert.ToBase64String(r.ToByteArray()), StringComparer.Ordinal);
                components.Add("{\"name\":\"" + InventoryNames[i] + "\",\"rows\":[" + string.Join(",", rows.Select(r => formatter.Format(r)).ToArray()) + "]}");
            }
            var stats = accountStats.GetValue(null, null) as IList<PictorialBuffStatDBInfo>;
            if (stats == null) throw new InvalidOperationException("lastnight.account_stats_unavailable");
            // Preserve server order: the native stat reducer assigns the last
            // matching row, it does not sum duplicate account bonuses.
            string statJson = string.Join(",", stats.Select(s => "{\"category\":" + (int)s.BuffCategory + ",\"stat\":" + (int)s.StatType +
                ",\"value\":" + s.StatValue.ToString("R", System.Globalization.CultureInfo.InvariantCulture) + "}").ToArray());
            // Resolve the cartridge by its public protocol role, and read its
            // explicit database. Never use the user's currently open cartridge.
            var pack = Table(typeof(PackTable)).Cast<PackTable>().Single(p => p.PackType == (int)Define_PackType.PackTotalWar);
            packId = pack.Id;
            // Never query an absent/closed cartridge handle. The host's normal
            // cartridge route loads it; a subsequent scene change is retryable.
            if (!LastNightPackDatabase.IsOpen(tableManager.GetValue(null, null), pack.Id))
                throw new InvalidOperationException("lastnight.open_lobby");
            // This native selector applies the game's active-event rules. Use
            // the explicit TotalWar cartridge, never the current lobby/map.
            var events = worldEvents.Invoke(null, new object[] { Define_EventType.EventWorldBuff }) as List<EventScheduleDBInfo>;
            if (events == null) throw new InvalidOperationException("lastnight.inventory_unavailable:worldEvents");
            var world = events.FirstOrDefault(e => e.EventSubId == pack.Id);
            return "{\"components\":[" + string.Join(",", components.ToArray()) + "],\"accountStats\":[" + statJson +
                "],\"worldBuff\":{\"pack\":" + pack.Id + ",\"eventId\":" + (world == null ? 0 : world.EventId) + "}}";
        }
        internal bool InventoryMatches(string currentInventoryKey, string expectedInventoryKey, LastNightNativeMainOptionSwitch[] switches)
        {
            if (currentInventoryKey == expectedInventoryKey) return true;
            if (switches == null || switches.Length == 0) return false;
            var overrides = new Dictionary<long, int>();
            foreach (var sw in switches) overrides[sw.Equipment] = sw.FromOptionId;
            int ignored;
            return Hash(BuildInventoryJson(overrides, out ignored)) == expectedInventoryKey;
        }
        internal List<KeyValuePair<LastNightNativeMainOptionSwitch, EquipDBInfo>> ValidateMainOptions(LastNightNativeMainOptionSwitch[] switches, TotalWarDeckInfoResponse target)
        {
            var pending = new List<KeyValuePair<LastNightNativeMainOptionSwitch, EquipDBInfo>>();
            if (switches == null || switches.Length == 0) return pending;
            var equipmentTables = Table(typeof(EquipmentTable)).Cast<EquipmentTable>().ToDictionary(e => e.Id);
            var optionGroups = new Dictionary<int, HashSet<int>>();
            foreach (var row in Table(typeof(EquipmentOptionTable)).Cast<EquipmentOptionTable>())
            {
                HashSet<int> set;
                if (!optionGroups.TryGetValue(row.GroupId, out set)) { set = new HashSet<int>(); optionGroups.Add(row.GroupId, set); }
                set.Add(row.Id);
            }
            var liveEquipment = Inventory<EquipDBInfo>(3).ToDictionary(e => e.InvenIndex);
            var frontChars = new HashSet<long>(target.DeckInfo.Where(d => d.PlayType == 0).Select(d => d.CharInvenIndex));
            var frontEquipped = new HashSet<long>();
            foreach (var row in target.ContentsItemInfo)
                if (frontChars.Contains(row.CharInvenIndex))
                    foreach (var slot in row.EquipInfo)
                        if (slot.EquipInvenIndex != 0) frontEquipped.Add(slot.EquipInvenIndex);
            foreach (var sw in switches)
            {
                EquipDBInfo item;
                EquipmentTable rule;
                HashSet<int> groupIds;
                if (!liveEquipment.TryGetValue(sw.Equipment, out item) || item.BaseInfo == null || item.BaseInfo.MainOption.Count == 0 ||
                    !equipmentTables.TryGetValue(item.BaseInfo.Id, out rule) || rule.PrivateUniqueCharId <= 0 ||
                    !frontEquipped.Contains(sw.Equipment) ||
                    !optionGroups.TryGetValue(sw.GroupId, out groupIds) || groupIds.Count != 2 ||
                    !groupIds.Contains(sw.FromOptionId) || !groupIds.Contains(sw.ToOptionId))
                    throw new InvalidOperationException("lastnight.main_option_invalid");
                var main0 = item.BaseInfo.MainOption[0];
                if (main0.GroupId != sw.GroupId || (main0.Id != sw.FromOptionId && main0.Id != sw.ToOptionId))
                    throw new InvalidOperationException("lastnight.recalculate");
                if (main0.Id != sw.ToOptionId)
                    pending.Add(new KeyValuePair<LastNightNativeMainOptionSwitch, EquipDBInfo>(sw, item));
            }
            return pending;
        }
        internal bool AllMainOptionsApplied(LastNightNativeMainOptionSwitch[] switches)
        {
            if (switches == null || switches.Length == 0) return true;
            var liveEquipment = Inventory<EquipDBInfo>(3).ToDictionary(e => e.InvenIndex);
            foreach (var sw in switches)
            {
                EquipDBInfo item;
                if (!liveEquipment.TryGetValue(sw.Equipment, out item) || item.BaseInfo == null || item.BaseInfo.MainOption.Count == 0 ||
                    item.BaseInfo.MainOption[0].GroupId != sw.GroupId || item.BaseInfo.MainOption[0].Id != sw.ToOptionId)
                    return false;
            }
            return true;
        }
        internal void Observe(LastNightNativeView view, TotalWarDeckInfoResponse mode)
        {
            view.ModeJson = JsonFormatter.Default.Format(mode); view.ModeKey = ModeKey(mode);
            var formatter = new JsonFormatter(new JsonFormatter.Settings(true));
            int packId;
            view.InventoryJson = BuildInventoryJson(null, out packId);
            view.InventoryKey = Hash(view.InventoryJson);
            var stats = accountStats.GetValue(null, null) as IList<PictorialBuffStatDBInfo>;
            var events = worldEvents.Invoke(null, new object[] { Define_EventType.EventWorldBuff }) as List<EventScheduleDBInfo>;
            var world = events.FirstOrDefault(e => e.EventSubId == packId);
            var pp = packTableReader.GetParameters();
            var deck = ((IEnumerable)packTableReader.MakeGenericMethod(typeof(Proto.Design.pack1.BattleDeckTable)).Invoke(
                packTableReader.IsStatic ? null : tableManager.GetValue(null, null), new object[] {
                    Enum.Parse(pp[0].ParameterType, "DB_PACK"), "BattleDeckTable", packId, string.Empty, Enum.Parse(pp[4].ParameterType, "ASC") })).Cast<Proto.Design.pack1.BattleDeckTable>().ToArray();
            // Some native database failures show a popup and return an empty
            // list instead of throwing. Such a snapshot is not a ready account.
            if (deck.Count(row => row.Id == 1) != 1)
                throw new InvalidOperationException("lastnight.enemy_inputs_incomplete:LastNightBattleDeckTable:1");
            var ruleJson = ruleTables.Select(t => "\"" + t.Name + "\":[" +
                string.Join(",", Table(t).OrderBy(r => Convert.ToBase64String(r.ToByteArray()), StringComparer.Ordinal).Select(r => formatter.Format(r)).ToArray()) + "]").ToList();
            ruleJson.Add("\"LastNightBattleDeckTable\":[" + string.Join(",", deck.OrderBy(r => Convert.ToBase64String(r.ToByteArray()), StringComparer.Ordinal).Select(r => formatter.Format(r)).ToArray()) + "]");
            string rules = "{" + string.Join(",", ruleJson.ToArray()) + "}";
            view.RulesKey = Hash(rules); view.RulesGzip = LastNightTransfer.PackCatalog(rules);
            try
            {
                var names = new List<LastNightNativeName>();
                var labels = Table(typeof(NameTextTable)).Cast<NameTextTable>().ToDictionary(t => t.Id);
                Func<int,PracticeDisplayName> lookup = id => {
                    NameTextTable text;
                    return labels.TryGetValue(id,out text) ? new PracticeDisplayName { Cn=text.TextCn,Tw=text.TextTw,En=text.TextEn } : new PracticeDisplayName();
                };
                Action<string,int,PracticeDisplayName> add = (kind,id,name) => names.Add(new LastNightNativeName
                    { Kind=kind,Id=id,Cn=name.Cn,Tw=name.Tw,En=name.En });
                var chars = Table(typeof(CharTable)).Cast<CharTable>().ToArray();
                foreach (var name in GoldenBindings.BuildNames(Table(typeof(CostumeTable)).Cast<CostumeTable>(),chars,lookup))
                    add("costume",name.Key,name.Value);
                foreach (var c in chars.Where(c => c.Type == 0)) add("character",c.Id,lookup(c.CharNameTextId));
                foreach (var e in Table(typeof(EquipmentTable)).Cast<EquipmentTable>()) add("equipment",e.Id,lookup(e.ItemNameTextId));
                view.Names = names.ToArray(); view.NameError = "";
            }
            catch (Exception error)
            {
                string message = error.GetBaseException().Message;
                view.NameError = message.Substring(0,Math.Min(message.Length,512));
            }
            try { view.ReferencePanelsJson = ReferencePanels(mode,stats,world == null ? 0 : world.EventId); }
            catch (Exception error)
            {
                string message = error.GetBaseException().Message;
                view.ReferencePanelsError = message.Substring(0,Math.Min(message.Length,512));
            }
        }
        static MethodInfo cachedStatMethod;
        static object[] cachedStatKinds;
        static object cachedTeamBlue;
        static void EnsureStatMethod()
        {
            if(cachedStatMethod!=null)return;
            var method=typeof(UIBase).Assembly.GetTypes().SelectMany(t=>t.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly))
                .Single(m=>{var p=m.GetParameters();return m.ReturnType==typeof(double)&&p.Length==14&&p[0].ParameterType.IsEnum&&
                    p[1].ParameterType==typeof(int)&&p[2].ParameterType==typeof(int)&&p[3].ParameterType==typeof(List<EquipDBInfo>)&&
                    p[4].ParameterType==typeof(double).MakeByRefType()&&p[8].ParameterType==typeof(IList<PictorialBuffStatDBInfo>)&&
                    p[9].ParameterType==typeof(IList<CostumeDBInfo>)&&p[12].ParameterType==typeof(CharAwakeDBInfo);});
            var parameters=method.GetParameters();
            var names=new[]{"CST_HEALTH","CST_PHYSICALDAMAGE","CST_MAGICDAMAGE","CST_PHYSICALDEFENSE","CST_MAGICDEFENSE",
                "CST_CRITICALCHANCE","CST_CRITICALDAMAGERATE","CST_ELEMENT_DAMAGE","CST_ELEMENT_RESISTANCE"};
            cachedStatKinds=names.Select(n=>Enum.Parse(parameters[0].ParameterType,n)).ToArray();
            cachedTeamBlue=Enum.Parse(parameters[6].ParameterType,"TT_BLUE");
            cachedStatMethod=method;
        }
        string ReferencePanels(TotalWarDeckInfoResponse mode,IList<PictorialBuffStatDBInfo> stats,int world)
        {
            // Calling the stat utility reads explicit copied DTOs only. Do not
            // construct a BattleProcessor or alter scene/global state. Its world
            // branch depends on the active battle flag, so the idle reference
            // deliberately covers only a mode with no active world event.
            if(world!=0)throw new InvalidOperationException("Native idle panel reference excludes active world buffs");
            EnsureStatMethod();
            var method=cachedStatMethod;
            var statKinds=cachedStatKinds;
            object team=cachedTeamBlue;
            var chars=Inventory<CharDBInfo>(0).ToDictionary(c=>c.InvenIndex);
            var charRules=Table(typeof(CharTable)).Cast<CharTable>().ToDictionary(c=>c.Id);
            var gear=Inventory<EquipDBInfo>(3).ToDictionary(c=>c.InvenIndex);
            var awake=Inventory<CharAwakeDBInfo>(1).ToDictionary(c=>c.UniqueCharId);
            // TotalWar ignores ordinary potential locks. Clear locks on private
            // DTO clones to supply that same selection to the pure stat method.
            var costumes=Inventory<CostumeDBInfo>(2).Select(c=>{var copy=c.Clone();copy.PotentialLockId.Clear();return copy;}).ToList();
            var result=new List<string>();
            Func<double,string> number=v=>v.ToString("R",System.Globalization.CultureInfo.InvariantCulture);
            foreach(var row in mode.ContentsItemInfo)
            {
                CharDBInfo character;if(!chars.TryGetValue(row.CharInvenIndex,out character)||charRules[character.Id].Type!=0)continue;
                CharAwakeDBInfo growth;awake.TryGetValue(charRules[character.Id].UniqueCharId,out growth);
                int connected=row.ConnectPotentialCostume==0?character.ConnectPotentialCostume:row.ConnectPotentialCostume;
                for(int empty=0;empty<2;empty++)
                {
                    var ids=new long[5];if(empty==0)foreach(var e in row.EquipInfo)
                        if(gear.ContainsKey(e.EquipInvenIndex))ids[e.EquipType]=e.EquipInvenIndex;
                    var items=ids.Where(id=>id!=0).Select(id=>gear[id].Clone()).ToList();var values=new double[9];
                    for(int s=0;s<9;s++)
                    {
                        var args=new object[]{statKinds[s],character.Id,character.Level,items,0d,0,team,null,stats,costumes,connected,null,growth,false};
                        double value=(double)method.Invoke(null,args);
                        values[s]=s<3?value:Math.Round(value*(double)0.01f,4);
                    }
                    result.Add("{\"character\":\""+character.InvenIndex+"\",\"connectPotentialCostume\":"+row.ConnectPotentialCostume+
                        ",\"equipment\":["+string.Join(",",ids.Select(id=>id.ToString()).ToArray())+"],\"panel\":["+string.Join(",",values.Select(number).ToArray())+"]}");
                }
            }
            return "["+string.Join(",",result.ToArray())+"]";
        }
        internal void Validate(TotalWarDeckInfoResponse target, TotalWarDeckInfoResponse before)
        {
            var characterTables = Table(typeof(CharTable)).Cast<CharTable>().ToDictionary(c => c.Id);
            var costumeTables = Table(typeof(CostumeTable)).Cast<CostumeTable>().ToDictionary(c => c.Id);
            var equipmentTables = Table(typeof(EquipmentTable)).Cast<EquipmentTable>().ToDictionary(c => c.Id);
            var characters = Inventory<CharDBInfo>(0).Where(c => c.InvenIndex > 0 && characterTables[c.Id].Type == 0).ToDictionary(c => c.InvenIndex);
            var byUnique = characters.Values.ToDictionary(c => characterTables[c.Id].UniqueCharId);
            var costumes = Inventory<CostumeDBInfo>(2).Where(c => c.InvenIndex > 0 && byUnique.ContainsKey(costumeTables[c.Id].UseUniqueCharId)).ToDictionary(c => c.InvenIndex);
            var equipment = Inventory<EquipDBInfo>(3).ToDictionary(e => e.InvenIndex);
            if (target.DeckInfo.Count != costumes.Count || target.DeckInfo.Select(d => d.InvenIndex).Distinct().Count() != costumes.Count ||
                target.DeckInfo.Count(d => d.PlayType == 0) < 1 || target.DeckInfo.Count(d => d.PlayType == 0) > 20 ||
                target.DeckInfo.Any(d => d.PlayType < 0 || d.PlayType > 1 || !costumes.ContainsKey(d.InvenIndex) ||
                    byUnique[costumeTables[costumes[d.InvenIndex].Id].UseUniqueCharId].InvenIndex != d.CharInvenIndex))
                throw new InvalidOperationException("lastnight.frontline_invalid");
            var owners = target.DeckInfo.Select(d => d.CharInvenIndex).Distinct().ToArray();
            if (target.ContentsItemInfo.Count != owners.Length || !target.ContentsItemInfo.Select(c => c.CharInvenIndex).OrderBy(x => x).SequenceEqual(owners.OrderBy(x => x)))
                throw new InvalidOperationException("lastnight.loadouts_incomplete");
            var used = new HashSet<long>();
            foreach (var row in target.ContentsItemInfo)
            {
                var character = characters[row.CharInvenIndex];
                var previous = before.ContentsItemInfo.SingleOrDefault(c => c.CharInvenIndex == row.CharInvenIndex);
                if (row.ConnectPotentialCostume != (previous == null ? character.ConnectPotentialCostume : previous.ConnectPotentialCostume))
                    throw new InvalidOperationException("lastnight.loadout_profile_changed");
                if (row.EquipInfo.Any(e => e.EquipType < 0 || e.EquipType >= 5) || row.EquipInfo.Select(e => e.EquipType).Distinct().Count() != row.EquipInfo.Count)
                    throw new InvalidOperationException("lastnight.native_equipment_invalid");
                foreach (var slot in row.EquipInfo.Where(e => e.EquipInvenIndex != 0))
                {
                    EquipDBInfo item;
                    if (!equipment.TryGetValue(slot.EquipInvenIndex, out item) || !used.Add(slot.EquipInvenIndex)) throw new InvalidOperationException("lastnight.equipment_conflict");
                    var rule = equipmentTables[item.BaseInfo.Id];
                    if (rule.SlotType != slot.EquipType || rule.PrivateUniqueCharId != 0 && rule.PrivateUniqueCharId != characterTables[character.Id].UniqueCharId)
                        throw new InvalidOperationException("lastnight.equipment_conflict");
                }
            }
        }
    }
}
