using System;
using System.Diagnostics;
using System.Reflection;
using System.Threading;
using HarmonyLib;
using Neo.Unity.Neon;
using Proto.Net;
using UnityEngine.SceneManagement;
namespace BD2Daily.Runtime
{
    internal sealed class RuntimeEngine
    {
        private static RuntimeEngine active;private Harmony harmony;private Timer heartbeat;private MethodInfo pump;private PropertyInfo player;
        private GuildRuntime guild;private StartupRuntime startup;private readonly InventoryRuntime inventory=new InventoryRuntime();private bool ticking;
        private static readonly Stopwatch MonoClock=Stopwatch.StartNew();
        private static readonly double MsPerTick=1000.0/Stopwatch.Frequency;
        private static long MonoTicks()=>TimeSpan.TicksPerDay+MonoClock.Elapsed.Ticks;
        private long nextRead;private long sequence;private readonly string instance=Guid.NewGuid().ToString("N");private int pid;private long start;
        private string cachedPlayerAccount="",cachedPlayerKey="";private long cachedOwnerIndex;
        private double maxTotal,maxIdentity,maxControl,maxStartup,maxGuild,maxWrite;
        private readonly object healthSync=new object();private string healthState="active",healthError="",frameStage="waiting_frame";private bool stopped;
        private void Health(string state,string error){lock(healthSync){healthState=state;healthError=error;}}
        private void Heartbeat(){lock(healthSync){if(!stopped)Loader.WriteStatus(healthState,healthError);}}
        internal void Start()
        {
            if(harmony!=null)return;SuiteRuntime.Start();
            var game=typeof(UserDBInfo).Assembly;
            player=game.GetType(ClientNames.DataType,true).GetProperty(ClientNames.DataProperty,BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Static);
            pump=game.GetType(ClientNames.PumpType,true).GetMethod(ClientNames.PumpMethod,BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance,null,Type.EmptyTypes,null);
            if(player==null||pump==null)throw new MissingMemberException("Daily identity interface missing");
            using(var p=Process.GetCurrentProcess()){pid=p.Id;start=p.StartTime.ToUniversalTime().Ticks;}
            BD2.LocalIpc.LoadingTrace.Start();try{LoadingTraceHooks.Start();}catch(Exception e){BD2.LocalIpc.LoadingTrace.Note("hook-setup-failed",e.GetType().Name);}
            active=this;harmony=new Harmony("bd2.daily.identity.v1");harmony.Patch(pump,postfix:new HarmonyMethod(typeof(RuntimeEngine).GetMethod("AfterFrame",BindingFlags.NonPublic|BindingFlags.Static)));
            guild=new GuildRuntime();guild.Start();startup=new StartupRuntime();
            UnityEngine.Canvas.willRenderCanvases+=AfterFrame;
            heartbeat=new Timer(_=>Heartbeat(),null,0,1000);
        }
        private static void AfterFrame(){var a=active;if(a==null||a.ticking||BD2.LocalIpc.LoadingTrace.Paused)return;if(!BD2.LocalIpc.LoadingTrace.Enabled&&MonoTicks()<a.nextRead)return;a.ticking=true;long trace=BD2.LocalIpc.LoadingTrace.Begin("common.frame");try{a.Tick();}catch(Exception ex){a.Health("error",a.frameStage+": "+ex.GetBaseException().GetType().Name+": "+ex.GetBaseException().Message);a.Heartbeat();}finally{BD2.LocalIpc.LoadingTrace.End("common.frame",trace);a.ticking=false;}}
        private void Tick()
        {
            var monoNow=MonoTicks();if(monoNow<nextRead)return;nextRead=monoNow+TimeSpan.FromMilliseconds(500).Ticks;
            var now=DateTime.UtcNow.Ticks;
            long t0=Stopwatch.GetTimestamp();
            var snapshot=new DailySnapshot{ProcessId=pid,ProcessStartTicks=start,InstanceId=instance,Sequence=++sequence,FrameUtcTicks=now};
            frameStage="identity-read";
            try{
                snapshot.Scene=SceneManager.GetActiveScene().name??"";
                string accountKey;
                if(!SdkIdentity.TryRead(out accountKey))snapshot.State="waiting_sdk";
                else {
                snapshot.AccountKey=accountKey;
                var user=(UserDBInfo)player.GetValue(null,null);
                if(user!=null&&user.OwnerIndex>0&&!string.IsNullOrEmpty(snapshot.AccountKey)){
                    if(user.OwnerIndex==cachedOwnerIndex&&snapshot.AccountKey==cachedPlayerAccount&&cachedPlayerKey.Length>0)snapshot.PlayerKey=cachedPlayerKey;
                    else{cachedPlayerKey=DailyIdentity.PlayerKey(snapshot.AccountKey,user.OwnerIndex);cachedPlayerAccount=snapshot.AccountKey;cachedOwnerIndex=user.OwnerIndex;snapshot.PlayerKey=cachedPlayerKey;}
                    snapshot.PlayerName=user.UserId??"";snapshot.State="identified";
                }else snapshot.State=string.IsNullOrEmpty(snapshot.AccountKey)?"waiting_login":"waiting_player";
                var lease=LocalStorage.Read<DailyLease>("lease.json");if(lease!=null&&lease.Matches(snapshot,now))snapshot.LeaseOwner=lease.Owner;}
            }catch(Exception ex){snapshot.State="read_error";snapshot.ErrorCode=ex.GetBaseException().GetType().Name;}
            long t1=Stopwatch.GetTimestamp();double mark=(t1-t0)*MsPerTick;maxIdentity=Math.Max(maxIdentity,mark);
            bool urgentUi=!string.IsNullOrEmpty(snapshot.LeaseOwner)||(guild!=null&&guild.RecentActivity(now))||SuiteRuntime.DailyRunning||LocalStorage.Exists("startup-permit.json")||LocalStorage.Exists("guild-command.json");
            frameStage="startup-observation";
            try{if(startup!=null)startup.Tick(snapshot,!SuiteRuntime.ToolActive,monoNow,urgentUi);}catch(Exception ex){
                if(snapshot.Startup==null)snapshot.Startup=new StartupObservation();
                snapshot.Startup.Ready=false;snapshot.Startup.ClickEnabled=false;snapshot.Startup.DownloadReady=false;
                snapshot.Startup.BlockReason="启动页读取／操作异常："+ex.GetBaseException().Message;
            }
            long t2=Stopwatch.GetTimestamp();maxStartup=Math.Max(maxStartup,(t2-t1)*MsPerTick);
            try{if(guild!=null&&snapshot.State!="waiting_sdk"&&snapshot.State!="read_error")guild.Tick(snapshot,!SuiteRuntime.ToolActive,startup==null?null:startup.LastActiveSurfaces);}catch(Exception ex){snapshot.Guild=new GuildObservation{Error=ex.GetBaseException().Message};}
            finally{if(startup!=null)startup.LastActiveSurfaces=null;}
            long t3=Stopwatch.GetTimestamp();double observed=(t3-t0)*MsPerTick;maxGuild=Math.Max(maxGuild,(t3-t2)*MsPerTick);
            snapshot.ObserverMaxMs=Math.Max(maxTotal,observed);snapshot.ObserverIdentityMs=maxIdentity;snapshot.ObserverControlMs=maxControl;
            snapshot.ObserverStartupMs=maxStartup;snapshot.ObserverGuildMs=maxGuild;snapshot.ObserverWriteMs=maxWrite;
            // Publish identity after observing loading/title state, but before
            // unrelated module ownership/status callbacks. A failed module must
            // not starve the shared identity mailbox for every account/tool.
            frameStage="identity-publish";LocalStorage.Write("snapshot.json",snapshot);
            try{inventory.Tick(snapshot);}catch(Exception ex){BD2.LocalIpc.LoadingTrace.Note("inventory-read",ex.GetBaseException().Message);}
            long t4=Stopwatch.GetTimestamp();maxWrite=Math.Max(maxWrite,(t4-t3)*MsPerTick);
            string moduleError="";
            frameStage="module-control";
            try{SuiteRuntime.Tick(snapshot);}catch(Exception ex){moduleError="module-control: "+ex.GetBaseException().GetType().Name+": "+ex.GetBaseException().Message;}
            long t5=Stopwatch.GetTimestamp();maxControl=Math.Max(maxControl,(t5-t4)*MsPerTick);
            Health("active",moduleError);
            if(BD2.LocalIpc.LoadingTrace.Enabled)BD2.LocalIpc.LoadingTrace.Note("scene",snapshot.Scene+";loading="+snapshot.Loading+";state="+snapshot.State+";frame="+UnityEngine.Time.frameCount+";focused="+UnityEngine.Application.isFocused+";background="+UnityEngine.Application.runInBackground+";scale="+UnityEngine.Time.timeScale);
            LoadingTraceHooks.Observe();
            maxTotal=Math.Max(maxTotal,(Stopwatch.GetTimestamp()-t0)*MsPerTick);
        }
        internal void PrepareHandoff(){SuiteRuntime.Stop();}
        internal string HandoffBusy(){return SuiteRuntime.Busy()!=""?SuiteRuntime.Busy():ticking?"observer frame":guild!=null&&guild.HandoffBusy?"guild attendance response":"";}
        internal void Stop(){lock(healthSync){stopped=true;}LoadingTraceHooks.Stop();SuiteRuntime.Dispose();UnityEngine.Canvas.willRenderCanvases-=AfterFrame;active=null;startup=null;guild?.Stop();guild=null;heartbeat?.Dispose();heartbeat=null;if(harmony!=null&&pump!=null)harmony.Unpatch(pump,HarmonyPatchType.All,harmony.Id);harmony=null;}
    }
}


