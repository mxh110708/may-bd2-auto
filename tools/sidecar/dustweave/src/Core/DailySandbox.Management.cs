using Dustweave.Accounts;
using Dustweave.Compatibility;

namespace Dustweave;

public sealed record DailySandboxInfo(string Box,string Root,bool Exists,string Issue,DailySandboxProcess[] Processes)
{
    public bool Running => Processes.Length>0;
    public bool CanRemove => Exists && !Running && Issue is "" or "sandbox.manage.removal_pending";
}

public static partial class DailySandbox
{
    internal sealed record RemovalIntent(int Schema,string Account,string Box,string Root,DailySandboxRequest Owner);
    internal static DailySandboxRequest? RemovalOwner(string state,string account,string box,string root)
    {
        var intent=DailyJson.TryRead<RemovalIntent>(Path.Combine(state,"removal.json"));
        if(intent==null)return null;
        if(intent.Schema!=1||intent.Account!=account||!intent.Box.Equals(box,StringComparison.OrdinalIgnoreCase)
            ||!SandboxConfiguration.SameRoot(intent.Root,root))throw new InvalidDataException("sandbox.manage.not_owned");
        ValidateManagedRoot(account,state,root,intent.Owner);
        return intent.Owner;
    }
    internal static void RequireNotRemoving(string state)
    {
        if(File.Exists(Path.Combine(state,"removal.json")))throw new InvalidOperationException("sandbox.manage.removal_pending");
    }
    internal static void ValidateManagedRoot(string account,string state,string configuredRoot,DailySandboxRequest? registered)
    {
        string expected=StateDirectory(account);
        if(!SandboxConfiguration.SameRoot(state,expected)||registered?.Account!=account||!ValidBoxName(registered.Box)
            ||!registered.Box.Equals(BoxName(account),StringComparison.OrdinalIgnoreCase)
            ||!SandboxConfiguration.SameRoot(configuredRoot,Path.Combine(expected,"root")))
            throw new InvalidDataException("sandbox.manage.not_owned");
        DailyCacheStorage.NoLinks(expected);DailyCacheStorage.NoLinks(configuredRoot);
    }
    public static async Task<DailySandboxInfo> InspectSpaceAsync(string account,CancellationToken token)
    {
        RequireHost();string state=StateDirectory(account),box=BoxName(account),root=Path.Combine(state,"root");
        string installation=Installation()??throw new InvalidOperationException("parallel.install_required");
        SandboxProcessScope.RequireAvailable();
        bool configured=SandboxConfiguration.Boxes(installation).Contains(box,StringComparer.OrdinalIgnoreCase);
        var owned=DailyJson.TryRead<DailySandboxRequest>(Path.Combine(state,"instance.json"))??RemovalOwner(state,account,box,root);
        string issue="";
        if(configured) {
            string actual=await Run(installation,"SbieIni.exe",["query",box,"FileRootPath"],token);
            try {ValidateManagedRoot(account,state,actual.Trim(),owned);}catch(InvalidDataException){issue="sandbox.repair.required";}
        } else if(owned!=null||(Directory.Exists(root)&&Directory.EnumerateFileSystemEntries(root).Any()))issue="sandbox.repair.required";
        if(File.Exists(Path.Combine(state,"removal.json")) && owned?.Account==account)issue="sandbox.manage.removal_pending";
        var processes=configured ? await DailySandboxProcesses.ReadAsync(installation,box,token) : [];
        return new(box,root,configured||owned!=null||(Directory.Exists(root)&&Directory.EnumerateFileSystemEntries(root).Any()),issue,processes);
    }
    public static async Task SaveFileModeAsync(DailySandboxFileMode mode,CancellationToken token)
    {
        RequireHost();await ConfigurationGate.WaitAsync(token);
        try {new DailySandboxPreferences(Mode:mode).Save();}
        finally {ConfigurationGate.Release();}
    }
    public static async Task CreateSpaceAsync(DailyAccount account,string executable,Action<string> progress,CancellationToken token)
    {
        RequireHost();if(!account.Valid)throw new InvalidDataException("run.account_unavailable");
        await ConfigurationGate.WaitAsync(token);
        try {
            string state=StateDirectory(account.AccountKey);RequireNotRemoving(state);
            _=Installation()??throw new InvalidOperationException("parallel.install_required");
            await DailySandboxStartup.EnsureAsync(token).ConfigureAwait(false);
            await DailySandboxRegistration.EnsureAsync(account.AccountKey,token);
            string game=GameLauncher.ResolveExecutable();
            var request=new DailySandboxRequest(BoxName(account.AccountKey),account.SlotNumber,account.AccountKey,account.Name,game,DateTimeOffset.UtcNow)
                {FileMode=DailySandboxPreferences.Read().Mode,ClientKey=await Task.Run(()=>ClientInputs.ReadGame(game),token)};
            Validate(request);Directory.CreateDirectory(state);
            await PrepareSpaceAsync(request,executable,progress,token);
        } finally {ConfigurationGate.Release();}
    }
    public static async Task RemoveSpaceAsync(string account,string executable,Action<string> progress,CancellationToken token)
    {
        RequireHost();await ConfigurationGate.WaitAsync(token);
        try {
            string state=StateDirectory(account),box=BoxName(account),root=Path.Combine(state,"root"),marker=Path.Combine(state,"instance.json");
            string installation=Installation()??throw new InvalidOperationException("parallel.install_required");
            var owned=DailyJson.TryRead<DailySandboxRequest>(marker)??RemovalOwner(state,account,box,root);
            bool configured=SandboxConfiguration.Boxes(installation).Contains(box,StringComparer.OrdinalIgnoreCase);
            string pending=Path.Combine(state,"removal.json");
            if(!configured && !File.Exists(pending))throw new InvalidDataException("sandbox.manage.not_owned");
            string actual=configured?(await Run(installation,"SbieIni.exe",["query",box,"FileRootPath"],token)).Trim():root;
            ValidateManagedRoot(account,state,actual,owned);
            // Another alias must never retain access to a root being removed.
            foreach(string alias in SandboxConfiguration.Boxes(installation).Where(x=>!x.Equals(box,StringComparison.OrdinalIgnoreCase)))
                if(SandboxConfiguration.SameRoot(await Run(installation,"SbieIni.exe",["query",alias,"FileRootPath"],token),root))
                    throw new InvalidDataException("sandbox.manage.alias");
            if(File.Exists(DailyLoadingFileTransaction.Pending(root)))throw new InvalidOperationException("sandbox.manage.recovery_pending");
            if(configured) {
                await DailySandboxProcesses.WaitIdleAsync(installation,box,state,token);
                // No third-party deletion hooks execute as a side effect of this action.
                foreach(string setting in new[]{"DeleteCommand","OnBoxDelete","OnBoxTerminate","OnFileRecovery"})
                    if(!string.IsNullOrWhiteSpace(SandboxConfiguration.Read(installation,box,setting,includeTemplates:true)))throw new InvalidDataException("sandbox.manage.custom_delete");
                if(!File.Exists(pending)) {
                    progress("sandbox.manage.collecting");
                    await DailySandboxSessions.CollectAsync(account,new SessionVault(),executable,token);
                    await DailySandboxProcesses.WaitIdleAsync(installation,box,state,token);
                    DailyAccountProgress.ImportSandbox(DailyIdentity.DataRoot,account,force:true,requireSuccess:true);
                }
            }
            DailyJson.Write(pending,new RemovalIntent(1,account,box,root,owned!));
            progress("sandbox.manage.removing");
            if(configured) {
                // Sandboxie's own deletion handles its registry hive, long names and
                // reparse entries. Recheck exact ownership immediately before removal.
                ValidateManagedRoot(account,state,await Run(installation,"SbieIni.exe",["query",box,"FileRootPath"],token),owned);
                await DailySandboxProcesses.WaitIdleAsync(installation,box,state,token);
                await Run(installation,"Start.exe",["/box:"+box,"/silent","delete_sandbox"],token,TimeSpan.FromMinutes(3));
                if(Directory.Exists(root)&&Directory.EnumerateFileSystemEntries(root).Any())throw new IOException("sandbox.manage.remove_incomplete");
                await Run(installation,"SbieIni.exe",["set",box,"*",""],token);
                if(SandboxConfiguration.Boxes(installation).Contains(box,StringComparer.OrdinalIgnoreCase))throw new IOException("sandbox.manage.remove_incomplete");
            } else if(Directory.Exists(root)&&Directory.EnumerateFileSystemEntries(root).Any())throw new IOException("sandbox.manage.remove_incomplete");
            foreach(string name in new[]{"game-program-recovery","game-table-recovery"}) {
                string recovery=Path.GetFullPath(Path.Combine(state,name));
                if(!recovery.StartsWith(Path.GetFullPath(state)+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("sandbox.manage.not_owned");
                if(!Directory.Exists(recovery))continue;
                void CheckTree(string path){DailyCacheStorage.NoLinks(path);if(Directory.Exists(path))foreach(string child in Directory.EnumerateFileSystemEntries(path))CheckTree(child);}
                CheckTree(recovery);token.ThrowIfCancellationRequested();Directory.Delete(recovery,true);
            }
            // Never delete the host account/vault, daily settings or merged progress.
            File.Delete(marker);File.Delete(pending);
        } finally {ConfigurationGate.Release();}
    }
    internal sealed record BrokenSpaceTransport(
        Func<string[]> Boxes,
        Func<string,CancellationToken,Task<string>> QueryRoot,
        Func<string,CancellationToken,Task<DailySandboxProcess[]>> ReadProcesses,
        Func<string,string,string> ReadSetting,
        Func<string,CancellationToken,Task> DeleteSandbox,
        Func<string,CancellationToken,Task> RemoveBoxConfig);
    public static async Task ResetBrokenSpaceAsync(string account,Action<string> progress,CancellationToken token)
    {
        RequireHost();await ConfigurationGate.WaitAsync(token);
        try {
            string installation=Installation()??throw new InvalidOperationException("parallel.install_required");
            await DailySandboxStartup.EnsureAsync(token).ConfigureAwait(false);
            SandboxProcessScope.RequireAvailable();
            var transport=new BrokenSpaceTransport(
                ()=>SandboxConfiguration.Boxes(installation),
                (b,t)=>Run(installation,"SbieIni.exe",["query",b,"FileRootPath"],t),
                (b,t)=>DailySandboxProcesses.ReadAsync(installation,b,t),
                (b,setting)=>SandboxConfiguration.Read(installation,b,setting,includeTemplates:true),
                (b,t)=>Run(installation,"Start.exe",["/box:"+b,"/silent","delete_sandbox"],t,TimeSpan.FromMinutes(3)),
                async (b,t)=>{
                    await Run(installation,"SbieIni.exe",["set",b,"*",""],t);
                    if(SandboxConfiguration.Boxes(installation).Contains(b,StringComparer.OrdinalIgnoreCase))
                        throw new IOException("sandbox.manage.remove_incomplete");
                });
            await ResetBrokenSpaceCoreAsync(account,StateDirectory(account),transport,progress,token);
        } finally {ConfigurationGate.Release();}
    }
    internal static async Task ResetBrokenSpaceCoreAsync(string account,string state,BrokenSpaceTransport transport,Action<string> progress,CancellationToken token)
    {
        string canonical=CanonicalBoxName(account);
        if(!Path.GetFileName(Path.TrimEndingDirectorySeparator(Path.GetFullPath(state))).Equals(canonical,StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("sandbox.manage.not_owned");
        RequireNotRemoving(state);
        string root=Path.Combine(state,"root"),marker=Path.Combine(state,"instance.json");
        if(Directory.Exists(state))DailyCacheStorage.NoLinks(state);
        if(Directory.Exists(root))DailyCacheStorage.NoLinks(root);
        var owned=DailyJson.TryRead<DailySandboxRequest>(marker);
        if(owned!=null&&owned.Account!=account)throw new InvalidDataException("sandbox.repair.other_account");
        string bindingPath=Path.Combine(root,"user","current","AppData","Local","BD2DailyAssistant","sandbox-binding.json");
        var binding=DailyJson.TryRead<DailySandboxBinding>(bindingPath);
        if(binding!=null&&binding.Account!=account)throw new InvalidDataException("sandbox.repair.other_account");
        if(File.Exists(DailyLoadingFileTransaction.Pending(root)))throw new InvalidOperationException("sandbox.manage.recovery_pending");
        var matchingBoxes=new List<string>();
        string expectedBox=owned!=null&&ValidBoxName(owned.Box)?owned.Box:canonical;
        var names=transport.Boxes().Where(ValidBoxName).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        foreach(string candidate in names)
        {
            token.ThrowIfCancellationRequested();
            string boxRoot=(await transport.QueryRoot(candidate,token).ConfigureAwait(false)).Trim();
            if(DailySandboxRepair.ProofIssue(account,state,boxRoot).Length==0)
                throw new InvalidOperationException("sandbox.repair.bindable_exists");
            if(boxRoot.Length>0&&SandboxConfiguration.SameRoot(boxRoot,root))
                matchingBoxes.Add(candidate);
            else if(boxRoot.Length>0&&(candidate.Equals(canonical,StringComparison.OrdinalIgnoreCase)||candidate.Equals(expectedBox,StringComparison.OrdinalIgnoreCase)))
                throw new InvalidDataException("sandbox.repair.foreign_box");
        }
        bool healthy=owned!=null&&matchingBoxes.Count==1&&matchingBoxes[0].Equals(expectedBox,StringComparison.OrdinalIgnoreCase)
            &&ValidBoxName(owned.Box)&&owned.Account==account;
        if(healthy)throw new InvalidOperationException("sandbox.repair.not_needed");
        if(matchingBoxes.Count==0&&!Directory.Exists(state))return;
        foreach(string boxName in matchingBoxes)
        {
            if((await transport.ReadProcesses(boxName,token).ConfigureAwait(false)).Length!=0)
                throw new InvalidOperationException("sandbox.repair.running");
            foreach(string setting in new[]{"DeleteCommand","OnBoxDelete","OnBoxTerminate","OnFileRecovery"})
                if(!string.IsNullOrWhiteSpace(transport.ReadSetting(boxName,setting)))
                    throw new InvalidDataException("sandbox.manage.custom_delete");
        }
        void CheckTree(string path)
        {
            DailyCacheStorage.NoLinks(path);
            if(!Directory.Exists(path))return;
            foreach(string child in Directory.EnumerateFileSystemEntries(path))
            {
                token.ThrowIfCancellationRequested();
                CheckTree(child);
            }
        }
        if(Directory.Exists(state))CheckTree(state);
        progress("sandbox.repair.resetting");
        foreach(string boxName in matchingBoxes)
        {
            if((await transport.ReadProcesses(boxName,token).ConfigureAwait(false)).Length!=0)
                throw new InvalidOperationException("sandbox.repair.running");
            await transport.DeleteSandbox(boxName,token).ConfigureAwait(false);
            await transport.RemoveBoxConfig(boxName,token).ConfigureAwait(false);
        }
        if(Directory.Exists(state))
        {
            CheckTree(state);
            ClearReadOnlyTree(state,token);
            try {Directory.Delete(state,true);}
            catch(Exception error) when(error is IOException or UnauthorizedAccessException)
            {throw new IOException("sandbox.manage.remove_incomplete",error);}
            if(Directory.Exists(state))throw new IOException("sandbox.manage.remove_incomplete");
        }
    }
    private static void ClearReadOnlyTree(string directory,CancellationToken token)
    {
        foreach(string entry in Directory.EnumerateFileSystemEntries(directory))
        {
            token.ThrowIfCancellationRequested();
            DailyCacheStorage.NoLinks(entry);
            var attrs=File.GetAttributes(entry);
            if((attrs&FileAttributes.Directory)!=0)ClearReadOnlyTree(entry,token);
            if((attrs&FileAttributes.ReadOnly)!=0)File.SetAttributes(entry,attrs&~FileAttributes.ReadOnly);
        }
        var rootAttrs=File.GetAttributes(directory);
        if((rootAttrs&FileAttributes.ReadOnly)!=0)File.SetAttributes(directory,rootAttrs&~FileAttributes.ReadOnly);
    }
}
