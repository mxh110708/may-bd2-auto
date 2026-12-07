using System.Globalization;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;
using Dustweave.Accounts;
using Dustweave.Compatibility;

namespace Dustweave;

[Flags] public enum GamePreferenceParts { None=0, Personal=1, Presentation=2, Gameplay=4 }
public sealed record GamePreferenceValue(string Name,RegistryValueKind Kind,byte[] Bytes);
public sealed record GamePreferenceTable(string Name,string[] Columns,string?[][] Rows,string? CreateSql=null);
public sealed record GamePreferenceSnapshot(int Schema,string Account,string Player,GamePreferenceParts Parts,long Owner,
    int DatabaseVersion,GamePreferenceTable[] Tables,GamePreferenceValue[] Values);

// A directional copy of explicit preferences, never a merge of sessions or inventory.
internal static class DailyGamePreferenceStore
{
    internal static readonly string[] Tables=["ShopFavorite","LifeFavorite","EquipFilterPreset","ItemBreakBatch",
        "ScrollPinContent","FavoriteFriendshipCostume","AquariumHiddenFish","SkillCutSceneSetting","MenuBGM",
        "LobbySettingSlotData","LastSpineInteraction","Preset","PresetTalent","DeckCostumeSettingData",
        "PrioritySkillUseStateEx","MonsterHuntDeckData","MonsterHuntPracticeDeckData","MonsterHuntTeam",
        "GuildRaidDeckData","GuildRaidPracticeDeckData","ApSelectOption"];
    private static readonly HashSet<string> Presentation=new(StringComparer.Ordinal) {
        "LanguageGame","LanguageSound","Resolution","SoundQuality","FPS_SETTING_PC","PCFullScreenMode","PCResolutionAspectValue",
        "PCPlayBackgroundSound","SoundMasterMute","SoundMaster","IsSoundDisable","SoundBGMMute","SoundBGM","SoundSFXMute","SoundSFX",
        "SoundAmbientMute","SoundAmbient","SoundVoice","SoundVolumeVoice","IsReverb","IsFieldBlur","IsUIBlur","SkillCutScene","LobbyCutScene",
        "IsEnableYellowDot","IsSilhouetteModeKey","IsUseSilhouetteModeHotKey","BGM_Fold","HuntOrAirwayFold_Fold" };
    private static readonly HashSet<string> Gameplay=new(StringComparer.Ordinal) {
        "ScreenFix","TouchPadType","CharMoveType","ControlType","AutoRunType","AutoMoveConfirmDoNotSee","AutoWarpConfirmDoNotSee",
        "EnablePackRewardSummary","ShowMapFieldRewardObjects","AutoDispatch","is_auto_balloon_script","auto_balloon_script_speed_type",
        "is_auto_battle","is_auto_burst_battle","is_auto_skill_battle","gamespeed","auto_eat_food_flag","auto_eat_food_grade_or_less",
        "auto_eat_only_entry_char_flag","auto_eat_target_field_deck","auto_recovery_limit","is_retry_charaction_save",
        "is_display_newCostume_auto_mount","display_newCostume_auto_mount_grade_option" };
    private static readonly string[] PersonalPrefixes=["is_join_field_characters_newCostume_auto_mount_","is_equip_newCostume_auto_mount_",
        "is_auto_equipment_auto_mount_","is_auto_level_up_auto_mount_","is_change_user_portrait_newCostume_auto_mount_",
        "is_batch_lobbysetting_cutscene_newCostume_auto_mount_","is_batch_lobbysetting_illust_newCostume_auto_mount_"];
    internal static bool AllowedValue(string name,GamePreferenceParts parts,long owner)
    {
        // Unity's suffix is not an arbitrary wildcard: accept only a decimal hash.
        string key=name;int marker=key.LastIndexOf("_h",StringComparison.Ordinal);
        if(marker>=0) {
            string hash=key[(marker+2)..];if(hash.Length==0||hash.Length>10||!hash.All(char.IsAsciiDigit))return false;
            key=key[..marker];
        }
        if(parts.HasFlag(GamePreferenceParts.Presentation)&&(Presentation.Contains(key)||
            new[]{"PCResolutionWidth_","PCResolutionHeight_"}.Any(p=>key.StartsWith(p,StringComparison.Ordinal)&&
                int.TryParse(key[p.Length..],NumberStyles.None,CultureInfo.InvariantCulture,out _))))return true;
        if(parts.HasFlag(GamePreferenceParts.Gameplay)&&Gameplay.Contains(key))return true;
        return parts.HasFlag(GamePreferenceParts.Personal)&&owner>0&&PersonalPrefixes.Any(p=>key==p+owner.ToString(CultureInfo.InvariantCulture));
    }
    internal static void Validate(GamePreferenceSnapshot snapshot)
    {
        if(snapshot.Schema!=1||!DailyProfiles.ValidKey(snapshot.Account)||snapshot.Parts==0||((int)snapshot.Parts&~7)!=0)
            throw new InvalidDataException("sandbox.preferences.invalid");
        if(snapshot.Parts.HasFlag(GamePreferenceParts.Personal)&&
            (snapshot.Owner<=0||DailyIdentity.PlayerKey(snapshot.Account,snapshot.Owner)!=snapshot.Player))
            throw new InvalidDataException("sandbox.preferences.identity");
        if(!snapshot.Parts.HasFlag(GamePreferenceParts.Personal)&&(snapshot.Owner!=0||snapshot.Tables.Length!=0))
            throw new InvalidDataException("sandbox.preferences.invalid");
        if(snapshot.Tables.Select(t=>t.Name).Distinct().Count()!=snapshot.Tables.Length||snapshot.Values.Select(v=>v.Name).Distinct().Count()!=snapshot.Values.Length)
            throw new InvalidDataException("sandbox.preferences.invalid");
        foreach(var table in snapshot.Tables) {
            if(!Tables.Contains(table.Name)||table.Columns.Length==0||!table.Columns.Contains("ownerIndex")||
                table.Columns.Distinct().Count()!=table.Columns.Length||table.Columns.Any(c=>!Sqlite.Name(c))||table.Rows.Length>50000||
                table.CreateSql!=null&&!ValidCreateSql(table.Name,table.CreateSql))
                throw new InvalidDataException("sandbox.preferences.invalid");
            int owner=Array.IndexOf(table.Columns,"ownerIndex");
            foreach(var row in table.Rows)if(row.Length!=table.Columns.Length||!decimal.TryParse(row[owner],NumberStyles.Float,CultureInfo.InvariantCulture,out var id)||id!=snapshot.Owner)
                throw new InvalidDataException("sandbox.preferences.identity");
        }
        foreach(var value in snapshot.Values) {
            if(!AllowedValue(value.Name,snapshot.Parts,snapshot.Owner)||value.Bytes.Length>65536)throw new InvalidDataException("sandbox.preferences.invalid");
            _=Value(value);
        }
    }
    internal static string DataDirectory=>Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),"AppData","LocalLow","Gamfs","BrownDust II","Data");
    internal static RegistryKey OpenRegistry(bool write)=>write?Registry.CurrentUser.CreateSubKey(SessionConstants.RegistrySubKey):
        Registry.CurrentUser.OpenSubKey(SessionConstants.RegistrySubKey)??throw new InvalidDataException("sandbox.preferences.empty");
    internal static GamePreferenceValue[] ReadValues(RegistryKey registry,GamePreferenceParts parts,long owner)=>registry.GetValueNames()
        .Where(n=>AllowedValue(n,parts,owner)).Order(StringComparer.Ordinal).Select(n=>ReadValue(registry,n)).ToArray();
    private static GamePreferenceValue ReadValue(RegistryKey registry,string name)
    {
        var kind=registry.GetValueKind(name);
        byte[] bytes;
        if(kind is RegistryValueKind.DWord or RegistryValueKind.QWord) {
            // Some PlayerPrefs numerics have DWORD type but an eight-byte payload.
            // RegistryKey.GetValue returns Int64 for those values (and pads short
            // numerics). Read the bytes so neither width nor bits change in transit.
            bytes=new byte[8];int size=bytes.Length;
            int error=RegQueryValueEx(registry.Handle,name,IntPtr.Zero,out var actualKind,bytes,ref size);
            if(error==234)throw new InvalidDataException("sandbox.preferences.invalid");
            RegistryResult(error);
            if(actualKind!=kind)throw new IOException("sandbox.preferences.changed");
            Array.Resize(ref bytes,size);
        } else bytes=SessionRegistry.EncodeRegistryValue(kind,registry.GetValue(name,null,RegistryValueOptions.DoNotExpandEnvironmentNames)!);
        var value=new GamePreferenceValue(name,kind,bytes);_=Value(value);return value;
    }
    [DllImport("advapi32.dll",EntryPoint="RegQueryValueExW",CharSet=CharSet.Unicode)]
    private static extern int RegQueryValueEx(SafeRegistryHandle key,string name,IntPtr reserved,out RegistryValueKind kind,byte[] data,ref int size);
    [DllImport("advapi32.dll",EntryPoint="RegSetValueExW",CharSet=CharSet.Unicode)]
    private static extern int RegSetValueEx(SafeRegistryHandle key,string name,int reserved,RegistryValueKind kind,byte[] data,int size);
    private static void RegistryResult(int error)
    {
        if(error!=0)throw new IOException("sandbox.preferences.failed",new Win32Exception(error));
    }
    internal static void WriteValues(RegistryKey registry,GamePreferenceSnapshot snapshot)
    {
        Validate(snapshot);
        foreach(string name in registry.GetValueNames().Where(n=>AllowedValue(n,snapshot.Parts,snapshot.Owner)))registry.DeleteValue(name,false);
        foreach(var value in snapshot.Values) {
            if(value.Kind==RegistryValueKind.DWord&&value.Bytes.Length==8)
                RegistryResult(RegSetValueEx(registry.Handle,value.Name,0,value.Kind,value.Bytes,value.Bytes.Length));
            else registry.SetValue(value.Name,Value(value),value.Kind);
        }
        registry.Flush();
        var actual=ReadValues(registry,snapshot.Parts,snapshot.Owner);
        if(!ValuesEqual(actual,snapshot.Values))throw new IOException("sandbox.preferences.verify");
    }
    internal static bool ValuesEqual(GamePreferenceValue[] a,GamePreferenceValue[] b)=>a.Length==b.Length&&a.All(v=>
        b.Any(w=>v.Name==w.Name&&v.Kind==w.Kind&&v.Bytes.AsSpan().SequenceEqual(w.Bytes)));
    private static object Value(GamePreferenceValue value)=>value.Kind switch {
        RegistryValueKind.DWord when value.Bytes.Length==4=>BitConverter.ToInt32(value.Bytes),
        RegistryValueKind.DWord when value.Bytes.Length==8=>BitConverter.ToInt64(value.Bytes),
        RegistryValueKind.QWord when value.Bytes.Length==8=>BitConverter.ToInt64(value.Bytes),
        RegistryValueKind.Binary=>value.Bytes,
        RegistryValueKind.String=>Encoding.UTF8.GetString(value.Bytes),
        _=>throw new InvalidDataException("sandbox.preferences.invalid") };
    internal static GamePreferenceSnapshot Export(string account,string player,GamePreferenceParts parts,string managed,string data,string work,RegistryKey registry)
    {
        long owner=0;int version=0;GamePreferenceTable[] tables=[];
        if(parts.HasFlag(GamePreferenceParts.Personal)) {
            if(!DailyProfiles.ValidKey(player))throw new InvalidDataException("sandbox.preferences.identity");
            var codec=GamePreferenceCodec.Read(managed);string database=Path.Combine(data,codec.FileName);RequireClosedDatabase(database);
            if(!File.Exists(database))throw new InvalidDataException("sandbox.preferences.empty");
            byte[] raw=Read(database);string plain=Path.Combine(work,"source.db");File.WriteAllBytes(plain,codec.Decode(raw));
            try {
                using var sql=new Sqlite(plain,false);sql.Check();var names=ExistingTables(sql);
                // An account may have cleared every favorite. Identify its partition
                // from any owner-scoped table, while exporting only the whitelist.
                var ownerTables=sql.Query("SELECT name FROM sqlite_master WHERE type='table'").Select(r=>r[0]!)
                    .Where(Sqlite.Name).Where(n=>Columns(sql,n).Contains("ownerIndex"));
                var owners=ownerTables.SelectMany(n=>sql.Query("SELECT DISTINCT ownerIndex FROM "+Sqlite.QuoteName(n))).Select(r=>r[0]).Distinct()
                    .Select(s=>decimal.TryParse(s,NumberStyles.Float,CultureInfo.InvariantCulture,out var x)&&x>0&&x<=long.MaxValue&&decimal.Truncate(x)==x?(long)x:0)
                    .Where(x=>DailyIdentity.PlayerKey(account,x)==player).Distinct().ToArray();
                if(owners.Length!=1)throw new InvalidDataException("sandbox.preferences.identity");owner=owners[0];
                version=Version(sql);
                var definitions=sql.Query("SELECT name, sql FROM sqlite_master WHERE type='table'")
                    .Where(r=>r[0]!=null&&r[1]!=null&&Tables.Contains(r[0]!)).ToDictionary(r=>r[0]!,r=>r[1]!,StringComparer.Ordinal);
                tables=names.Select(n=>new GamePreferenceTable(n,Columns(sql,n),
                    sql.Query("SELECT * FROM "+Sqlite.QuoteName(n)+" WHERE ownerIndex="+owner.ToString(CultureInfo.InvariantCulture)),
                    definitions.TryGetValue(n,out var ddl)&&ValidCreateSql(n,ddl)?ddl:null)).ToArray();
            } finally {File.Delete(plain);}
        }
        var snapshot=new GamePreferenceSnapshot(1,account,player,parts,owner,version,tables,ReadValues(registry,parts,owner));Validate(snapshot);return snapshot;
    }
    internal static bool ValidCreateSql(string tableName,string sql)
    {
        if(string.IsNullOrWhiteSpace(sql)||sql.Length>4096||!Tables.Contains(tableName))return false;
        string trimmed=sql.Trim();
        if(trimmed.Contains(';')||trimmed.Contains("--",StringComparison.Ordinal)||trimmed.Contains("/*",StringComparison.Ordinal)||trimmed.Contains("*/",StringComparison.Ordinal))return false;
        return System.Text.RegularExpressions.Regex.IsMatch(trimmed,@"^CREATE\s+TABLE\s+(?:""|\[|`)?"+System.Text.RegularExpressions.Regex.Escape(tableName)+@"(?:""|\]|`)?\s*\([^()]*(?:\([^()]*\)[^()]*)*\)$",System.Text.RegularExpressions.RegexOptions.IgnoreCase|System.Text.RegularExpressions.RegexOptions.CultureInvariant);
    }
    internal static byte[] PrepareDatabase(GamePreferenceSnapshot source,byte[] target,GamePreferenceCodec codec,string work,bool allowTargetRepair=false)
    {
        Validate(source);
        byte[] decoded=codec.Decode(target);
        string plain=Path.Combine(work,"target.db"),rebuilt=Path.Combine(work,"target-rebuilt.db");
        File.WriteAllBytes(plain,decoded);
        try {
            EnsureHealthyTarget(source,plain,rebuilt,decoded,allowTargetRepair);
            using(var sql=new Sqlite(plain,true)) {
                sql.Check();
                if(Version(sql)!=source.DatabaseVersion)throw new InvalidDataException("sandbox.preferences.version");
                var existing=ExistingTables(sql).ToHashSet(StringComparer.Ordinal);
                var incomingNames=source.Tables.Select(t=>t.Name).ToHashSet(StringComparer.Ordinal);
                sql.Execute("BEGIN IMMEDIATE");
                // Clear allowlisted tables that exist on the target when the same-version source has not created them.
                foreach(string absent in existing.Where(t=>!incomingNames.Contains(t))) {
                    if(!Columns(sql,absent).Contains("ownerIndex"))throw new InvalidDataException("sandbox.preferences.version");
                    sql.Execute("DELETE FROM "+Sqlite.QuoteName(absent)+" WHERE ownerIndex="+source.Owner.ToString(CultureInfo.InvariantCulture));
                }
                foreach(var table in source.Tables) {
                    string name=Sqlite.QuoteName(table.Name);
                    if(!existing.Contains(table.Name)) {
                        if(table.Rows.Length==0)continue;
                        if(table.CreateSql==null||!ValidCreateSql(table.Name,table.CreateSql))throw new InvalidDataException("sandbox.preferences.version");
                        sql.Execute(table.CreateSql);
                        existing.Add(table.Name);
                    }
                    if(!Columns(sql,table.Name).SequenceEqual(table.Columns))throw new InvalidDataException("sandbox.preferences.version");
                    sql.Execute("DELETE FROM "+name+" WHERE ownerIndex="+source.Owner.ToString(CultureInfo.InvariantCulture));
                    foreach(var row in table.Rows)sql.Execute("INSERT INTO "+name+" ("+string.Join(",",table.Columns.Select(Sqlite.QuoteName))+") VALUES ("+string.Join(",",row.Select(Sqlite.Literal))+")");
                    var actual=sql.Query("SELECT * FROM "+name+" WHERE ownerIndex="+source.Owner.ToString(CultureInfo.InvariantCulture));
                    static string Row(string?[] row)=>System.Text.Json.JsonSerializer.Serialize(row);
                    if(!actual.Select(Row).Order(StringComparer.Ordinal).SequenceEqual(table.Rows.Select(Row).Order(StringComparer.Ordinal)))
                        throw new IOException("sandbox.preferences.verify");
                }
                sql.Check();sql.Execute("COMMIT");
            }
            return codec.Encode(File.ReadAllBytes(plain));
        } finally {
            foreach(string f in new[]{plain,plain+"-journal",rebuilt,rebuilt+"-journal"})
                if(File.Exists(f))File.Delete(f);
        }
    }
    private static bool ValidRebuildDdl(string sql,string kind)
    {
        if(string.IsNullOrWhiteSpace(sql)||sql.Length>4096)return false;
        string trimmed=sql.Trim();
        if(trimmed.Contains(';')||trimmed.Contains("--",StringComparison.Ordinal)||trimmed.Contains("/*",StringComparison.Ordinal)||trimmed.Contains("*/",StringComparison.Ordinal))return false;
        return kind=="TABLE"
            ? System.Text.RegularExpressions.Regex.IsMatch(trimmed,@"^CREATE\s+TABLE\b",System.Text.RegularExpressions.RegexOptions.IgnoreCase|System.Text.RegularExpressions.RegexOptions.CultureInvariant)
            : System.Text.RegularExpressions.Regex.IsMatch(trimmed,@"^CREATE\s+(?:UNIQUE\s+)?INDEX\b",System.Text.RegularExpressions.RegexOptions.IgnoreCase|System.Text.RegularExpressions.RegexOptions.CultureInvariant);
    }
    private static void EnsureHealthyTarget(GamePreferenceSnapshot source,string plain,string rebuilt,byte[] decoded,bool allowTargetRepair)
    {
        IOException? initialFailure=null;
        using(var probe=new Sqlite(plain,false)) {
            try {probe.Check();return;}
            catch(IOException error) when(error.Message=="sandbox.preferences.database") {initialFailure=error;}
        }
        // Step 1: Try lossless REINDEX first (repairs corrupted secondary/PK index B-trees without dropping any rows).
        try {
            using var repair=new Sqlite(plain,true);
            repair.Execute("REINDEX");
            repair.Check(full:true);
            return;
        } catch(IOException) { }
        // Restore untouched decoded bytes before attempting table-level rebuild.
        if(File.Exists(plain+"-journal"))File.Delete(plain+"-journal");
        File.WriteAllBytes(plain,decoded);
        // Step 2: Rebuild a clean SQLite file from readable table B-trees.
        // - If every table reads cleanly (e.g. only an index B-tree or freelist was corrupted),
        //   the rebuild is 100% lossless and safe for both host and sandbox targets.
        // - Dropping unreadable rows from a corrupted table B-tree is allowed ONLY when
        //   allowTargetRepair is true (isolated sandbox), and never for a preference table
        //   when another owner exists in the target database.
        if(File.Exists(rebuilt))File.Delete(rebuilt);
        if(File.Exists(rebuilt+"-journal"))File.Delete(rebuilt+"-journal");
        int pageSize=(decoded[16]<<8)|decoded[17];
        if(pageSize==1)pageSize=65536;
        (string Name,string Sql)[] tableDefs;
        string[] indexSqls;
        bool hasOtherOwner=false;
        using(var damaged=new Sqlite(plain,false)) {
            int version;
            try {version=Version(damaged);}
            catch(Exception e) when(e is InvalidOperationException or FormatException or OverflowException) {throw initialFailure!;}
            if(version!=source.DatabaseVersion)throw new InvalidDataException("sandbox.preferences.version");
            tableDefs=damaged.Query("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL ORDER BY rowid")
                .Where(r=>r.Length==2&&!string.IsNullOrWhiteSpace(r[0])&&!string.IsNullOrWhiteSpace(r[1]))
                .Select(r=>(r[0]!,r[1]!)).ToArray();
            if(!tableDefs.Any(t=>t.Name=="ClientDbVersionInfoTable"))throw initialFailure!;
            indexSqls=damaged.Query("SELECT sql FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL ORDER BY rowid")
                .Where(r=>r.Length==1&&!string.IsNullOrWhiteSpace(r[0])).Select(r=>r[0]!).ToArray();
            foreach(var (name,_) in tableDefs) {
                if(!Sqlite.Name(name))continue;
                try {
                    if(!Columns(damaged,name).Contains("ownerIndex"))continue;
                    if(damaged.Query("SELECT 1 FROM "+Sqlite.QuoteName(name)+" WHERE +ownerIndex!="+source.Owner.ToString(CultureInfo.InvariantCulture)+" LIMIT 1").Length>0) {
                        hasOtherOwner=true;break;
                    }
                } catch(IOException) { }
            }
        }
        File.WriteAllBytes(rebuilt,[]);
        using(var fresh=new Sqlite(rebuilt,true)) {
            fresh.Execute("PRAGMA page_size="+pageSize.ToString(CultureInfo.InvariantCulture));
            fresh.Execute("PRAGMA journal_mode=DELETE");
            foreach(var (name,ddl) in tableDefs) {
                if(!Sqlite.Name(name)||!ValidRebuildDdl(ddl,"TABLE"))throw initialFailure!;
                fresh.Execute(ddl);
            }
            fresh.Execute("ATTACH DATABASE "+Sqlite.Literal(plain)+" AS damaged");
            try {
                foreach(var (name,_) in tableDefs) {
                    string quoted=Sqlite.QuoteName(name);
                    if(name=="ClientDbVersionInfoTable") {
                        fresh.Execute("INSERT INTO main."+quoted+" SELECT * FROM damaged."+quoted);
                        continue;
                    }
                    bool isPreference=Tables.Contains(name);
                    bool hasOwner=Columns(fresh,name).Contains("ownerIndex");
                    try {
                        if(isPreference&&hasOwner)
                            fresh.Execute("INSERT INTO main."+quoted+" SELECT * FROM damaged."+quoted+" WHERE +ownerIndex!="+source.Owner.ToString(CultureInfo.InvariantCulture));
                        else
                            fresh.Execute("INSERT INTO main."+quoted+" SELECT * FROM damaged."+quoted);
                    } catch(IOException) {
                        if(!allowTargetRepair||isPreference&&hasOtherOwner)throw initialFailure!;
                        fresh.Execute("DELETE FROM main."+quoted);
                    }
                }
            } finally {
                try {fresh.Execute("DETACH DATABASE damaged");} catch(IOException) { }
            }
            foreach(string indexSql in indexSqls) {
                if(!ValidRebuildDdl(indexSql,"INDEX"))continue;
                try {fresh.Execute(indexSql);} catch(IOException) { }
            }
            fresh.Check(full:true);
        }
        File.Move(rebuilt,plain,true);
    }
    private static string[] ExistingTables(Sqlite sql)=>sql.Query("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").Select(r=>r[0]!).Where(Tables.Contains).ToArray();
    private static string[] Columns(Sqlite sql,string table)=>sql.Query("PRAGMA table_info("+Sqlite.QuoteName(table)+")").Select(r=>r[1]!).ToArray();
    private static int Version(Sqlite sql)=>int.Parse(sql.Query("SELECT version FROM ClientDbVersionInfoTable").Single().Single()!,CultureInfo.InvariantCulture);
    internal static void RequireClosedDatabase(string database)
    {
        DailyCacheStorage.NoLinks(database);
        foreach(string suffix in new[]{"-wal","-journal"})if(File.Exists(database+suffix))throw new IOException("sandbox.preferences.busy");
    }
    internal static byte[] Read(string file)
    {
        DailyCacheStorage.NoLinks(file);using var stream=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read);
        if(stream.Length>128*1024*1024)throw new InvalidDataException("sandbox.preferences.format");
        byte[] bytes=new byte[checked((int)stream.Length)];stream.ReadExactly(bytes);return bytes;
    }
    internal sealed class Sqlite : IDisposable
    {
        private IntPtr db;
        [DllImport("winsqlite3",CallingConvention=CallingConvention.Cdecl)]private static extern int sqlite3_open_v2([MarshalAs(UnmanagedType.LPUTF8Str)]string path,out IntPtr db,int flags,IntPtr vfs);
        [DllImport("winsqlite3",CallingConvention=CallingConvention.Cdecl)]private static extern int sqlite3_close(IntPtr db);
        [UnmanagedFunctionPointer(CallingConvention.Cdecl)]private delegate int Callback(IntPtr arg,int count,IntPtr values,IntPtr names);
        [DllImport("winsqlite3",CallingConvention=CallingConvention.Cdecl)]private static extern int sqlite3_exec(IntPtr db,[MarshalAs(UnmanagedType.LPUTF8Str)]string sql,Callback? callback,IntPtr arg,out IntPtr error);
        [DllImport("winsqlite3",CallingConvention=CallingConvention.Cdecl)]private static extern void sqlite3_free(IntPtr ptr);
        internal Sqlite(string path,bool write){int rc=sqlite3_open_v2(path,out db,write?2:1,IntPtr.Zero);if(rc!=0){Dispose();throw new IOException("sandbox.preferences.database",new InvalidOperationException("sqlite open rc="+rc));}}
        internal static bool Name(string value)=>value.Length is >0 and <100&&value.All(c=>char.IsAsciiLetterOrDigit(c)||c=='_');
        internal static string QuoteName(string value)=>Name(value)?"\""+value+"\"":throw new InvalidDataException("sandbox.preferences.invalid");
        internal static string Literal(string? value)=>value==null?"NULL":"'"+value.Replace("'","''")+"'";
        internal void Execute(string sql)=>Run(sql,null);
        internal string?[][] Query(string sql)
        {
            var rows=new List<string?[]>();Exception? failure=null;
            Run(sql,(_,count,values,_)=>{try {
                if(rows.Count>=100000)throw new InvalidDataException("sandbox.preferences.format");
                rows.Add(Enumerable.Range(0,count).Select(i=>Marshal.PtrToStringUTF8(Marshal.ReadIntPtr(values,i*IntPtr.Size))).ToArray());return 0;
            }catch(Exception e){failure=e;return 1;}});
            if(failure!=null)throw failure;return rows.ToArray();
        }
        private void Run(string sql,Callback? callback)
        {
            int rc=sqlite3_exec(db,sql,callback,IntPtr.Zero,out var error);
            string detail=error!=IntPtr.Zero?Marshal.PtrToStringUTF8(error)??"":"";
            if(error!=IntPtr.Zero)sqlite3_free(error);
            if(rc!=0)throw new IOException("sandbox.preferences.database",new InvalidOperationException($"sqlite rc={rc}: {detail}"));
        }
        internal void Check(bool full=false)
        {
            var rows=Query(full?"PRAGMA integrity_check":"PRAGMA quick_check").Select(r=>r.FirstOrDefault()??"").ToArray();
            if(rows.Length!=1||rows[0]!="ok")
                throw new IOException("sandbox.preferences.database",new InvalidOperationException("SQLite integrity check failed: "+string.Join(" | ",rows.Take(5))));
        }
        public void Dispose(){if(db!=IntPtr.Zero){sqlite3_close(db);db=IntPtr.Zero;}}
    }
}
