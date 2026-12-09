using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Cryptography;
using System.Text;
using UnityEngine;
using gamfs;
using UnityEngine.UI;
using UnityEngine.SceneManagement;
using UnityEngine.EventSystems;
namespace BD2Daily.Live {
 public static class Bridge {
  private static readonly string root=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"BD2DailyAssistant");
  private static readonly string live=Path.Combine(root,"live");
  private static readonly string pausePath=Path.Combine(live,"pause"),commandPath=Path.Combine(live,"command.json"),snapshotPath=Path.Combine(live,"snapshot.json"),legacyPath=Path.Combine(live,"legacy-observation"),performancePath=Path.Combine(live,"performance.json"),errorPath=Path.Combine(live,"error.json"),runtimePath=Path.Combine(live,"runtime.json"),attachedPath=Path.Combine(live,"attached.json"),receiptsDir=Path.Combine(live,"receipts");
  private static readonly string identityPath=Path.Combine(root,"snapshot.json"),leasePath=Path.Combine(root,"lease.json"),startupPermitPath=Path.Combine(root,"startup-permit.json");
  private static readonly string instance=Guid.NewGuid().ToString("N");
  private static bool installed,busy,retiring,resolver;private static BD2.LocalIpc.Handoff handoff;private static BD2.LocalIpc.MainThread pump;private static long next,sequence,start;private static int pid;
  private static volatile bool cachedPaused=true,dormant,channelActivated;
  private static long lastSeenWriteSeq=-1,lastSeenRemoteAccess,awakeUntilTicks;
  private static readonly double MsPerTick=1000.0/Stopwatch.Frequency;
  private static int lastFrame=-1,renderFrames,slowFrames;private static double maxFrameMs;
  private static long profileAt,workCheckAt;private static int profileCount;private static double observeMs,evidenceMs,writeMs,maxMs;
  private static Identity commonIdentity;
  internal static bool LegacyObservation;
  private static bool cachingFinds;
  private static readonly Dictionary<Type,UnityEngine.Object[]> foundByType=new Dictionary<Type,UnityEngine.Object[]>();
  private static readonly List<MonoBehaviour> uiComponents=new List<MonoBehaviour>(256);
  private static readonly List<string> tmpTexts=new List<string>(80),uiTexts=new List<string>(80);
  private static readonly Dictionary<int,string> observePaths=new Dictionary<int,string>(256);
  private static readonly List<Surface> observeSurfaces=new List<Surface>(32);
  private static readonly List<Target> observeChoices=new List<Target>(64);
  private static readonly HashSet<int> observePointerIds=new HashSet<int>();
  private static readonly string[] emptyStrings=new string[0];
  // Strictly non-interactive HUDs that never expose clickable $pointer targets or required Text.
  // OverheadManageUI is intentionally excluded because Cafeteria clicks its EventBubble via $pointer.
  private static readonly HashSet<string> skipPointerWalkTypes=new HashSet<string>(StringComparer.Ordinal){"CurrencyManageUI","DebtButton","NoticeUI","CharNoticeUI","DetailNoticeUI"};
  private static readonly ObservationMetadata metadata=new ObservationMetadata(typeof(MonoBehaviour));
  private static readonly FieldInfo battleResultFlagField=FindField(typeof(BattleResultUI),"ὮὩὪὪὦὤὯὯὧὨὪ");
  private static readonly FieldInfo eventMainReadyField=FindField(typeof(EventMainUI),"ὬὯὤὣὮὧὧὩὦὪὫ");
  private static readonly FieldInfo huntDispatchBusyField=FindField(typeof(HuntDispatchPopupUI),"ὣὭὠὤὧὠὡὮὣὢὦ");
  private static FieldInfo FindField(Type type,string name){for(var t=type;t!=null&&t!=typeof(MonoBehaviour);t=t.BaseType){var f=t.GetField(name,BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly);if(f!=null)return f;}return null;}
  [ThreadStatic] private static Dictionary<Type,DataContractJsonSerializer> serializers;
  internal static DataContractJsonSerializer Serializer(Type type){
   var map=serializers;if(map==null)serializers=map=new Dictionary<Type,DataContractJsonSerializer>();
   DataContractJsonSerializer s;if(!map.TryGetValue(type,out s))map[type]=s=new DataContractJsonSerializer(type);return s;
  }
  internal static IEnumerable<UnityEngine.Object> Find(Type type){
   if(typeof(UIBase).IsAssignableFrom(type))return uis.Values.Where(u=>u!=null&&type.IsInstanceOfType(u)).Cast<UnityEngine.Object>();
   if(!typeof(MonoBehaviour).IsAssignableFrom(type))throw new InvalidOperationException("Observation type must be a scene component");
   UnityEngine.Object[] cached;
   if(cachingFinds&&foundByType.TryGetValue(type,out cached))return cached;
   var raw=UnityEngine.Object.FindObjectsOfType(type);
   if(raw.Length>0){
    int liveCount=0;
    for(int i=0;i<raw.Length;i++)if(raw[i]!=null)liveCount++;
    if(liveCount!=raw.Length){
     var filtered=new UnityEngine.Object[liveCount];int k=0;
     for(int i=0;i<raw.Length;i++)if(raw[i]!=null)filtered[k++]=raw[i];
     raw=filtered;
    }
   }
   if(cachingFinds)foundByType[type]=raw;
   return raw;
  }
  private static FieldObjectBase approachTarget;private static int approachMap;private static long approachUntil;private static bool approachContact;
  private static bool mainlineStealthNav;private static long squareNavUntil;private static string squareNavScene="";
  static void TickApproach(){
   try{TickApproachCore();}catch(Exception ex){approachTarget=null;Status("active","Travel approach failed: "+ex.Message);}
  }
  static void TickApproachCore(){
   if(approachTarget==null)return;
   var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;if(field==null||field.ὮὬὬὮὠὮὪὠὧὩὪ==null){approachTarget=null;return;}var player=field.ὪὨὯὢὫὮὨὩὮὡὬ;
   if(retiring||DateTime.UtcNow.Ticks>approachUntil||player==null||field.ὮὬὬὮὠὮὪὠὧὩὪ.Id!=approachMap){approachTarget=null;if(player!=null)field.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);return;}
   var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;
   if(move.ὠὭὬὪὫὣὠὡὡὠὫ==MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.DontMove){approachTarget=null;return;}
   var gate=approachTarget as GateSpotData;var collider=gate==null?null:gate.ὣὥὥὮὣὧὢὠὡὨὬ;var body=move.ὬὨὡὫὭὮὠὡὧὦὭ;
   // Loading may place the player inside a trigger before gameplay accepts it.
   // Reconcile only an actual physical overlap, once, using the game's guarded handler.
   UnityEngine.Vector3 normal;float depth;
   if(!approachContact&&collider!=null&&collider.enabled&&body!=null&&body.enabled&&UnityEngine.Physics.ComputePenetration(body,body.transform.position,body.transform.rotation,collider,collider.transform.position,collider.transform.rotation,out normal,out depth)){
    approachContact=true;approachTarget=null;squareNavUntil=0;player.OnTriggerEnter(collider);return;
   }
   var point=collider==null?approachTarget.transform.position:collider.bounds.center;var direction=point-player.transform.position;direction.y=0;
   if(direction.sqrMagnitude<.0001f){approachTarget=null;field.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);return;}
   move.ChangeMoveType(MoveController.ὧὮὧὠὢὢὦὪὭὢὨ.CharController);player.SetRotation(direction.normalized);player.SetMoveStart();
  }
  // Keep the guard through arrival, result waits and menu transitions too.
  // The daily runner pauses this channel when stopped; handoff retires it.
  private static void SyncMailboxFlags(){
   long seq=BD2.LocalIpc.RuntimeFiles.WriteSequence;
   if(seq>0&&seq==lastSeenWriteSeq)return;
   cachedPaused=BD2.LocalIpc.RuntimeFiles.Exists(pausePath);
   LegacyObservation=BD2.LocalIpc.RuntimeFiles.Exists(legacyPath);
   lastSeenWriteSeq=seq;
  }
  internal static bool IsDormant { get { return dormant; } }
  internal static bool DailyActionsActive { get { return installed&&CollectionReadAllowed; } }
  internal static Frame CurrentFrame { get { return frame; } }
  internal static bool CollectionReadAllowed { get { if(retiring)return false;SyncMailboxFlags();return !cachedPaused; } }
  internal static void ReleaseFieldNavigation(){FieldRoutePilot.Cancel("npc_navigation_handoff");squareNavUntil=0;mainlineStealthNav=false;approachTarget=null;}
  private static Frame frame;private static Receipt pending;
  private static readonly Dictionary<int,UIBase> uis=new Dictionary<int,UIBase>();
  private static readonly Dictionary<int,GameObject> targets=new Dictionary<int,GameObject>();
  [DataContract] private sealed class Identity {
   [DataMember] public int ProcessId;[DataMember] public long ProcessStartTicks,FrameUtcTicks;
   [DataMember] public string AccountKey,PlayerKey,State,Scene;
   [DataMember] public double ObserverMaxMs,ObserverIdentityMs,ObserverControlMs,ObserverStartupMs,ObserverGuildMs,ObserverWriteMs;
  }
  [DataContract] private sealed class Performance {
   [DataMember]public long AtUtcTicks;[DataMember]public int Count,TargetFps,RenderFrames,SlowFrames;[DataMember]public double MaxFrameMs;
   [DataMember]public double ObserveMs,EvidenceMs,WriteMs,MaxMs,FrameDeltaMs,TimeScale;
   [DataMember]public double CommonMaxMs,CommonIdentityMs,CommonControlMs,CommonStartupMs,CommonGuildMs,CommonWriteMs;
   [DataMember]public bool Legacy,Focused;[DataMember]public string[] Reads;
  }
  [DataContract] private sealed class Lease {[DataMember]public long ExpiresUtcTicks;[DataMember]public string Owner;}
  private static Assembly harmonyAssembly;
  public static void Load(){
   if(!resolver){AppDomain.CurrentDomain.AssemblyResolve+=Resolve;resolver=true;}
   LoadHarmony();
   if(handoff==null)handoff=new BD2.LocalIpc.Handoff(typeof(Bridge).Assembly.FullName,"daily-live","daily",false,Start,Pause,HandoffBusy,Stop,Status);
   if(!handoff.IsActive&&!handoff.Pending)BD2.LocalIpc.RuntimeFiles.Start(live,BD2.LocalIpc.Build.Fingerprint,LiveProtocol.LiveEntries);
   handoff.Request(DateTime.UtcNow);if(pump==null)pump=new BD2.LocalIpc.MainThread(()=>{BD2.LocalIpc.LegacyPilots.Discover();handoff.Tick(DateTime.UtcNow);return handoff.Pending;},handoff.Fail);pump.Schedule();
  }
  private static Assembly Resolve(object sender,ResolveEventArgs args){return new AssemblyName(args.Name).Name=="0Harmony"?LoadHarmony():null;}
  private static Assembly LoadHarmony(){if(harmonyAssembly!=null)return harmonyAssembly;using(var s=typeof(Bridge).Assembly.GetManifestResourceStream("BD2Daily.Harmony.dll"))using(var b=new MemoryStream()){if(s==null)throw new InvalidDataException("日常执行组件缺少内置依赖，请更新完整工具包。");s.CopyTo(b);return harmonyAssembly=Assembly.Load(b.ToArray());}}
  [DataContract] sealed class ComponentStatus{[DataMember]public string State,Error;[DataMember]public long AtUtcTicks;}
  static void Status(string state,string error){if(!channelActivated&&state=="active"&&handoff!=null&&handoff.IsActive){BD2.LocalIpc.RuntimeFiles.Activate();channelActivated=true;}Write(runtimePath,new ComponentStatus{State=state,Error=error,AtUtcTicks=DateTime.UtcNow.Ticks});}
  static void Pause(){dormant=false;channelActivated=false;FieldPotNative.Cancel("component_handoff");FieldQuickbarNative.RestoreIfPending(frame);FieldRoutePilot.Cancel("component_handoff");SquareRoutePilot.Cancel("组件交接");retiring=true;BD2.LocalIpc.RuntimeFiles.Revoke();DispatchRecoveryNative.Cancel();MiniGamesNative.StopDice();WeeklyNpcNative.Stop();
   if(squareNavUntil>0){Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);squareNavUntil=0;mainlineStealthNav=false;approachTarget=null;}}
  static string HandoffBusy(){if(busy||pending!=null)return "command observation";if(PluginHost.HasActive)return "plugin tool operation";if(EquipmentToolsNative.Busy())return "native refinement";return Evidence.HandoffPending();}
  public static void Unload(){BD2.LocalIpc.MainThread.Drain(()=>{if(handoff!=null)handoff.Unload();},Status);}
  [System.Runtime.CompilerServices.MethodImpl(System.Runtime.CompilerServices.MethodImplOptions.NoInlining)]
  private static void Start(){lock(typeof(Bridge)){
   if(installed)return;retiring=false;dormant=false;channelActivated=false;lastSeenWriteSeq=-1;next=0;workCheckAt=0;profileAt=0;frame=null;BD2.LocalIpc.RuntimeFiles.Start(live,BD2.LocalIpc.Build.Fingerprint,LiveProtocol.LiveEntries);if(AppDomain.CurrentDomain.GetData("BD2.LocalIpc.SuiteModules.v1")!=null){BD2.LocalIpc.RuntimeFiles.Write(pausePath,new byte[0]);cachedPaused=true;}else cachedPaused=false;
   lastSeenRemoteAccess=BD2.LocalIpc.RuntimeFiles.LastRemoteAccessTicks;awakeUntilTicks=DateTime.UtcNow.Ticks+TimeSpan.TicksPerSecond*5;
   Directory.CreateDirectory(live);Directory.CreateDirectory(receiptsDir);Directory.CreateDirectory(Path.Combine(live,"claimed"));
   using(var p=Process.GetCurrentProcess()){pid=p.Id;start=p.StartTime.ToUniversalTime().Ticks;}
   // This passive extension coexists with the existing identity / guild evidence observer.
   // No autonomous action, no replacement of active game hooks, no game restart.
   UnityEngine.Canvas.willRenderCanvases+=Tick;installed=true;Evidence.Start(live);TalentSafetyNative.Start();TacticsLobbyReadiness.Start();
   Write(attachedPath,new Frame{ProcessId=pid,ProcessStartTicks=start,Instance=instance,AtUtcTicks=DateTime.UtcNow.Ticks});
  }}
  private static void Stop(){dormant=false;channelActivated=false;lastSeenWriteSeq=-1;next=0;workCheckAt=0;profileAt=0;frame=null;FieldPotNative.Cancel("component_unloaded");FieldRoutePilot.Cancel("component_unloaded");SquareRoutePilot.Cancel("组件卸载");if(resolver){AppDomain.CurrentDomain.AssemblyResolve-=Resolve;resolver=false;}DispatchRecoveryNative.Cancel();DailySettlementNative.Reset();MiniGamesNative.StopDice();WeeklyNpcNative.Stop();TalentSafetyNative.Stop();TacticsLobbyReadiness.Stop();PluginHost.Reset();Evidence.Stop();UnityEngine.Canvas.willRenderCanvases-=Tick;installed=false;cachingFinds=false;foundByType.Clear();uiComponents.Clear();tmpTexts.Clear();uiTexts.Clear();observePaths.Clear();observeSurfaces.Clear();observeChoices.Clear();observePointerIds.Clear();uis.Clear();targets.Clear();}
  private static T Read<T>(string file)where T:class{
   try{var serializer=Serializer(typeof(T));if(BD2.LocalIpc.RuntimeFiles.Handles(file)){var bytes=BD2.LocalIpc.RuntimeFiles.Read(file);if(bytes==null)return null;using(var memory=new MemoryStream(bytes))return(T)serializer.ReadObject(memory);}if(Path.GetDirectoryName(file)==root){var bytes=BD2.LocalIpc.PipeBroker.ReadCurrent(root,Path.GetFileName(file));if(bytes==null)return null;using(var memory=new MemoryStream(bytes))return(T)serializer.ReadObject(memory);}using(var f=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.Read|FileShare.Delete))return(T)serializer.ReadObject(f);}
   catch(FileNotFoundException){return null;}catch(DirectoryNotFoundException){return null;}
  }
  private static byte[] Serialize(object data){var serializer=Serializer(data.GetType());using(var memory=new MemoryStream()){serializer.WriteObject(memory,data);return memory.ToArray();}}
  private static void WriteBytes(string file,byte[] bytes,bool durable=true){
   if(BD2.LocalIpc.RuntimeFiles.Write(file,bytes))return;
   var tmp=file+"."+Guid.NewGuid().ToString("N")+".tmp";
   try{using(var f=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){f.Write(bytes,0,bytes.Length);f.Flush(durable);}
    if(File.Exists(file))File.Replace(tmp,file,null);else File.Move(tmp,file);
   }finally{if(File.Exists(tmp))File.Delete(tmp);}
  }
  private static void Write(string file,object data,bool durable=true){WriteBytes(file,Serialize(data),durable);}
  private static IEnumerable<FieldInfo> Fields(Type t){return metadata.Fields(t);}
  internal static string PathOf(Transform t){var p=new List<string>();for(;t!=null;t=t.parent)p.Add(t.name);p.Reverse();return string.Join("/",p.ToArray());}
  internal static string PathOf(Transform t,Dictionary<int,string> paths){if(t==null)return "";int id=t.GetInstanceID();string path;if(paths.TryGetValue(id,out path))return path;var parent=t.parent;path=parent==null?t.name:PathOf(parent,paths)+"/"+t.name;paths[id]=path;return path;}
  private static GameObject Go(object value){var g=value as GameObject;if(g!=null)return g;var c=value as Component;return c==null?null:c.gameObject;}
  private static readonly Assembly uiAssembly=typeof(UIBase).Assembly;
  private static IEnumerable<KeyValuePair<string,GameObject>> Links(UIBase u){
   foreach(var field in metadata.LinkFields(u.GetType(),uiAssembly,typeof(GameObject),typeof(Component),typeof(UnityEngine.Object))){
    object value;try{value=field.GetValue(u);}catch{continue;}
    var g=Go(value);if(g!=null){yield return new KeyValuePair<string,GameObject>(field.Name,g);if(value.GetType().Name!="SliderSelectCount"&&value.GetType().Name!="HuntDifficultyUI")continue;}
    if(value==null)continue;
    var valueType=value.GetType();
    if(valueType.Assembly!=uiAssembly||!(valueType.IsNested||valueType.Name=="HuntDispatchUIButton"||valueType.Name=="TabButton"||valueType.Name=="SliderSelectCount"||valueType.Name=="HuntDifficultyUI"))continue;
    foreach(var sub in metadata.GoFields(valueType,typeof(GameObject),typeof(Component),typeof(UnityEngine.Object))){
     object subVal;try{subVal=sub.GetValue(value);}catch{continue;}
     var nested=Go(subVal);if(nested!=null)yield return new KeyValuePair<string,GameObject>(field.Name+"."+sub.Name,nested);
     if(subVal!=null&&subVal.GetType().Assembly==uiAssembly&&subVal.GetType().Name=="HuntDispatchUIButton"){
      foreach(var leaf in metadata.GoFields(subVal.GetType(),typeof(GameObject),typeof(Component),typeof(UnityEngine.Object))){
       object leafVal;try{leafVal=leaf.GetValue(subVal);}catch{continue;}
       var leafGo=Go(leafVal);if(leafGo!=null)yield return new KeyValuePair<string,GameObject>(field.Name+"."+sub.Name+"."+leaf.Name,leafGo);
      }
     }
    }
   }
  }
  internal static bool InputReady(UIBase u){
   string quickState,tacticsStatus;
   return InputReady(u,out quickState,out tacticsStatus);
  }
  private static bool InputReady(UIBase u,out string quickState,out string tacticsStatus){
   quickState=null;tacticsStatus=null;
   // Event and field results use their own click gate; EXP presentation
   // deliberately clears UIBase's general flag and does not restore it.
   // Match the native handler.
   if(u is BattleResultUI && BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ!=null){
    var mode=BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.GetBattleMode();
    if(mode==Proto.Net.Define_BattleModeType.PackEventBattle||mode==Proto.Net.Define_BattleModeType.TacticsBingo||mode==Proto.Net.Define_BattleModeType.NormalHunt||mode==Proto.Net.Define_BattleModeType.HuntingGround||mode==Proto.Net.Define_BattleModeType.Quest||mode==Proto.Net.Define_BattleModeType.TodayQuest){
     return u.ὪὯὣὥὬὫὬὩὠὮὠ && !(bool)battleResultFlagField.GetValue(u);
    }
   }

   if(!u.ὣὤὥὦὯὦὩὤὨὠὪ||!u.ὪὯὣὥὬὫὬὩὠὮὠ||(u.ὫὥὧὬὭὫὡὠὠὪὠ&&u.ὦὡὮὫὧὠὮὡὭὭὬ))return false;
   if(!CollectionProgressNative.StealTalkInputReady(u))return false;
   if(!UiInteractionReadiness.MissionReady(u))return false;
   var tactics=u as TarosTacticsBingoUI;
   if(tactics!=null){tacticsStatus=TacticsLobbyReadiness.Status(tactics);if(tacticsStatus!="tactics_lobby_ready")return false;}
   if(u is EventMainUI && !(bool)eventMainReadyField.GetValue(u))return false;
   if(u is HuntDispatchPopupUI && (bool)huntDispatchBusyField.GetValue(u))return false;
   if(!DailySettlementNative.InputReady(u))return false;
   if(!UiInteractionReadiness.CloseReady(u))return false;
   if(u is QuickMenuUI){if(!CollectionProgressNative.QuickMenuInputReady(u,out quickState))return false;}
   return true;
  }
  private static Frame Observe(bool paused){
   var f=new Frame{ProcessId=pid,ProcessStartTicks=start,Instance=instance,AtUtcTicks=DateTime.UtcNow.Ticks,Sequence=++sequence,PluginAvailable=PluginHost.Available,PluginFingerprint=BD2.LocalIpc.Build.PluginFingerprint,Scene=SceneManager.GetActiveScene().name??""};
   var identity=Read<Identity>(identityPath);
   commonIdentity=identity!=null&&identity.ProcessId==pid&&identity.ProcessStartTicks==start?identity:null;
   if(identity!=null&&identity.ProcessId==pid&&identity.ProcessStartTicks==start&&identity.State=="identified"&&identity.Scene==f.Scene&&identity.FrameUtcTicks>DateTime.UtcNow.AddSeconds(-3).Ticks){f.AccountKey=identity.AccountKey;f.PlayerKey=identity.PlayerKey;}
   else f.Error="Waiting for fresh account identity";
   foundByType.Clear();uis.Clear();targets.Clear();observeSurfaces.Clear();
   // Paths are shared only within this synchronous observation. A subsequent
   // frame must see objects moved/reparented by the game or a dispatched action.
   observePaths.Clear();
   foreach(var u in UnityEngine.Object.FindObjectsOfType<UIBase>()){
    if(u==null||!u.gameObject.activeInHierarchy)continue;
    var uType=u.GetType();
    string typeName=uType.Name;
    uis[u.GetInstanceID()]=u;
    var canvas=u.GetComponent<Canvas>();var popup=metadata.PopupField(uType);
    string quickState,tacticsStatus;
    bool inputReady=InputReady(u,out quickState,out tacticsStatus);
    var sf=new Surface{Id=u.GetInstanceID(),Type=typeName,Path=PathOf(u.transform,observePaths),Popup=popup!=null&&(bool)popup.GetValue(u),Order=canvas==null?0:canvas.sortingOrder,InputReady=inputReady};
    if(u is WayPointUI)sf.InputState=UiInteractionReadiness.InputState(u.ὣὤὥὦὯὦὩὤὨὠὪ,u.ὪὯὣὥὬὫὬὩὠὮὠ,u.ὫὥὧὬὭὫὡὠὠὪὠ,u.ὫὥὧὬὭὫὡὠὠὪὠ&&u.ὦὡὮὫὧὠὮὡὭὭὬ,Time.timeScale,Time.fixedDeltaTime);
    else if(u is QuickMenuUI){if(quickState==null)CollectionProgressNative.QuickMenuInputReady(u,out quickState);sf.InputState=quickState;}
    observeChoices.Clear();
    foreach(var link in Links(u)){
     var go=link.Value;if(!go.activeInHierarchy)continue;var button=go.GetComponent<Selectable>();
     // Only click-like serialized references become targets; never arbitrary child objects.
     if(button==null&&link.Key.IndexOf("button",StringComparison.OrdinalIgnoreCase)<0&&!(u is BattlePauseUI&&link.Key=="_objectRun"))continue;
     bool enabled=(button==null||(button.isActiveAndEnabled&&button.IsInteractable()))&&UiInteractionReadiness.TargetReady(u,go);
     targets[go.GetInstanceID()]=go;observeChoices.Add(new Target{Id=go.GetInstanceID(),Field=Evidence.Aliases.Original(link.Key),Path=PathOf(go.transform,observePaths),Enabled=enabled});
    }
    observePointerIds.Clear();
    uiComponents.Clear();tmpTexts.Clear();uiTexts.Clear();
    // InventoryManageUI exposes thousands of pooled LoopScrollItem click targets
    // on the equipment tab; strictly passive HUD types never expose $pointer
    // targets or required Text. OverheadManageUI is deliberately walked.
    if(!(u is InventoryManageUI)&&!skipPointerWalkTypes.Contains(typeName)){
     u.GetComponentsInChildren<MonoBehaviour>(false,uiComponents);
     for(int i=0;i<uiComponents.Count;i++){
      var component=uiComponents[i];
      if(component==null||!component.isActiveAndEnabled)continue;
      if(component is IPointerClickHandler){
       var go=component.gameObject;
       if(observePointerIds.Add(go.GetInstanceID())){
        var button=go.GetComponent<Selectable>();
        targets[go.GetInstanceID()]=go;
        var path=PathOf(go.transform,observePaths);
        observeChoices.Add(new Target{Id=go.GetInstanceID(),Route="pointer",Field="$pointer/"+(go==u.gameObject?"$self":path.Substring(sf.Path.Length+1)),Path=path,Enabled=(button==null||button.IsInteractable())&&UiInteractionReadiness.TargetReady(u,go)});
       }
      }
      var tmp=component as TMPro.TMP_Text;
      if(tmp!=null){
       if(tmpTexts.Count<80){var txt=tmp.text;if(!string.IsNullOrWhiteSpace(txt))tmpTexts.Add(txt.Length>400?txt.Substring(0,400):txt);}
      }else{
       var legacyText=component as Text;
       if(legacyText!=null&&uiTexts.Count<80){var txt=legacyText.text;if(!string.IsNullOrWhiteSpace(txt))uiTexts.Add(txt.Length>400?txt.Substring(0,400):txt);}
      }
     }
     uiComponents.Clear();
    }
    sf.Targets=observeChoices.ToArray();
    int totalText=Math.Min(80,tmpTexts.Count+uiTexts.Count);
    if(totalText==0)sf.Text=emptyStrings;
    else{
     var merged=new string[totalText];
     int copied=Math.Min(totalText,tmpTexts.Count);
     for(int i=0;i<copied;i++)merged[i]=tmpTexts[i];
     for(int i=0;copied+i<totalText;i++)merged[copied+i]=uiTexts[i];
     sf.Text=merged;
    }
    tmpTexts.Clear();uiTexts.Clear();
    sf.NoticeSuppression=NoticeNative.Observe(u);sf.NativeContext=StoryNative.PopupContext(u);if(u is MessagePopupUI){sf.NativeContext=TalentSafetyNative.PopupContext(u);if(sf.NativeContext.Length==0)sf.NativeContext=BackgroundErrorNative.Context(u);if(sf.NativeContext.Length==0)sf.NativeContext=NoticeNative.PackageCloseContext(u);if(sf.NativeContext.Length==0)sf.NativeContext=NativeDailyBattles.CancelPopupContext(u);}if(u is QuestBoardUI||u is QuestPopupUI)sf.NativeContext=WeeklyNpcNative.BoardContext(u);
    if(u is MenuUI)sf.NativeContext=NativeDailyBattles.MenuContext();
    if(u is PVPAutoHistoryPopupUI)sf.NativeContext=NativeDailyBattles.AutoHistoryContext(u);
    if(u is TarosTacticsBingoUI)sf.NativeContext=tacticsStatus??TacticsLobbyReadiness.Status((TarosTacticsBingoUI)u);
    observeSurfaces.Add(sf);
   }
   var storySkip=StoryNative.Observe(observePaths);if(storySkip.Length>0)observeSurfaces.AddRange(storySkip);
   var storyScripts=StoryNative.ObserveScripts(observePaths);if(storyScripts.Length>0)observeSurfaces.AddRange(storyScripts);
   observeSurfaces.Sort((a,b)=>a.Id.CompareTo(b.Id));
   f.Surfaces=observeSurfaces.ToArray();f.SquareNavigation=SquareRoutePilot.Observe(!paused);
   f.UiToken=LivePolicy.BuildUiToken(f);
   observePaths.Clear();observeSurfaces.Clear();observeChoices.Clear();observePointerIds.Clear();
   return f;
  }
  private static void Save(Receipt r){r.AtUtcTicks=DateTime.UtcNow.Ticks;Write(Path.Combine(receiptsDir,r.Command.Id+".json"),r);}
  private static bool OtherOwner(){
   var lease=Read<Lease>(leasePath);if(lease!=null&&!string.IsNullOrEmpty(lease.Owner)&&lease.ExpiresUtcTicks>DateTime.UtcNow.Ticks)return true;
   var permit=Read<Lease>(startupPermitPath);if(permit!=null&&!string.IsNullOrEmpty(permit.Owner)&&permit.ExpiresUtcTicks>DateTime.UtcNow.Ticks)return true;
   return (BD2.LocalIpc.PipeBroker.ReadCurrent(root,"guild-command.json")!=null);
  }
  private static void Tick(){
   if(BD2.LocalIpc.LoadingTrace.Paused)return;
   if(!BD2.LocalIpc.LoadingTrace.Enabled){TickCore();return;}
   long trace=BD2.LocalIpc.LoadingTrace.Begin("daily.frame");
   try{TickCore();}finally{BD2.LocalIpc.LoadingTrace.End("daily.frame",trace);}
  }
  private static void TickCore(){
   if(!installed)return;
   if(dormant){
    long seq=BD2.LocalIpc.RuntimeFiles.WriteSequence;
    long remote=BD2.LocalIpc.RuntimeFiles.LastRemoteAccessTicks;
    if(seq==lastSeenWriteSeq&&remote==lastSeenRemoteAccess&&!retiring&&pending==null&&approachTarget==null&&SquareRoutePilot.Current==null&&!FieldRoutePilot.IsActive&&!FieldPotNative.IsActive&&!Evidence.HasPendingQueue&&!PluginHost.HasActive)return;
    dormant=false;
    long wakeNow=DateTime.UtcNow.Ticks;
    awakeUntilTicks=wakeNow+TimeSpan.TicksPerSecond*4;
    lastSeenRemoteAccess=remote;
    next=0;workCheckAt=0;
    lastFrame=UnityEngine.Time.frameCount;renderFrames=slowFrames=0;maxFrameMs=0;
   }
   if(UnityEngine.Time.frameCount!=lastFrame){lastFrame=UnityEngine.Time.frameCount;renderFrames++;var ms=UnityEngine.Time.unscaledDeltaTime*1000;maxFrameMs=Math.Max(maxFrameMs,ms);if(ms>50)slowFrames++;}
   TickApproach();if(SquareRoutePilot.Current!=null)SquareRoutePilot.Tick(frame,CollectionReadAllowed);FieldRoutePilot.Tick();FieldPotNative.Tick();
   if(busy)return;
   long now=DateTime.UtcNow.Ticks;
   // Keep idle observation at its existing cadence. A newly queued command,
   // receipt, remote read or changed read demand wakes it immediately, without
   // polling the full scene every frame or changing any dispatch/identity gates.
   if(now<next){
    if(now<workCheckAt)return;workCheckAt=now+TimeSpan.TicksPerMillisecond*100;
    SyncMailboxFlags();
    bool command=!cachedPaused&&BD2.LocalIpc.RuntimeFiles.Exists(commandPath);
    if(pending==null&&!command&&!Evidence.NewDemand(now)&&!PluginHost.HasWork(live))return;
   }
   SyncMailboxFlags();
   bool paused=cachedPaused;
   busy=true;cachingFinds=true;workCheckAt=now+TimeSpan.TicksPerMillisecond*100;next=now+TimeSpan.TicksPerMillisecond*(paused&&!LegacyObservation?1000:500);
   try{
    long t0=Stopwatch.GetTimestamp();frame=Observe(paused);
    if(BD2.LocalIpc.LoadingTrace.Enabled)BD2.LocalIpc.LoadingTrace.Note("daily-surfaces",frame.Scene+":"+string.Join(",",frame.Surfaces.Select(s=>s.Type).ToArray()));
    MiniGamesNative.GuardDice(frame,live);WeeklyNpcNative.Tick();CollectionProgressNative.CheckHazardTraceExpiry(now);
    if(paused)FieldQuickbarNative.RestoreIfPending(frame);
    if(squareNavUntil>0&&(paused||DateTime.UtcNow.Ticks>squareNavUntil||frame.Scene!=squareNavScene||(mainlineStealthNav&&!TalentSkillManager.ὪὫὢὨὯὭὦὪὦὨὣ.IsTalentSkillDurationing(ὪὯὯὢὨὮὨὠὥὤὬ.Stealth)))){
     Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);squareNavUntil=0;mainlineStealthNav=false;approachTarget=null;
    }
    long t1=Stopwatch.GetTimestamp();double observed=(t1-t0)*MsPerTick;
    byte[] snapshotBytes=Serialize(frame);
    Evidence.Tick(frame,snapshotBytes);if(PluginHost.HasTools)PluginHost.Tick(frame,live,OtherOwner());
    long t2=Stopwatch.GetTimestamp();double evidenced=(t2-t0)*MsPerTick;
    WriteBytes(snapshotPath,snapshotBytes,false);
    long t3=Stopwatch.GetTimestamp();double total=(t3-t0)*MsPerTick;
    observeMs+=observed;evidenceMs+=evidenced-observed;writeMs+=total-evidenced;maxMs=Math.Max(maxMs,total);profileCount++;
    if(DateTime.UtcNow.Ticks>=profileAt){
     var common=commonIdentity??new Identity();
     Write(performancePath,new Performance{AtUtcTicks=DateTime.UtcNow.Ticks,Count=profileCount,ObserveMs=observeMs/profileCount,EvidenceMs=evidenceMs/profileCount,WriteMs=writeMs/profileCount,MaxMs=maxMs,Legacy=LegacyObservation,FrameDeltaMs=UnityEngine.Time.unscaledDeltaTime*1000,TimeScale=UnityEngine.Time.timeScale,Focused=Application.isFocused,TargetFps=Application.targetFrameRate,Reads=Evidence.Costs,RenderFrames=renderFrames,SlowFrames=slowFrames,MaxFrameMs=maxFrameMs,
      CommonMaxMs=common.ObserverMaxMs,CommonIdentityMs=common.ObserverIdentityMs,CommonControlMs=common.ObserverControlMs,CommonStartupMs=common.ObserverStartupMs,CommonGuildMs=common.ObserverGuildMs,CommonWriteMs=common.ObserverWriteMs});
     profileAt=DateTime.UtcNow.AddSeconds(10).Ticks;profileCount=0;renderFrames=slowFrames=0;maxFrameMs=0;observeMs=evidenceMs=writeMs=maxMs=0;
    }
    if(pending!=null){pending.After=frame;pending.State="observed_after_dispatch";Save(pending);pending=null;}
    if(retiring)return;
    var bytes=BD2.LocalIpc.RuntimeFiles.Take(commandPath);if(bytes==null)return;
    Command c;using(var memory=new MemoryStream(bytes))c=(Command)Serializer(typeof(Command)).ReadObject(memory);if(c==null)return;
    Guid id;if(c.Id==null||c.Id.Length!=32||!Guid.TryParseExact(c.Id,"N",out id))throw new InvalidDataException("Invalid command ID");
    if(!BD2.LocalIpc.RuntimeFiles.TryClaim(c.Id,c.ExpiresUtcTicks))return;
    var r=new Receipt{Command=c,Before=frame};Save(r);
    SyncMailboxFlags();
    var reason=cachedPaused?"paused":LivePolicy.Gate(c,frame,DateTime.UtcNow.Ticks,OtherOwner());
    if(reason.Length>0){r.State="rejected";r.Error=reason;Save(r);return;}
    if(c.GuardTalentPotions){
     UIBase potionUi;uis.TryGetValue(c.SurfaceId,out potionUi);
     reason=TalentPotionNative.Gate(c,frame,potionUi);
     if(reason.Length>0){r.State="rejected";r.Error=reason;r.MayHaveDispatched=false;Save(r);return;}
    }
    if(c.Kind=="mainline_talent"||c.Kind=="weekly_steal_talent"){
     try{var row=Find(typeof(QuickMenuTalentSkillLoopScrollItem)).Cast<QuickMenuTalentSkillLoopScrollItem>().SingleOrDefault(x=>x.GetInstanceID()==c.Value);
      reason=CollectionProgressNative.TalentGate(row,uis[c.SurfaceId] as QuickMenuUI);
      if(reason.Length==0&&c.Kind=="mainline_talent"){
       var table=(Proto.Design.common.TalentSkillTable)Fields(row.GetType()).Single(x=>x.Name=="ὣὡὪὭὤὨὭὣὪὧὩ").GetValue(row);
       if(!LiveProtocol.FieldTalentClass(table.ClassType))reason="talent_reject:unsupported_field_skill";
      }
     }catch(Exception ex){reason="talent_reject:unreadable_gate:"+ex.GetType().Name;}
     // This is before the dispatch marker and before OnClick's quest/latch side effects.
     if(reason.Length>0){r.State="rejected";r.Error=reason;r.MayHaveDispatched=false;Save(r);return;}
    }
    if(c.Kind=="mainline_quickbar_talent"){
     reason=FieldQuickbarNative.TalentGate(c,uis[c.SurfaceId] as GameFieldDefaultUI);
     if(reason.Length>0){r.State="rejected";r.Error=reason;r.MayHaveDispatched=false;Save(r);return;}
    }
    if(c.Kind=="field_quick_travel"){
     try{reason=QuickTravelNative.Preflight(c);}catch(Exception){reason="quick_travel_unavailable";}
     if(reason.Length>0){r.State="rejected";r.Error=reason;r.MayHaveDispatched=false;Save(r);return;}
    }
    if(c.Kind=="mainline_pack"){
     try{reason=CollectionProgressNative.PackAvailable(ὤὫὬὭὯὪὢὬὬὩὣ.ὬὣὢὥὫὪὬὮὣὠὦ(c.Value))?"":"pack_entry_unavailable:event_closed";}
     catch(Exception){reason="pack_entry_unavailable:unreadable";}
     if(reason.Length>0){r.State="rejected";r.Error=reason;r.MayHaveDispatched=false;Save(r);return;}
    }
    if(LivePolicy.WeeklyNpcKind(c.Kind)){
     try{reason=WeeklyNpcNative.Preflight(c,uis[c.SurfaceId]);}catch(Exception ex){reason="npc_preflight_unavailable:"+ex.GetType().Name;}
     if(reason.Length>0){r.State="rejected";r.Error=reason;r.MayHaveDispatched=false;Save(r);return;}
    }
    if(c.Kind=="click"||c.Kind=="pointer"||c.Kind=="back"){
     UIBase inputUi;GameObject inputTarget;
     if(!uis.TryGetValue(c.SurfaceId,out inputUi)||!UiInteractionReadiness.MissionReady(inputUi)||
      (c.TargetId!=0&&(!targets.TryGetValue(c.TargetId,out inputTarget)||!UiInteractionReadiness.TargetReady(inputUi,inputTarget)))){
      r.State="rejected";r.Error="任务列表仍在加载或刷新，本次未操作；请稍后接续。";r.MayHaveDispatched=false;Save(r);return;
     }
     string quickState;
     if(!UiInteractionReadiness.CloseReady(inputUi)||!CollectionProgressNative.QuickMenuInputReady(inputUi,out quickState)){
      r.State="rejected";r.Error="ui_not_ready";r.MayHaveDispatched=false;Save(r);return;
     }
    }
    if(LiveProtocol.RequiresMirrorPeriod(c,frame)){
     try{var period=RewardNative.MirrorPeriod();reason=period.Ready&&period.State=="ScheduleSeason"?"":period.Ready&&new[]{"ScheduleOffSeason","ScheduleCalculate","ScheduleComingSoon","ScheduleTraining"}.Contains(period.State)?"mirror_period_closed":"mirror_period_unavailable";}
     catch(Exception){reason="mirror_period_unavailable";}
     if(reason.Length>0){r.State="rejected";r.Error=reason;r.MayHaveDispatched=false;Save(r);return;}
    }
    // A path rejection is a completed preflight, not an uncertain pickup. No
    // movement or reward API has run yet; keep the receipt explicitly unsent.
    // This guard precedes every movement side effect. Expiry is a known rejected
    // navigation request, not an unknown consuming operation.
    if((c.Kind=="mainline_walk"||c.Kind=="mainline_approach"||c.Kind=="mainline_reposition")&&c.RequireStealth&&!TalentSkillManager.ὪὫὢὨὯὭὦὪὦὨὣ.IsTalentSkillDurationing(ὪὯὯὢὨὮὨὠὥὤὬ.Stealth)){
     r.State="rejected";r.Error="travel_unreachable:stealth_expired";r.MayHaveDispatched=false;Save(r);return;
    }
    UnityEngine.Vector3 walkDestination=UnityEngine.Vector3.zero;float walkLength=0;
    if(c.Kind=="mainline_walk"){
     try{
      var walkTarget=Find(typeof(FieldObjectBase)).Cast<FieldObjectBase>().SingleOrDefault(x=>x.GetInstanceID()==c.Value);
      string pathReason="target_missing";
      float[][] gateGeometry;var gateZones=FieldRoutePilot.GateExclusions(out gateGeometry,walkTarget is GateSpotData?walkTarget.GetInstanceID():0);
      Func<UnityEngine.Vector3,bool> allowed=p=>gateZones.All(g=>!FieldAvoidancePlanner.Contains(g,new FieldPoint(p.x,p.y,p.z)));
      bool reachable=walkTarget!=null&&(c.Items!=null&&c.Items.Length>0
       ?FieldPotNative.TryContactApproach(walkTarget,c,allowed,out walkDestination,out walkLength,out pathReason)
       :CollectionProgressNative.TryApproach(walkTarget,out walkDestination,out walkLength,out pathReason,accept:allowed));
      if(!reachable){
       r.State="rejected";r.Error="travel_unreachable:"+pathReason;r.MayHaveDispatched=false;Save(r);return;
      }
     }catch(Exception ex){r.State="rejected";r.Error="travel_preflight_unavailable:"+ex.GetType().Name;r.MayHaveDispatched=false;Save(r);return;}
    }
    // Result animation can replace the return control after the observed frame.
    // This read-only check and the click run on the same Unity tick. Reject before
    // the dispatch marker so the host can reobserve instead of pausing as unknown.
    if(c.Kind=="event_native_exit"&&!NativeDailyBattles.EventExitReady(uis[c.SurfaceId])){
     r.State="rejected";r.Error="ui_not_ready";r.MayHaveDispatched=false;Save(r);return;
    }
    if(c.Kind=="lastnight_read"||c.Kind=="lastnight_save"){
     string lnReason=LastNightNative.Preflight(c);
     if(lnReason.Length>0){r.State="rejected";r.Error=lnReason;r.MayHaveDispatched=false;Save(r);return;}
    }
    r.MayHaveDispatched=true;r.State="dispatching";Save(r);
    if(new[]{"mainline_cancel_nav","mainline_approach","mainline_reposition","mainline_menu","mainline_quickbar_talent","mainline_pack","mainline_interact","mainline_waypoint","field_quick_travel"}.Contains(c.Kind))FieldRoutePilot.Cancel("controller_action");
    try{
     if(c.Kind=="detach"){Unload();r.State="detached";Save(r);return;}
     var u=(c.Kind=="story_skip"||c.Kind=="story_advance")?null:uis[c.SurfaceId];
     if(c.Kind=="story_advance")StoryNative.Advance(c);
     else if(c.Kind=="story_skip")StoryNative.Skip(c);
     else if(c.Kind=="network_timeout_ack")BackgroundErrorNative.Restart(u);
     else if(c.Kind=="talent_error_ack")TalentSafetyNative.Acknowledge(u);else if(c.Kind=="background_error_ack")BackgroundErrorNative.Acknowledge(u);
     else if(c.Kind=="notice_suppress")NoticeNative.Select(u);
     else if(c.Kind=="notice_close_confirm")NoticeNative.ConfirmPackageClose(u);
     else if(c.Kind=="background_battle_cancel_dismiss")NativeDailyBattles.DismissBackgroundCancel(u);
     else if(LivePolicy.PowderKind(c.Kind)||c.Kind=="equipment_refine_batch")EquipmentToolsNative.Execute(c,u);
     else if(LivePolicy.ExtensionKind(c.Kind))PluginHost.Execute(c,u);
     else if(c.Kind=="golden_preset_read"||c.Kind=="golden_preset_save")GoldenPresetNative.Execute(c);
     else if(c.Kind=="lastnight_read"||c.Kind=="lastnight_save")LastNightNative.Execute(c);
     else if(c.Kind=="event_preset_read"||c.Kind=="event_preset_apply")EventPresetNative.Execute(c);
     else if(c.Kind=="settlement_execute")DailySettlementNative.Execute(c,u);
     else if(LivePolicy.NativeBattleKind(c.Kind))NativeDailyBattles.Execute(c,u);
     else if(LivePolicy.EventKind(c.Kind))EventSweepActions.Execute(c,u);
     else if(LivePolicy.TradeKind(c.Kind))TradeActions.Execute(c,u);
     else if(LivePolicy.WeeklyNpcKind(c.Kind))WeeklyNpcNative.Dispatch(c,u);
     else if(c.Kind=="field_pot_start")FieldPotNative.Start(c);
     else if(c.Kind=="field_pot_stop")FieldPotNative.Stop();
     else if(c.Kind=="field_pot_pause")FieldPotNative.Pause(c);
     else if(c.Kind=="field_pot_resume")FieldPotNative.Resume(c);
     else if(c.Kind=="collection_query"||c.Kind=="collection_query_steal")CollectionProgressNative.Query(c);
     else if(c.Kind=="friendship_complete")FriendshipNative.Complete(c,u);
     else if(c.Kind=="friendship_select")FriendshipNative.Select(c);
     else if(c.Kind=="weekly_book_lobby"){
      var gate=Find(typeof(TotalWarLobbyGateController)).Cast<TotalWarLobbyGateController>().Single();
      int quest=(int)typeof(TotalWarLobbyGateController).GetField("_reqQuestId",BindingFlags.Instance|BindingFlags.NonPublic).GetValue(gate);
      if(quest!=0&&!ὮὢὦὯὧὣὦὡὧὯὢ.ὥὫὣὧὩὧὦὮὤὧὠ(quest))throw new InvalidOperationException("Total War is not unlocked");
      ὩὭὨὪὨὨὮὣὪὣὥ.ὢὣὠὮὩὭὧὭὦὪὨ<TotalWarUI>(delegate { GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.DontMove); });
     }
     else if(c.Kind=="weekly_book_open"){
      var mission=ὮὦὮὣὥὢὠὫὭὫὭ.ὢὦὩὩὢὪὫὯὫὯὩ(218);
      if(mission.ConditionType!=280||mission.ShortCutId<=0)throw new InvalidOperationException("Weekly Total War mission changed");
      var shortcut=ὮὣὨὦὥὫὮὮὣὧὩ.ὤὭὦὬὭὫὫὤὡὬὪ(mission.ShortCutId);
      ὩὭὨὪὨὨὮὣὪὣὥ.ὧὠὡὮὯὦὭὧὬὭὬ(shortcut.UiName,u,true,ὮὣὨὦὥὫὮὮὣὧὩ.ὭὩὩὩὬὣὮὬὫὣὧ(shortcut));
     }
     else if(c.Kind=="monster_open"){
      // Same native lobby as the current season event entry. No battle here.
      ὩὭὨὪὨὨὮὣὪὣὥ.ὢὣὠὮὩὭὧὭὦὪὨ(delegate(MonsterHuntUI ui){ui.RefreshUI(c.Value==1);});
     }
     else if(c.Kind=="mirror_ready"){
      // Same navigation as PVPGateController, no battle request or currency mutation.
      var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;
      var points=field.ὩὣὦὡὡὯὠὮὦὭὯ;
      if(points==null||points.Count!=1)throw new InvalidOperationException("Mirror gate encounter is ambiguous");
      var point=points[0];
      Singleton<FieldEncountManager>.ὪὫὢὨὯὭὦὪὦὨὣ.SetPVPEncountData(point);
      field.EnterPVPMap(ὮὧὥὮὣὭὧὬὦὢὪ.BMT_PVP_READY,point);
     }
     else if(c.Kind=="field_quick_travel")QuickTravelNative.Execute(c);
     else if(c.Kind=="dispatch_recover")DispatchRecoveryNative.Execute(c);
     else if(c.Kind=="dispatch_collect_all"){
      if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE")throw new InvalidOperationException("Dispatch collection requires field idle");
      if(Singleton<PackManager>.ὪὫὢὨὯὭὦὪὦὨὣ.waitResetPackKeyWordSet.Contains("DispatchAutoSupport")||ὣὡὧὡὦὣὣὬὨὪὫ.ὡὩὧὩὡὤὤὭὠὫὣ)throw new InvalidOperationException("Native dispatch chain is active");
      var target=Find(typeof(FieldDispatchObjectController)).Concat(Find(typeof(FieldTotalWarRewardObjectController))).Cast<FieldObjectBase>().Single(x=>x.GetInstanceID()==c.Value);
      if(!target.gameObject.activeInHierarchy||!target.ὩὤὨὮὥὦὫὭὫὭὨ||(bool)Fields(target.GetType()).First(x=>x.Name=="ὦὮὠὩὣὣὮὤὩὥὫ").GetValue(target))throw new InvalidOperationException("Reward messenger is no longer interactable");
      // This is the actual field click. It collects all dispatch, Total War and
      // Evil Castle rewards and lets the native callback perform redispatch.
      target.InteractionFieldObject();
     }
     else if(c.Kind=="mainline_pack"){
      var pack=ὤὫὬὭὯὪὢὬὬὩὣ.ὬὣὢὥὫὪὬὮὣὠὦ(c.Value);
      if(pack==null||!(CollectionProgressNative.IsStoryField(c.Value)||(pack.PackType==6&&LiveProtocol.CollectionEventPack(c.Value)))||ὣὡὧὡὦὣὣὬὨὪὫ.ὬὣὢὥὫὪὬὮὣὠὦ(c.Value)==null)throw new InvalidOperationException("Owned story cartridge required");
      PackListLoopScrollItem.StartPackSelection(pack);
     }
     else if(c.Kind=="weekly_steal_talk")CollectionProgressNative.StealTalk((BalloonScriptUI)u,c);
     else if(c.Kind=="weekly_steal_confirm")CollectionProgressNative.StealConfirm((StealInfoPopupUI)u,c);
     else if(c.Kind=="weekly_steal_menu"){
      var npc=Find(typeof(NPCController)).Cast<NPCController>().Single(x=>x.GetInstanceID()==c.Value);
      if(!CollectionProgressNative.IsStealNpc(npc)||!npc.ὩὤὨὮὥὦὫὭὫὭὨ)throw new InvalidOperationException("Weekly NPC is not in interaction range");
      Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);squareNavUntil=0;
      npc.InteractionFieldObject();
     }
     else if(c.Kind=="mainline_talent"||c.Kind=="weekly_steal_talent"){
      var target=Find(typeof(QuickMenuTalentSkillLoopScrollItem)).Cast<QuickMenuTalentSkillLoopScrollItem>().Single(x=>x.GetInstanceID()==c.Value);
      if(target.GetComponentInParent<QuickMenuUI>()!=(QuickMenuUI)u)throw new InvalidOperationException("Talent row belongs to another menu");
      var fs=Fields(target.GetType()).ToArray();
      var table=(Proto.Design.common.TalentSkillTable)fs.Single(x=>x.Name=="ὣὡὪὭὤὨὭὣὪὧὩ").GetValue(target);
      if(c.Kind=="weekly_steal_talent"){
       int npc=(int)fs.Single(x=>x.Name=="ὣὧὢὨὭὦὠὬὪὢὭ").GetValue(target);
       if(table.ClassType!=1||table.ResetType!=2||npc!=c.Items[0]||table.GroupId!=c.Items[1])throw new InvalidOperationException("Weekly steal talent does not match NPC");
      }
      else if(!LiveProtocol.FieldTalentClass(table.ClassType))throw new InvalidOperationException("Only mainline gathering talents allowed");
      foreach(var name in new[]{"_objDisableImage","_goBlock"})if(((GameObject)fs.Single(x=>x.Name==name).GetValue(target)).activeSelf)throw new InvalidOperationException("Native talent row disabled");
      target.OnClick();
     }
     else if(c.Kind=="mainline_interact"){
      var target=Find(typeof(WayPointController)).Cast<WayPointController>().Single(x=>x.GetInstanceID()==c.Value);
      if(!target.ὩὤὨὮὥὦὫὭὫὭὨ)throw new InvalidOperationException("Waypoint not in interaction range");
      target.InteractionFieldObject();
     }
     else if(c.Kind=="mainline_cancel_nav"){
      WeeklyNpcNative.Stop(false);
      Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);squareNavUntil=0;mainlineStealthNav=false;approachTarget=null;
     }
     else if(c.Kind=="mainline_approach"){
      var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var target=Find(typeof(FieldObjectBase)).Cast<FieldObjectBase>().Single(x=>x.GetInstanceID()==c.Value);
      if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE"||!(target is GateSpotData||target is WayPointController))throw new InvalidOperationException("Field entrance approach requires idle field");
      var player=field.ὪὨὯὢὫὮὨὩὮὡὬ;var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;var agent=move.ὢὮὡὭὢὥὠὧὧὯὬ;
      var gate=target as GateSpotData;var point=gate!=null&&gate.ὣὥὥὮὣὧὢὠὡὨὬ!=null?gate.ὣὥὥὮὣὧὢὠὡὨὬ.bounds.center:target.transform.position;
      if(agent==null||UnityEngine.Vector3.Distance(point,player.transform.position)>agent.height*2)throw new InvalidOperationException("travel_unreachable:not_near_entrance");
      if(gate!=null){var map=ὩὥὫὮὯὥὮὪὨὡὩ.ὧὥὮὪὣὬὦὡὫὧὢ(gate.ὤὦὨὨὭὮὯὡὧὤὯ);string error="";if(map==null||map.PackId!=field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId||!gate.IsPossibleJoinGate(ref error))throw new InvalidOperationException("travel_unreachable:gate_not_available");}
      mainlineStealthNav=LiveProtocol.TransitRequiresStealth(field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId,c.RequireStealth);
      if(mainlineStealthNav&&!TalentSkillManager.ὪὫὢὨὯὭὦὪὦὨὣ.IsTalentSkillDurationing(ὪὯὯὢὨὮὨὠὥὤὬ.Stealth))throw new InvalidOperationException("Protected transit requires active stealth");
      var direction=point-player.transform.position;direction.y=0;
      if(direction.sqrMagnitude<.0001f)throw new InvalidOperationException("travel_unreachable:entrance_contact_not_triggered");
      float[][] gateGeometry;var otherGates=FieldRoutePilot.GateExclusions(out gateGeometry,gate==null?0:gate.GetInstanceID());
      var from=player.transform.position;
      if(!FieldAvoidancePlanner.Clear(new[]{new FieldPoint(from.x,from.y,from.z),new FieldPoint(point.x,from.y,point.z)},otherGates))throw new InvalidOperationException("travel_unreachable:other_gate_contact");
      Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);move.ChangeMoveType(MoveController.ὧὮὧὠὢὢὦὪὭὢὨ.CharController);player.SetRotation(direction.normalized);player.SetMoveStart();
      approachTarget=target;approachMap=field.ὮὬὬὮὠὮὪὠὧὩὪ.Id;approachContact=false;approachUntil=DateTime.UtcNow.AddSeconds(2).Ticks;squareNavScene=frame.Scene;squareNavUntil=approachUntil;
     }
     else if(c.Kind=="mainline_reposition"){
      var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var travel=CollectionProgressNative.Travel(frame);
      mainlineStealthNav=LiveProtocol.TransitRequiresStealth(field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId,c.RequireStealth);
      if(mainlineStealthNav&&!TalentSkillManager.ὪὫὢὨὯὭὦὪὦὨὣ.IsTalentSkillDurationing(ὪὯὯὢὨὮὨὠὥὤὬ.Stealth))throw new InvalidOperationException("Protected transit requires active stealth");
      if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE"||!travel.Maps.Any(x=>x.Id==travel.Map&&x.CanSummon))throw new InvalidOperationException("Current map does not allow waypoint creation");
      var player=field.ὪὨὯὢὫὮὨὩὮὡὬ;var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;var agent=move.ὢὮὡὭὢὥὠὧὧὯὬ;
      if(agent==null){move.CanNavReach(player.transform.position);agent=move.ὢὮὡὭὢὥὠὧὧὯὬ;}
      if(agent==null)throw new InvalidOperationException("travel_unreachable:navigation_initialization_failed");
      var origin=player.transform.position;var offset=player.ὨὩὨὫὢὯὤὡὬὪὦ-origin;UnityEngine.Vector3? goal=null;
      int mask=(1<<field.ὯὠὫὯὫὥὬὭὠὢὩ)+(1<<field.ὠὧὮὤὥὣὬὧὠὫὨ);
      foreach(float radius in new[]{1f,2f,4f,8f}){
       for(int i=0;i<16;i++){
        float a=i*UnityEngine.Mathf.PI/8;var point=origin+new UnityEngine.Vector3(UnityEngine.Mathf.Cos(a)*radius,0,UnityEngine.Mathf.Sin(a)*radius);UnityEngine.AI.NavMeshHit hit;
        if(!UnityEngine.AI.NavMesh.SamplePosition(point,out hit,.5f,agent.areaMask)||Math.Abs(hit.position.y-origin.y)>agent.height||!move.CanNavReach(hit.position))continue;
        if(UnityEngine.Physics.OverlapSphere(hit.position+offset,.4f,mask).Any(x=>x!=null&&x.gameObject.GetComponent<WayPointController>()!=null))continue;
        goal=hit.position;break;
       }
       if(goal.HasValue)break;
      }
      if(!goal.HasValue)throw new InvalidOperationException("travel_unreachable:no_legal_waypoint_ground");
      Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);move.ChangeMoveType(MoveController.ὧὮὧὠὢὢὦὪὭὢὨ.Navigation);player.SetMoveStart();
      if(!move.SetMoveNav(goal.Value,null,true)){field.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);throw new InvalidOperationException("Waypoint approach did not start");}
      squareNavScene=frame.Scene;squareNavUntil=DateTime.UtcNow.AddSeconds(20).Ticks;
     }
     else if(c.Kind=="sichuan_open"||c.Kind=="sichuan_select"){MiniGamesNative.DispatchSichuan(c,u);}
     else if(c.Kind=="route_probe"){
      float probeLength=CollectionProgressNative.StartProbe(frame,c);mainlineStealthNav=FieldRoutePilot.Capture().Protected;approachTarget=null;squareNavScene=frame.Scene;squareNavUntil=DateTime.UtcNow.AddSeconds(LiveProtocol.NavigationSeconds(probeLength)).Ticks;
     }
     else if(c.Kind=="mainline_walk"){
      var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;
      if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE"||!(CollectionProgressNative.IsStoryField(field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId)||LiveProtocol.CollectionEventPack(field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId)))throw new InvalidOperationException("Mainline field required");
      var target=Find(typeof(FieldObjectBase)).Cast<FieldObjectBase>().Single(x=>x.GetInstanceID()==c.Value);
      if(!(target is GateSpotData||target is FieldRewardObjectController||target is WayPointController||CollectionProgressNative.IsStealNpc(target as NPCController)))throw new InvalidOperationException("Gathering target required");
      var gate=target as GateSpotData;if(gate!=null){var map=ὩὥὫὮὯὥὮὪὨὡὩ.ὧὥὮὪὣὬὦὡὫὧὢ(gate.ὤὦὨὨὭὮὯὡὧὤὯ);if(map==null||map.PackId!=field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId)throw new InvalidOperationException("Gate leaves current chapter");}
      mainlineStealthNav=LiveProtocol.TransitRequiresStealth(field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId,c.RequireStealth);
      if(mainlineStealthNav&&!TalentSkillManager.ὪὫὢὨὯὭὦὪὦὨὣ.IsTalentSkillDurationing(ὪὯὯὢὨὮὨὠὥὤὬ.Stealth))throw new InvalidOperationException("Protected transit requires active stealth");
      var player=field.ὪὨὯὢὫὮὨὩὮὡὬ;var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;
      UnityEngine.Vector3 destination=walkDestination;float length=walkLength;
      if(!move.CanNavReach(destination))throw new InvalidOperationException("travel_unreachable:native_check");
      Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);move.ChangeMoveType(MoveController.ὧὮὧὠὢὢὦὪὭὢὨ.Navigation);player.SetMoveStart();
      length=FieldRoutePilot.Start(destination,mainlineStealthNav,true,gate==null?0:gate.GetInstanceID());
      squareNavScene=frame.Scene;squareNavUntil=DateTime.UtcNow.AddSeconds(LiveProtocol.NavigationSeconds(length)).Ticks;
     }
     else if(c.Kind=="mainline_menu"){
      if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE")throw new InvalidOperationException("Field idle required");
      // Direct native routes have no active FieldRoutePilot. Cancel them too
      // before a talent menu/cast can carry the player into a map trigger.
      Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);
      GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);
      squareNavUntil=0;mainlineStealthNav=false;approachTarget=null;
      ὩὭὨὪὨὨὮὣὪὣὥ.ὢὣὠὮὩὭὧὭὦὪὨ(delegate(QuickMenuUI menu){menu.SetSpecificTalentSkill((ὪὯὯὢὨὮὨὠὥὤὬ)c.Value);menu.SetMenuByPlayer();});
     }
     else if(c.Kind=="mainline_quickbar_page"){FieldQuickbarNative.SelectPage((GameFieldDefaultUI)u,c.Value);}
     else if(c.Kind=="mainline_quickbar_apply"){FieldQuickbarNative.ApplyPreset((GameFieldDefaultUI)u,frame.AccountKey,c.Value,c.Items);}
     else if(c.Kind=="mainline_quickbar_restore"){FieldQuickbarNative.RestorePreset((GameFieldDefaultUI)u,c.Value,c.Items);}
     else if(c.Kind=="mainline_quickbar_talent"){
      if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE")throw new InvalidOperationException("Field idle required");
      Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);
      GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);
      squareNavUntil=0;mainlineStealthNav=false;approachTarget=null;
      FieldQuickbarNative.ExecuteSlot((GameFieldDefaultUI)u,c.Value,(int)c.Items[0],c.Items[1]);
     }
     else if(c.Kind=="dispatch_menu"){
      // Native talent navigation only; claiming and currency use remain ordinary UI actions.
      if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE")throw new InvalidOperationException("Dispatch navigation requires field idle");
      ὩὭὨὪὨὨὮὣὪὣὥ.ὢὣὠὮὩὭὧὭὦὪὨ(delegate(QuickMenuUI menu){
       menu.SetSpecificTalentSkill(ὪὯὯὢὨὮὨὠὥὤὬ.Dispatch);
       menu.SetMenuByPlayer();
      });
     }
     else if(LivePolicy.QuizKind(c.Kind)){MiniGamesNative.Dispatch(c,u);}
     else if(LivePolicy.RewardKind(c.Kind)){RewardNative.Dispatch(c,u);}
     else if(LivePolicy.VotingKind(c.Kind)){VotingNative.Dispatch(c,u);}
     else if(c.Kind=="reward_refresh"){
      // Query server-owned progress before resuming a reset/rejected claim.
      ὢὮὥὡὩὥὧὨὥὢὢ.ὣὮὢὩὤὯὬὯὩὪὣ();
      ὨὩὤὣὡὣὦὭὭὤὪ.ὩὠὠὠὢὠὣὫὬὫὥ();
     }
     else if(c.Kind=="dice_query"){
      var state=RewardNative.Capture();
      if(state.Kind!="MiniGameDiceUI"||!state.Ready||state.Auto)throw new InvalidOperationException("Dice must be idle for server query");
      var schedule=Proto.Net.EventScheduleDBInfo.Parser.ParseJson(state.Schedule);
      ὤὦὣὡὠὤὪὩὦὤὤ.ὨὬὥὭὫὠὨὨὦὭὡ(new[]{schedule.Id},null);
     }
     else if(c.Kind=="pass_select"){
      var pass=(PassUI)u;
      if(!pass.ὠὤὭὯὯὪὯὧὮὪὬ.Any(x=>x.ὥὬὭὪὪὦὬὩὦὧὠ==c.Value))throw new InvalidOperationException("Requested pass is not active for this account");
      pass.Init(PassUI.ὠὥὧὪὫὩὦὫὣὪὠ.EPassBanner,c.Value,PassUIPrefabBase.ὨὧὬὫὥὯὠὢὨὤὮ.Mission);
     }
     else if(c.Kind=="pass_init"){
      var pass=(PassUI)u;
      if(pass.ὠὤὭὯὯὪὯὧὮὪὬ.Count!=0||pass.ὦὩὪὣὣὤὣὯὩὠὢ!=0)throw new InvalidOperationException("Pass already initialized");
      pass.Init(PassUI.ὠὥὧὪὫὩὦὫὣὪὠ.EMenuUI,0);
     }
     else if(LivePolicy.PreviewKind(c.Kind)){
      if(c.Kind.StartsWith("square_")){
       if(!Singleton<PackManager>.ὪὫὢὨὯὭὦὪὦὨὣ.IsSquarePack())throw new InvalidOperationException("Not in square");
       var nav=Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
       var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var actor=field.ὪὨὯὢὫὮὨὩὮὡὬ;
       if(c.Kind=="square_cancel_nav"){SquareRoutePilot.Cancel("桌面请求停止移动");nav.ClearQuestNav(true);field.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);squareNavUntil=0;}
       else if(c.Kind=="square_route_probe"){
        var goal=new Vector3(c.Items[0]/1000f,c.Items[1]/1000f,c.Items[2]/1000f);
        if(Vector3.Distance(goal,actor.transform.position)>180)throw new InvalidOperationException("广场移动测试目标超出范围");
        SquareRoutePilot.Begin(c,null,null,goal);
       }
       else if(c.Kind=="square_shop_nav"||c.Kind=="square_shop_interact"){
        if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE")throw new InvalidOperationException("Merchant requires idle field");
        var merchant=TradeObservation.Merchant();
        if(c.Kind=="square_shop_interact"){
         if(!merchant.ὩὤὨὮὥὦὫὭὫὭὨ)throw new InvalidOperationException("Merchant not in interaction range");
         SquareRoutePilot.Cancel("商人交互");merchant.InteractionFieldObject();
        }else SquareRoutePilot.Begin(c,merchant,null,merchant.ὩὬὧὢὧὬὠὡὦὥὧ);
       }
       else if(c.Kind=="square_goddess_interact"){
        var statue=Find(typeof(Field.SquareStatueObject)).Cast<Field.SquareStatueObject>().Single();
        if(!statue.ὩὤὨὮὥὦὫὭὫὭὨ)throw new InvalidOperationException("Goddess not in interaction range");
        SquareRoutePilot.Cancel("女神像交互");statue.InteractionFieldObject();
       }else if(c.Kind=="square_goddess_nav"){
        if(!ὮὨὬὣὪὩὨὫὨὦὫ.ὮὫὪὢὥὨὢὠὡὪὥ)throw new InvalidOperationException("Goddess reward already received");
        var statue=Find(typeof(Field.SquareStatueObject)).Cast<Field.SquareStatueObject>().Single();
        SquareRoutePilot.Begin(c,statue,null,statue.ὩὬὧὢὧὬὠὡὦὥὧ);
       }else{
        var target=Find(typeof(FieldStatueObjectController)).Concat(Find(typeof(FieldGuildRaidStatueObjectController))).Cast<FieldObjectBase>().Single(x=>x.ὪὬὣὧὥὨὦὯὨὮὬ==c.Value);
        if(ὢὯὯὣὧὦὯὠὢὪὬ.ὭὬὢὤὬὦὬὤὢὡὯ(c.Value))throw new InvalidOperationException("Ranking reward already received");
        var rewardField=target is FieldGuildRaidStatueObjectController?"_rewardCollider":"_statueRewardCollideDector";
        var reward=(Component)Fields(target.GetType()).Single(x=>x.Name==rewardField).GetValue(target);
        var collider=reward==null?null:reward.GetComponent<Collider>();
        if(collider==null||!collider.enabled||!collider.gameObject.activeInHierarchy)throw new InvalidOperationException("Ranking reward collider unavailable");
        // Walk through the actual reward trigger; never consume its edge getter.
        var goal=collider.bounds.center;
        SquareRoutePilot.Begin(c,target,collider,goal);
       }
      }else if(c.Kind=="mail_collect_filtered"||c.Kind=="mail_page"){
       var mail=(MailUI)u;
       if((int)mail.ὭὯὫὫὮὡὠὮὤὬὨ!=c.Value)throw new InvalidOperationException("mail_tab_rejected");
       if(c.Kind=="mail_page"){
        if(c.Value==0)ὪὨὣὠὦὣὥὤὭὢὤ.ὭὩὭὣὤὩὭὥὢὥὦ(c.Items[0],100,mail.RefreshMail);
        else ὪὨὣὠὦὣὥὤὭὢὤ.ὫὠὨὦὫὠὨὧὭὥὠ(c.Items[0],20,mail.RefreshMail);
       }else{
        var rows=mail.ὦὧὣὥὯὦὤὨὮὯὬ.Where(m=>c.Items.Contains(m.InvenIndex)).ToList();
        if(rows.Count!=c.Items.Length)throw new InvalidOperationException("mail_selection_changed");
        // Recheck live attachments immediately before dispatch, never invoke the recursive ReceiveAllMails callback.
        if(rows.Any(m=>m.ItemType.Count!=m.ItemId.Count||m.ItemType.Count!=m.ItemCount.Count||m.ItemType.Any(t=>t==15||t==24)))
         throw new InvalidOperationException("mail_attachment_data_unavailable");
        ὪὨὣὠὦὣὥὤὭὢὤ.ὣὤὦὪὡὫὡὯὯὣὠ();
        ὪὨὣὠὦὣὥὤὭὢὤ.ὫὬὩὯὨὨὮὮὯὫὠ(mail.ὭὯὫὫὮὡὠὮὤὬὨ,rows,()=>{
         ὪὨὣὠὦὣὥὤὭὢὤ.ὠὨὠὪὪὦὨὪὬὪὢ();
         if(mail!=null&&mail.gameObject.activeInHierarchy)mail.RefreshMail();
        });
       }
      }else if(c.Kind=="mail_tab"){
       var tabs=(Array)Fields(u.GetType()).Single(x=>x.Name=="_mailTabs").GetValue(u);
       var tab=tabs.GetValue(c.Value);var root=(GameObject)tab.GetType().GetField("root").GetValue(tab);
       u.OnClickUI(root);
      }else if(c.Kind=="equipment_craft_menu")EquipmentMakingSelectUI.Open(false);
      else if(c.Kind=="equipment_craft_preview"){
       var menu=(EquipmentMakingSelectUI)u;
    EquipmentToolsNative.PreviewCraft(menu,c.Value==0?1:c.Value);
      }else{
       var items=c.Items.Select(id=>ὡὩὩὤὡὯὩὡὧὥὦ.ὥὯὬὦὠὪὭὢὪὯὩ(id)).ToList();
       if(items.Any(x=>x==null))throw new InvalidOperationException("Equipment no longer exists");
       if(c.Kind=="equipment_refine_preview"){
        if(items[0].BaseInfo.Level!=9)throw new InvalidOperationException("Refinement requires +9");
        ὩὭὨὪὨὨὮὣὪὣὥ.ὢὣὠὮὩὭὧὭὦὪὨ(delegate(EquipmentUpgradeUI ui){ui.SetEquipmentUI(items[0]);});
       }else{
        if(items.Any(x=>x.LockFlag!=0||x.KeepFlag!=0||x.UseChar!=0))throw new InvalidOperationException("Protected equipment");
        var ids=c.Items.ToList();
        if(c.Kind=="equipment_break_preview")ὩὭὨὪὨὨὮὣὪὣὥ.ὢὣὠὮὩὭὧὭὦὪὨ(delegate(EquipmentBreakPopupUI ui){ui.SetUI(ids);});
        else{
         var forge=(EquipmentForgeSelector)Fields(u.GetType()).Single(x=>x.Name=="_equipmentForgeSelector").GetValue(u);
         ὩὭὨὪὨὨὮὣὪὣὥ.ὢὣὠὮὩὭὧὭὦὪὨ(delegate(EquipmentUpgradePopupUI ui){ui.Open(ids,forge.ὤὬὪὨὤὭὤὬὨὧὫ);});
        }
       }
      }
     }
     else if(c.Kind=="back")u.OnClickBackButton();
     else if(c.Kind=="pointer"){
      if(EventSystem.current==null)throw new InvalidOperationException("No active UI event system");
      UiInteractionReadiness.PreparePointer(u,targets[c.TargetId]);
      ExecuteEvents.Execute(targets[c.TargetId],new PointerEventData(EventSystem.current){button=PointerEventData.InputButton.Left},ExecuteEvents.pointerClickHandler);
     }else u.OnClickUI(targets[c.TargetId]);
     r.State="dispatched";Save(r);pending=r;
    }catch(Exception e){
     var cause=e.GetBaseException();
     // These local path checks precede SetMoveNav and cannot submit a game
     // interaction. A blocked NPC approach is recoverable, not an unknown theft.
     if(c.Kind=="mainline_walk"&&cause is InvalidOperationException&&cause.Message.StartsWith("travel_unreachable:",StringComparison.Ordinal)){
      r.State="rejected";r.Error=cause.Message;r.MayHaveDispatched=false;
     }else{r.State="unknown";r.Error=cause.ToString();}
     Save(r);
    }
   }catch(Exception e){Write(errorPath,new Frame{ProcessId=pid,ProcessStartTicks=start,Instance=instance,AtUtcTicks=DateTime.UtcNow.Ticks,Error=e.GetBaseException().ToString()});}
   finally{
    cachingFinds=false;foundByType.Clear();busy=false;
    // Schedule the next observation from completion time so a heavy frame
    // never starves Unity render frames back-to-back.
    long done=DateTime.UtcNow.Ticks;
    SyncMailboxFlags();
    long endRemote=BD2.LocalIpc.RuntimeFiles.LastRemoteAccessTicks;
    if(endRemote!=lastSeenRemoteAccess){lastSeenRemoteAccess=endRemote;awakeUntilTicks=done+TimeSpan.TicksPerSecond*4;}
    if(cachedPaused&&!LegacyObservation&&!retiring&&lastSeenWriteSeq>0&&pending==null&&approachTarget==null&&SquareRoutePilot.Current==null&&!FieldRoutePilot.IsActive&&!FieldPotNative.IsActive&&!FieldQuickbarNative.HasPendingBackup&&squareNavUntil==0&&!MiniGamesNative.DiceActive&&!WeeklyNpcNative.IsActive&&!PluginHost.HasWork(live)&&!Evidence.HasPendingQueue&&!Evidence.HasInFlight&&!EquipmentToolsNative.HasActiveRefinement&&done>=awakeUntilTicks){
     dormant=true;
    }
    workCheckAt=done+TimeSpan.TicksPerMillisecond*100;
    next=done+TimeSpan.TicksPerMillisecond*(cachedPaused&&!LegacyObservation?1000:500);
   }
  }
 }
}
namespace BD2Daily.Live {
 internal static class BackgroundErrorNative {
  const BindingFlags Flags=BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance|BindingFlags.DeclaredOnly;
  static readonly FieldInfo textField=typeof(MessagePopupUI).GetField("_textMessage",Flags);
  static readonly FieldInfo cancelField=typeof(MessagePopupUI).GetField("_buttonCancel",Flags);
  static readonly FieldInfo okField=typeof(MessagePopupUI).GetField("_buttonOK",Flags);
  static readonly FieldInfo[] delegateFields=typeof(MessagePopupUI).GetFields(Flags).Where(f=>typeof(Delegate).IsAssignableFrom(f.FieldType)).ToArray();
  // The platform wrapper only invokes its optional onClose delegate. Verify its IL,
  // not an obfuscated method name, before treating a null callback as acknowledgement-only.
  static bool EmptyClose(Delegate callback){
   if(callback==null)return true;
   foreach(var d in callback.GetInvocationList()){
    if(d.Target==null||d.Method.DeclaringType.DeclaringType==null||d.Method.DeclaringType.DeclaringType.FullName!="gamfs.Platform.PlatformManager")return false;
    var il=d.Method.GetMethodBody().GetILAsByteArray();
    if(il.Length!=17||il[0]!=0x02||il[1]!=0x7b||il[6]!=0x25||il[7]!=0x2d||il[8]!=0x02||il[9]!=0x26||il[10]!=0x2a||il[11]!=0x6f||il[16]!=0x2a)return false;
    var field=d.Method.Module.ResolveField(BitConverter.ToInt32(il,2));var invoke=d.Method.Module.ResolveMethod(BitConverter.ToInt32(il,12));
    if(field.FieldType!=typeof(Action)||field.GetValue(d.Target)!=null||invoke.DeclaringType!=typeof(Action)||invoke.Name!="Invoke")return false;
   }
   return true;
  }
  internal static string Context(UIBase ui){
   try{
    if(!(ui is MessagePopupUI)||ui.gameObject.name!="ErrorMessagePopupUI(Clone)")return "";
    var label=textField.GetValue(ui) as TMPro.TMP_Text;
    var cancel=cancelField.GetValue(ui) as Button;
    if(label==null||cancel!=null&&cancel.gameObject.activeInHierarchy)return "";
    var callbacks=new List<Delegate>(delegateFields.Length);
    for(int i=0;i<delegateFields.Length;i++){var d=delegateFields[i].GetValue(ui) as Delegate;if(d!=null)callbacks.Add(d);}
    if(BackgroundErrorPolicy.RestartTimeout(new[]{label.text})&&callbacks.Count==1&&BackgroundErrorPolicy.RestartOnly(callbacks[0],typeof(AppManager)))return BackgroundErrorPolicy.RestartContext;
    string context=BackgroundErrorPolicy.RegionLookupTimeout(new[]{label.text})?BackgroundErrorPolicy.Context:
     BackgroundErrorPolicy.StoreInitUnavailable(new[]{label.text})?BackgroundErrorPolicy.StoreInitContext:
     BackgroundErrorPolicy.RequestTimeout(new[]{label.text})?BackgroundErrorPolicy.RequestContext:
     WeeklyNpcNative.OwnsQuestError()&&BackgroundErrorPolicy.QuestRejected(new[]{label.text})?BackgroundErrorPolicy.QuestContext:"";
    if(context.Length==0)return "";
    bool platformWrapper=context==BackgroundErrorPolicy.Context||context==BackgroundErrorPolicy.StoreInitContext;
    for(int i=0;i<callbacks.Count;i++)
     if(!platformWrapper||!EmptyClose(callbacks[i]))return "";
    return context;
   }catch{return "";}
  }
  internal static void Acknowledge(UIBase ui){
   var context=Context(ui);if(context!=BackgroundErrorPolicy.Context&&context!=BackgroundErrorPolicy.StoreInitContext&&context!=BackgroundErrorPolicy.RequestContext&&context!=BackgroundErrorPolicy.QuestContext)throw new InvalidOperationException("Background notification changed; no input sent");
   var button=(Button)okField.GetValue(ui);
   if(button==null||!button.gameObject.activeInHierarchy||!button.interactable)throw new InvalidOperationException("Background notification is not ready");
   ui.OnClickUI(button.gameObject);
   if(context==BackgroundErrorPolicy.RequestContext)CollectionProgressNative.TimeoutRead();
  }
  internal static void Restart(UIBase ui){
   if(Context(ui)!=BackgroundErrorPolicy.RestartContext)throw new InvalidOperationException("Network restart callback changed; no input sent");
   var button=(Button)okField.GetValue(ui);
   if(button==null||!button.gameObject.activeInHierarchy||!button.interactable)throw new InvalidOperationException("Network confirmation is not ready");
   ui.OnClickUI(button.gameObject);
  }
 }
}
