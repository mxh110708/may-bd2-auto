using System.Diagnostics;
using System.Security.Cryptography;
using Dustweave.Accounts;
using Dustweave.Compatibility;

namespace Dustweave;

public enum GamePreferenceDirection { ToSandbox, ToComputer }
public sealed record GamePreferenceTransferResult(int Tables,int Settings,string BackupDirectory);
public static class DailySandboxPreferenceTransfer
{
    public const string HelperSwitch="--sandbox-game-preferences";
    public const string ErrorDiagnosticFile="sandbox-preferences-error.json";
    private sealed record Request(int Schema,string Nonce,string Account,string Player,string Game,GamePreferenceParts Parts,GamePreferenceSnapshot? Snapshot,string Box="");
    private sealed record Response(string Nonce,GamePreferenceSnapshot? Snapshot,GamePreferenceTransferResult? Result,string Error,string Detail="");
    private static string LocalRoot=>Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"BD2DailyAssistant","game-preferences");
    private static string Notice(string account)=>Path.Combine(DailySandbox.StateDirectory(account),"game-preferences-notice.json");
    public static bool ShouldSuggest(string account)=>DailyProfiles.ValidKey(account)&&!File.Exists(Notice(account));
    public static void DismissSuggestion(string account)
    {
        DailySandbox.RequireHost();if(!DailyProfiles.ValidKey(account))throw new InvalidDataException("sandbox.preferences.identity");
        DailyJson.Write(Notice(account),new{schema=1,atUtc=DateTimeOffset.UtcNow});
    }
    public static bool HasKnownPlayer(string account)=>DailyProfiles.ValidKey(Player(account));
    private static string Player(string account)=>new DailyProfiles(DailyIdentity.DataRoot).Read().SingleOrDefault(p=>p.AccountKey==account)?.PlayerKey??"";
    internal static void RecordFailure(string root,string stage,GamePreferenceDirection? direction,GamePreferenceParts parts,string box,Exception error,string? remoteDetail=null)
    {
        // Credential-free failure record so diagnostic ZIPs always capture the
        // actual stage and exception behind a preference sync failure.
        try {
            DailyJson.Write(Path.Combine(root,ErrorDiagnosticFile),new {
                atUtc=DateTimeOffset.UtcNow,
                version=DailyIdentity.Version,
                stage,
                direction=direction?.ToString()??"",
                parts=parts.ToString(),
                box,
                errorCode=error.Message,
                errorType=error.GetType().FullName,
                remoteDetail=remoteDetail??"",
                error=error.ToString()
            });
        } catch(Exception ignored) when(ignored is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException) { }
    }
    private static string ErrorCode(Exception error)
    {
        string message=error.Message??"";
        if(message.StartsWith("sandbox.preferences.",StringComparison.Ordinal)
            ||message.StartsWith("sandbox.",StringComparison.Ordinal)
            ||message.StartsWith("storage.",StringComparison.Ordinal)
            ||message.StartsWith("parallel.",StringComparison.Ordinal))
            return message;
        return "sandbox.preferences.failed";
    }
    public static async Task<GamePreferenceTransferResult> CopyAsync(DailyAccount account,GamePreferenceDirection direction,GamePreferenceParts parts,string executable,CancellationToken token)
    {
        string stage="validate",box="",remoteDetail="";
        try {
            DailySandbox.RequireHost();if(!account.Valid||!Enum.IsDefined(direction))throw new InvalidDataException("sandbox.preferences.identity");
            if(parts==0||((int)parts&~7)!=0)throw new InvalidDataException("sandbox.preferences.invalid");
            string player=Player(account.AccountKey);
            if(parts.HasFlag(GamePreferenceParts.Personal)&&!DailyProfiles.ValidKey(player))throw new InvalidDataException("sandbox.preferences.identity");
            RequireGamesClosed(account.AccountKey);
            stage="sandbox-startup";
            await DailySandboxStartup.EnsureAsync(token).ConfigureAwait(false);
            // Create the managed space only after the user requests a transfer. This
            // prepares directories/rules; it never signs in, starts a game or launches a queue.
            stage="inspect-space";
            var info=await DailySandbox.InspectSpaceAsync(account.AccountKey,token);
            box=info.Box;
            if(!info.Exists){stage="create-space";await DailySandbox.CreateSpaceAsync(account,executable,_=>{},token);}
            await DailySandbox.ConfigurationGate.WaitAsync(token);
            try {
                stage="verify-space";
                info=await DailySandbox.InspectSpaceAsync(account.AccountKey,token);
                box=info.Box;
                if(!info.Exists||info.Running||info.Issue.Length!=0)throw new InvalidOperationException(info.Issue.Length>0?info.Issue:"sandbox.preferences.busy");
                RequireGamesClosed(account.AccountKey);
                stage="configure-write-path";
                string[] privatePaths=(await DailySandbox.Run(DailySandbox.Installation()!,"SbieIni.exe",["query",info.Box,"WriteFilePath"],token))
                    .Split(['\r','\n'],StringSplitOptions.TrimEntries|StringSplitOptions.RemoveEmptyEntries);
                if(!privatePaths.Contains(LocalRoot,StringComparer.OrdinalIgnoreCase))
                    await DailySandbox.Run(DailySandbox.Installation()!,"SbieIni.exe",["append",info.Box,"WriteFilePath",LocalRoot],token);
                stage="resolve-game";
                string game=GameLauncher.ResolveExecutable(),managed=Path.Combine(Path.GetDirectoryName(game)!,"BrownDust II_Data","Managed");
                string nonce=Guid.NewGuid().ToString("N"),work=Path.Combine(LocalRoot,"transfers",nonce);
                DailyCacheStorage.NoLinks(work);Directory.CreateDirectory(work);
                try {
                    GamePreferenceSnapshot snapshot;
                    if(direction==GamePreferenceDirection.ToSandbox) {
                        stage="host-export";
                        using(var registry=DailyGamePreferenceStore.OpenRegistry(false))snapshot=DailyGamePreferenceStore.Export(account.AccountKey,player,parts,managed,DailyGamePreferenceStore.DataDirectory,work,registry);
                        stage="sandbox-apply";
                        var result=await Remote(info,new(1,nonce,account.AccountKey,player,game,parts,snapshot,info.Box),executable,detail=>remoteDetail=detail,token);
                        return result.Result??throw new IOException("sandbox.preferences.failed");
                    }
                    else {
                        stage="sandbox-export";
                        var result=await Remote(info,new(1,nonce,account.AccountKey,player,game,parts,null,info.Box),executable,detail=>remoteDetail=detail,token);
                        snapshot=result.Snapshot??throw new IOException("sandbox.preferences.failed");
                        if(snapshot.Account!=account.AccountKey||snapshot.Player!=player||snapshot.Parts!=parts)throw new InvalidDataException("sandbox.preferences.identity");
                        token.ThrowIfCancellationRequested();RequireGamesClosed(account.AccountKey);
                        stage="host-apply";
                        using var registry=DailyGamePreferenceStore.OpenRegistry(true);
                        return Apply(snapshot,managed,DailyGamePreferenceStore.DataDirectory,work,registry,()=>RequireGamesClosed(account.AccountKey));
                    }
                } finally {CleanWork(work);}
            } finally {DailySandbox.ConfigurationGate.Release();}
        } catch(Exception error) when(error is not OperationCanceledException) {
            RecordFailure(DailyIdentity.DataRoot,stage,direction,parts,box,error,remoteDetail);
            throw;
        }
    }
    private static async Task<Response> Remote(DailySandboxInfo info,Request request,string executable,Action<string> captureDetail,CancellationToken token)
    {
        string relative=Path.Combine("user","current","AppData","Local","BD2DailyAssistant","game-preferences","transfers",request.Nonce);
        string directory=Path.Combine(info.Root,relative);DailyCacheStorage.NoLinks(directory);Directory.CreateDirectory(directory);
        string input=Path.Combine(directory,"request.json"),output=Path.Combine(directory,"response.json");DailyJson.Write(input,request);
        try {
            token.ThrowIfCancellationRequested();
            // Once dispatched, await the receipt even if the window is closing.
            // Killing the relay midway through a write would leave the result unknown.
            await DailySandbox.Run(DailySandbox.Installation()!,"Start.exe",["/box:"+info.Box,"/silent","/wait",Path.GetFullPath(executable),HelperSwitch,request.Account,request.Nonce,info.Box],CancellationToken.None,TimeSpan.FromMinutes(2));
            var response=DailyJson.TryRead<Response>(output);
            if(!string.IsNullOrEmpty(response?.Detail))captureDetail(response.Detail);
            if(response?.Nonce!=request.Nonce)throw new IOException("sandbox.preferences.failed");
            if(response.Error.Length>0)throw new IOException(response.Error);
            return response;
        } finally {CleanWork(directory);}
    }
    public static void RunHelper(string account,string nonce,string? expectedBox=null)
    {
        string box=expectedBox??"";
        try {
            if(!DailyProfiles.ValidKey(account)||!Guid.TryParseExact(nonce,"N",out _))throw new InvalidDataException("sandbox.preferences.invalid");
            box=string.IsNullOrWhiteSpace(expectedBox)?DailySandbox.BoxName(account):expectedBox;
            if(!DailySandbox.ValidBoxName(box))throw new InvalidDataException("sandbox.preferences.identity");
            SandboxProcessScope.Require(box);
            string work=Path.Combine(LocalRoot,"transfers",nonce),input=Path.Combine(work,"request.json"),output=Path.Combine(work,"response.json");
            DailyCacheStorage.NoLinks(input);
            if(!File.Exists(input)||new FileInfo(input).Length>32*1024*1024)throw new InvalidDataException("sandbox.preferences.invalid");
            var request=DailyJson.TryRead<Request>(input)??throw new InvalidDataException("sandbox.preferences.invalid");
            Response response;
            try {
                if(request.Schema!=1||request.Account!=account||request.Nonce!=nonce||!File.Exists(request.Game)
                    ||!string.IsNullOrEmpty(request.Box)&&!request.Box.Equals(box,StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("sandbox.preferences.identity");
                RequireGamesClosed(account);string managed=Path.Combine(Path.GetDirectoryName(request.Game)!,"BrownDust II_Data","Managed");
                if(request.Snapshot is {} snapshot) {
                    if(snapshot.Account!=account||snapshot.Player!=request.Player||snapshot.Parts!=request.Parts)throw new InvalidDataException("sandbox.preferences.identity");
                    using var registry=DailyGamePreferenceStore.OpenRegistry(true);
                    response=new(nonce,null,Apply(snapshot,managed,DailyGamePreferenceStore.DataDirectory,work,registry,()=>RequireGamesClosed(account),allowTargetRepair:true),"");
                } else {
                    using var registry=DailyGamePreferenceStore.OpenRegistry(false);
                    response=new(nonce,DailyGamePreferenceStore.Export(account,request.Player,request.Parts,managed,DailyGamePreferenceStore.DataDirectory,work,registry),null,"");
                }
            } catch(Exception error) {
                RecordFailure(DailyIdentity.DataRoot,request.Snapshot!=null?"helper-apply":"helper-export",null,request.Parts,box,error);
                response=new(nonce,null,null,ErrorCode(error),error.ToString());
            }
            DailyJson.Write(output,response);
        } catch(Exception error) {
            RecordFailure(DailyIdentity.DataRoot,"helper-bootstrap",null,GamePreferenceParts.None,box,error);
            throw;
        }
    }
    internal static GamePreferenceTransferResult Apply(GamePreferenceSnapshot source,string managed,string data,string work,Microsoft.Win32.RegistryKey registry,Action requireIdle,string? backupRoot=null,bool allowTargetRepair=false)
    {
        DailyGamePreferenceStore.Validate(source);requireIdle();
        byte[]? before=null,after=null;string? target=null;
        if(source.Parts.HasFlag(GamePreferenceParts.Personal)) {
            var codec=GamePreferenceCodec.Read(managed);target=Path.Combine(data,codec.FileName);
            DailyGamePreferenceStore.RequireClosedDatabase(target);
            if(!File.Exists(target))throw new InvalidDataException("sandbox.preferences.target_empty");
            before=DailyGamePreferenceStore.Read(target);
            after=DailyGamePreferenceStore.PrepareDatabase(source,before,codec,work,allowTargetRepair);
        }
        var oldValues=DailyGamePreferenceStore.ReadValues(registry,source.Parts,source.Owner);
        var previous=source with{Tables=[],Values=oldValues};
        string backup=Path.Combine(backupRoot??Path.Combine(LocalRoot,"backups"),source.Account,DateTimeOffset.UtcNow.ToString("yyyyMMdd-HHmmss-fff")+"-"+Guid.NewGuid().ToString("N"));
        DailyCacheStorage.NoLinks(backup);Directory.CreateDirectory(backup);
        DailyJson.Write(Path.Combine(backup,"settings.json"),previous);
        if(before!=null)File.WriteAllBytes(Path.Combine(backup,"database.bin"),before);
        requireIdle();
        if(!DailyGamePreferenceStore.ValuesEqual(oldValues,DailyGamePreferenceStore.ReadValues(registry,source.Parts,source.Owner))||
            target!=null&&!DailyGamePreferenceStore.Read(target).AsSpan().SequenceEqual(before))throw new IOException("sandbox.preferences.changed");
        bool databaseWritten=false,registryStarted=false;
        try {
            if(target!=null){databaseWritten=true;Replace(target,after!);}
            registryStarted=true;DailyGamePreferenceStore.WriteValues(registry,source);
            DailyJson.Write(Path.Combine(backup,"result.json"),new{state="completed",atUtc=DateTimeOffset.UtcNow,source.Parts,tables=source.Tables.Length,settings=source.Values.Length});
            return new(source.Tables.Length,source.Values.Length,backup);
        } catch {
            try {
                if(databaseWritten)Replace(target!,before!);
                if(registryStarted&&!DailyGamePreferenceStore.ValuesEqual(oldValues,DailyGamePreferenceStore.ReadValues(registry,source.Parts,source.Owner)))
                    DailyGamePreferenceStore.WriteValues(registry,previous);
                DailyJson.Write(Path.Combine(backup,"result.json"),new{state="rolled-back",atUtc=DateTimeOffset.UtcNow});
            }catch {throw new IOException("sandbox.preferences.restore_failed");}
            throw;
        }
    }
    private static void Replace(string path,byte[] bytes)
    {
        DailyCacheStorage.NoLinks(path);
        if(Path.GetDirectoryName(path) is { Length: > 0 } parent)Directory.CreateDirectory(parent);
        string temp=path+".dustweave-"+Guid.NewGuid().ToString("N");
        try {using(var stream=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){stream.Write(bytes);stream.Flush(true);}
            File.Move(temp,path,true);
            if(!DailyGamePreferenceStore.Read(path).AsSpan().SequenceEqual(bytes))throw new IOException("sandbox.preferences.verify");
        }finally {if(File.Exists(temp))File.Delete(temp);}
    }
    private static void RequireGamesClosed(string account)
    {
        string expected=DailySandbox.BoxName(account);
        foreach(string name in new[]{"BrownDust II","Browndust2Starter"})foreach(var p in Process.GetProcessesByName(name))using(p) {
            string scope;try {scope=SandboxProcessScope.BoxOf(p.Id);}catch(IOException)when(p.HasExited){continue;}
            if(scope.Length==0||scope.Equals(expected,StringComparison.OrdinalIgnoreCase))throw new InvalidOperationException("sandbox.preferences.busy");
        }
    }
    private static void CleanWork(string directory)
    {
        // Only fixed transfer leaves owned by this operation; no recursive cleanup.
        foreach(string name in new[]{"request.json","response.json","source.db","target.db","target.db-journal","target-rebuilt.db","target-rebuilt.db-journal"}) {
            string file=Path.Combine(directory,name);try{DailyCacheStorage.NoLinks(file);if(File.Exists(file))File.Delete(file);}catch(IOException){}catch(UnauthorizedAccessException){}
        }
        try{if(Directory.Exists(directory)&&!Directory.EnumerateFileSystemEntries(directory).Any())Directory.Delete(directory);}catch(IOException){}catch(UnauthorizedAccessException){}
    }
}
