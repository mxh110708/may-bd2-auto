using System.Diagnostics;
using System.Reflection;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Security.Cryptography;
using System.Text;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Dustweave;
using BD2Daily.Live;
using SharpMonoInjector;
using Dustweave.Compatibility;


namespace Dustweave.Connection;
public static class LiveEntry
{
 public static string Fingerprint=>Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(typeof(LiveEntry).Module.ModuleVersionId.ToString()+"|plugin-v2|"+DailyPlugin.Current.Fingerprint)));
 public static bool IsFreshFrame(Frame? frame,int processId,long startTicks,long nowTicks)=>
  frame!=null&&frame.ProcessId==processId&&frame.ProcessStartTicks==startTicks&&frame.AtUtcTicks>nowTicks-TimeSpan.FromSeconds(3).Ticks;
 public static async Task<Frame?> WaitForReadyFrameAsync(
  string? fingerprint,
  string expectedFingerprint,
  Func<Frame?> readFrame,
  Func<bool> isRunning,
  Func<long> utcNowTicks,
  Func<int,CancellationToken,Task> delay,
  int processId,
  long startTicks,
  CancellationToken cancellation,
  int timeoutMs=5000,
  int pollMs=80)
 {
  var frame=readFrame();
  if(IsFreshFrame(frame,processId,startTicks,utcNowTicks()))return frame;
  // An idle bridge enters dormancy and stops refreshing snapshot.json until a
  // remote IPC read wakes it on the next Unity frame; a newly activated suite
  // module also needs one frame to publish its first snapshot.
  if(fingerprint!=expectedFingerprint)return frame;
  long deadline=utcNowTicks()+TimeSpan.FromMilliseconds(timeoutMs).Ticks;
  while(utcNowTicks()<deadline){
   cancellation.ThrowIfCancellationRequested();
   if(!isRunning())return frame;
   await delay(pollMs,cancellation);
   frame=readFrame();
   if(IsFreshFrame(frame,processId,startTicks,utcNowTicks()))return frame;
  }
  return frame;
 }
 public static async Task RunAsync(string[] args,bool configureConsole=true,Func<string[],Task>? invokeUtility=null,string evidenceSpec="daily-evidence-spec.json",CancellationToken cancellation=default)
 {
cancellation.ThrowIfCancellationRequested();
if(configureConsole)Console.OutputEncoding=new UTF8Encoding(false);
var root=Path.Combine(DailyIdentity.DataRoot,"live");Directory.CreateDirectory(root);BD2.LocalIpc.DesktopFiles.Configure(root,LiveProtocol.LiveEntries);
try {
 if(args.Length==1&&args[0]=="locate"){
  var host=new DailyGameHost();var game=host.Find()??throw new Exception("请先启动游戏");
  Console.WriteLine(JsonSerializer.Serialize(new{managed=Path.Combine(Path.GetDirectoryName(game.Executable)!,"BrownDust II_Data","Managed"),processId=game.ProcessId,startTicks=game.StartTicks}));return;
 }
 if(args.Length==1&&args[0]=="ready"){
  using var controller=new FileStream(Path.Combine(root,"controller.lock"),FileMode.OpenOrCreate,FileAccess.ReadWrite,FileShare.ReadWrite);
  controller.Lock(0,1);

  // Explicit desktop Start only. Compilation/config generation do not send gameplay.
  var host=new DailyGameHost();var game=host.Find()??throw new Exception("Game not running");
  var pipe=BD2.LocalIpc.DesktopFiles.Connect(root,game.ProcessId,game.StartTicks);string? fingerprint=null;try{fingerprint=pipe.Fingerprint();}catch(IOException){}catch(TimeoutException){}
  if(BD2.LocalIpc.DesktopFiles.Exists(Path.Combine(root,"command.json")))throw new Exception("Another operation is in flight");
  var frame=await WaitForReadyFrameAsync(
   fingerprint,
   Fingerprint,
   ()=>DailyJson.TryRead<Frame>(Path.Combine(root,"snapshot.json")),
   ()=>host.IsRunning(game),
   ()=>DateTime.UtcNow.Ticks,
   (ms,ct)=>Task.Delay(ms,ct),
   game.ProcessId,
   game.StartTicks,
   cancellation);
  var managed=Path.Combine(Path.GetDirectoryName(game.Executable)!,"BrownDust II_Data","Managed");
  using var storage=DailyCacheStorage.Lease(DailyIdentity.DataRoot);
  string output=Path.Combine(DailyCacheStorage.Area(DailyIdentity.DataRoot,"live/prepared"),DailyIdentity.Version);Directory.CreateDirectory(output);
  async Task Invoke(params string[] argv){
   if(invokeUtility!=null){await invokeUtility(argv);return;}
   var start=DailyTools.StartInfo(AppContext.BaseDirectory,"live");
   foreach(var arg in argv)start.ArgumentList.Add(arg);
   await DailyHelperLifetime.RunPreparationAsync(start,argv[0],Console.WriteLine,cancellation);
  }
  bool fresh=IsFreshFrame(frame,game.ProcessId,game.StartTicks,DateTime.UtcNow.Ticks);
  if(!fresh||frame!.BridgeVersion!=LiveProtocol.BridgeVersion||fingerprint!=Fingerprint){
   if(DailySuite.Enabled)throw new InvalidOperationException("统一日常模块尚未就绪，请返回日常助手重新连接；不会单独替换组件。");
   await Invoke("prepare",managed,output);
   await Invoke(fresh?"upgrade":"attach",Path.Combine(output,"bridge.dll"));
  }
  // In-process prepare/attach can replace DesktopFiles' routed client. Open the
  // client that subsequent writes actually use, rather than the pre-attach handle.
  if(!host.IsRunning(game))throw new InvalidOperationException("连接准备期间游戏进程已变化，请重新连接。");
  pipe=BD2.LocalIpc.DesktopFiles.Connect(root,game.ProcessId,game.StartTicks);
  // Opening a new writer clears pending mailbox inputs. Check before ownership
  // changes, including manual read-only preparation outside a daily queue.
  if(BD2.LocalIpc.DesktopFiles.Exists(Path.Combine(root,"command.json")))throw new Exception("Another operation is in flight");
  pipe.Open(Fingerprint);BD2.LocalIpc.DesktopFiles.Write(Path.Combine(root,"pause"),new byte[0]);
  var preparationClock=Stopwatch.StartNew();
  JsonObject? DiagnosticRead(string name){
   try{return DailyJson.TryRead<JsonObject>(Path.Combine(root,name));}
   catch(Exception e)when(e is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or TimeoutException){return null;}
  }
  var trail=new DailyDiagnosticTrail(DailyIdentity.DataRoot,()=>preparationClock.Elapsed.TotalSeconds,()=>DateTime.UtcNow.Ticks,
   readPerformance:()=>DiagnosticRead("performance.json"));
  using var preparationScope=trail.Scope("connection-preparation");
  double sampledAt=double.NegativeInfinity;
  JsonObject? preparationFrame=null;
  void SamplePreparation(bool force=false){
   if(!force&&preparationClock.Elapsed.TotalSeconds-sampledAt<1)return;
   sampledAt=preparationClock.Elapsed.TotalSeconds;
   preparationFrame=DiagnosticRead("snapshot.json");
   trail.Observe(preparationFrame??new JsonObject(),"preparing-listener");
  }
  void SavePreparation(JsonObject status){
   try{
    var record=status.DeepClone().AsObject();
    record["version"]=DailyIdentity.Version;record["elapsedMs"]=preparationClock.Elapsed.TotalMilliseconds;
    record["processId"]=game.ProcessId;record["processStartTicks"]=game.StartTicks;
    var frameInfo=new JsonObject();
    foreach(string key in new[]{"AtUtcTicks","Sequence","Scene","ProcessId","ProcessStartTicks","BridgeVersion"})
     frameInfo[key]=preparationFrame?[key]?.DeepClone();
    frameInfo["surfaces"]=new JsonArray((preparationFrame?["Surfaces"] as JsonArray??new JsonArray()).OfType<JsonObject>()
     .Select(s=>s["Type"]?.GetValue<string>()).Where(s=>s!=null).Take(32).Select(s=>JsonValue.Create(s)).ToArray());
    record["frame"]=frameInfo;
    var bridgeError=DiagnosticRead("error.json");
    if(bridgeError!=null){
     var detail=new JsonObject();
     foreach(string key in new[]{"AtUtcTicks","ProcessId","ProcessStartTicks"})detail[key]=bridgeError[key]?.DeepClone();
     string message=bridgeError["Error"]?.GetValue<string>()??"";detail["error"]=message.Length>4096?message[..4096]:message;
     record["bridgeError"]=detail;
    }
    // This small latest record is exported ahead of historical step captures.
    DailyJson.Write(Path.Combine(root,"diagnostics","preparation-latest.json"),record);
   }catch(Exception e)when(e is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or TimeoutException){}
  }
  SamplePreparation(true);
  string preparedEvidence=Path.Combine(output,"evidence-config.json");
  string preparedStamp=Path.Combine(output,"evidence-config.stamp.json");
  string clientDll=Path.Combine(managed,"Assembly-CSharp.dll");
  var clientFile=new FileInfo(clientDll);
  string stampKey=$"{Fingerprint}|{evidenceSpec}|{Path.GetFullPath(clientDll)}|{clientFile.Length}|{clientFile.LastWriteTimeUtc.Ticks}";
  string fileSha256="";
  string? stampedIpcHash=null;
  bool reuseEvidence=false;
  try{
   if(File.Exists(preparedEvidence)&&File.Exists(preparedStamp)){
    var stamp=DailyJson.TryRead<JsonObject>(preparedStamp);
    byte[] cachedBytes=File.ReadAllBytes(preparedEvidence);
    fileSha256=Convert.ToHexString(SHA256.HashData(cachedBytes));
    if(stamp?["key"]?.GetValue<string>()==stampKey&&stamp?["sha256"]?.GetValue<string>()==fileSha256){
     reuseEvidence=true;
     stampedIpcHash=stamp?["ipcHash"]?.GetValue<string>();
    }
   }
  }catch(Exception e)when(e is IOException or UnauthorizedAccessException or JsonException){}
  if(!reuseEvidence){
   SavePreparation(new JsonObject{["state"]="generating-config",["ready"]=false,["phase"]="taps",["atUtcTicks"]=DateTime.UtcNow.Ticks});
   try{
    await Invoke("taps-bundled",managed,evidenceSpec,preparedEvidence);
    fileSha256=Convert.ToHexString(SHA256.HashData(File.ReadAllBytes(preparedEvidence)));
   }catch(Exception error){
    SamplePreparation(true);
    string detail=error.ToString();
    var failed=new JsonObject{["state"]=error is OperationCanceledException?"cancelled":"configuration-failed",["ready"]=false,
     ["phase"]="taps",["atUtcTicks"]=DateTime.UtcNow.Ticks,["error"]=detail.Length>8192?detail[..8192]:detail};
    SavePreparation(failed);trail.Event("preparation-failed",failed);throw;
   }
  }
  // The GUI never starts ready concurrently with a daily worker. Refuse other owners too.
  if(BD2.LocalIpc.DesktopFiles.Exists(Path.Combine(root,"command.json")))throw new Exception("Another operation is in flight");
  byte[] configBytes;
  string expectedHash;
  if(reuseEvidence&&!string.IsNullOrEmpty(stampedIpcHash)&&BD2.LocalIpc.DesktopFiles.Read(Path.Combine(root,"evidence-config.json"),out var existingBytes)&&existingBytes!=null&&Convert.ToBase64String(SHA256.HashData(existingBytes))==stampedIpcHash){
   configBytes=existingBytes;
   expectedHash=stampedIpcHash;
  }else{
   using(var config=JsonDocument.Parse(File.ReadAllText(preparedEvidence)))DailyJson.Write(Path.Combine(root,"evidence-config.json"),config.RootElement);
   BD2.LocalIpc.DesktopFiles.Read(Path.Combine(root,"evidence-config.json"),out var writtenBytes);
   configBytes=writtenBytes!;
   expectedHash=Convert.ToBase64String(SHA256.HashData(configBytes));
   try{DailyJson.Write(preparedStamp,new{key=stampKey,sha256=fileSha256,ipcHash=expectedHash});}
   catch(Exception e)when(e is IOException or UnauthorizedAccessException){}
  }
  DailyJson.Write(Path.Combine(root,"current-client.json"),new{managed});
  using var expectedConfig=JsonDocument.Parse(configBytes);
  var expectedRoles=expectedConfig.RootElement.GetProperty("Taps").EnumerateArray().Select(x=>x.GetProperty("Role").GetString()!).ToHashSet();
  bool evidenceReady=false;JsonObject health=new(){["state"]="missing",["ready"]=false};
  var readinessClock=Stopwatch.StartNew();var readinessWindow=new DailyEvidence.PreparationWindow();
  while(true){
   cancellation.ThrowIfCancellationRequested();
   if(!host.IsRunning(game))throw new DailyGameExitedException();
   health=DailyEvidence.PreparationStatus(DailyJson.TryRead<JsonObject>(Path.Combine(root,"evidence.json")),expectedHash,expectedRoles,DateTime.UtcNow.Ticks);
   if(health["ready"]!.GetValue<bool>()){evidenceReady=true;break;}
   if(readinessWindow.Expired(health,readinessClock.Elapsed.TotalSeconds))break;
   SamplePreparation();
   await Task.Delay(200,cancellation);
  }
  SamplePreparation(true);SavePreparation(health);trail.Event("listener-health",health);
  if(!evidenceReady)throw new InvalidOperationException(DailyEvidence.PreparationMessage(health["state"]!.GetValue<string>()));
  Console.WriteLine("Daily execution connection ready");return;
 }
 if(args.Length==1&&args[0]=="connect-observer"){
  var host=new DailyGameHost();
  using var sessions=new AccountSessions(host);
  await CurrentGameObservation.ConnectAsync(sessions,host,Console.WriteLine,CancellationToken.None);
  Console.WriteLine("Current game identity observed; account switch controls unchanged.");return;
 }
 if(args.Length==1&&(args[0]=="connect"||args[0]=="check-current")){
  var host=new DailyGameHost();
  using var sessions=new AccountSessions(host);
  var coordinator=new DailyCoordinator(sessions,host,DailyIdentity.DataRoot);
  coordinator.Progress+=p=>Console.WriteLine(JsonSerializer.Serialize(p));
  Console.CancelKeyPress+=(_,e)=>{e.Cancel=true;coordinator.Stop();};
  if(args[0]=="check-current"){
   var catalog=sessions.Read();
   var target=catalog.Accounts.SingleOrDefault(a=>a.Valid&&a.AccountKey==catalog.CurrentKey)
    ??throw new InvalidOperationException("Current account must already be saved before launch verification");
   await coordinator.InspectAsync(new[]{target});
  }else await coordinator.ConnectCurrentAsync();return;
 }
 if(args.Length==4&&(args[0]=="taps"||args[0]=="taps-bundled")){TapManifest.Generate(args[1],args[2],args[3],args[0]=="taps-bundled");return;}
 if(args.Length==4&&args[0]=="taps-all"){
  var specs=Directory.GetFiles(args[2],"*-evidence-spec.json").OrderBy(p=>p,StringComparer.Ordinal).ToArray();
  if(specs.Length==0)throw new InvalidDataException("No evidence specifications found");
  Directory.CreateDirectory(args[3]);
  foreach(var spec in specs)TapManifest.Generate(args[1],spec,Path.Combine(args[3],Path.GetFileName(spec)));
  File.WriteAllText(Path.Combine(args[3],"result.json"),JsonSerializer.Serialize(new{status="passed",count=specs.Length,realGameTouched=false}));return;
 }
 if(args.Length==1&&args[0]=="self-test"){SelfTest.Run();return;}
 if(args.Length==3&&(args[0]=="prepare"||args[0]=="generate-live-contract"||args[0]=="generate-plugin-contract")){
  var managed=Path.GetFullPath(args[1]);var output=Path.GetFullPath(args[2]);Directory.CreateDirectory(output);
  var assembly=Assembly.GetExecutingAssembly();
  var sources=DustweaveSharedResources.Names(assembly).Where(n=>n.StartsWith("Live.")&&n.EndsWith(".cs")).Select(n=>{using var stream=DustweaveSharedResources.Open(assembly,n)!;using var reader=new StreamReader(stream);return CSharpSyntaxTree.ParseText(reader.ReadToEnd(),path:n);}).Concat(DailyPlugin.Current.HookSources.Select((text,index)=>CSharpSyntaxTree.ParseText(text,path:"Plugin."+index+".cs"))).Append(CSharpSyntaxTree.ParseText("namespace BD2.LocalIpc { public static class Build { public const string Fingerprint="+JsonSerializer.Serialize(Fingerprint)+"; public const string PluginFingerprint="+JsonSerializer.Serialize(DailyPlugin.Current.Fingerprint)+"; } }"));
  if(args[0]=="generate-live-contract"||args[0]=="generate-plugin-contract"){
   var specs=DustweaveSharedResources.Names(assembly).Where(n=>n.StartsWith("Live.Spec.")).Select(n=>{using var stream=DustweaveSharedResources.Open(assembly,n)!;using var reader=new StreamReader(stream);return reader.ReadToEnd();});
   var contract=LiveClientBindings.Generate(managed,sources,args[0]=="generate-plugin-contract"?[]:specs,args[0]=="generate-plugin-contract"?"Plugin.":null);
   File.WriteAllText(Path.Combine(output,"live-binding-contract.json"),JsonSerializer.Serialize(contract,new JsonSerializerOptions{WriteIndented=true}));
   Console.WriteLine("Baseline contract generated; no game operation.");return;
  }
  var plugin=DailyPlugin.Current;
  using var resolution=new LiveClientBindings.ResolutionContext();
  if(plugin.HookMembers.Any(p=>p.BindingContract.Length!=0)){
   var original=sources.ToArray();
    LiveBindingContract baseContract;
    using(var resource=DustweaveSharedResources.Open(assembly,"Live.BindingContract.json")!)
     baseContract=JsonSerializer.Deserialize<LiveBindingContract>(resource)!;
    sources=LiveClientBindings.Adapt(managed,original.Where(t=>!t.FilePath.StartsWith("Plugin.",StringComparison.Ordinal)),baseContract,Path.Combine(output,"bindings.json"),resolution);
   int offset=0;
   foreach(var member in plugin.HookMembers){
    var trees=original.Where(t=>t.FilePath.StartsWith("Plugin.",StringComparison.Ordinal)).Skip(offset).Take(member.HookSources.Length).ToArray();offset+=member.HookSources.Length;
     var contract=member.BindingContract.Length==0 ? baseContract : JsonSerializer.Deserialize<LiveBindingContract>(File.ReadAllBytes(Path.Combine(member.Root,member.BindingContract)))!;
     var report=plugin.HookMembers.Length==1 ? "plugin-bindings.json" : "plugin-bindings-"+member.Id+".json";
     sources=sources.Concat(LiveClientBindings.Adapt(managed,trees,contract,Path.Combine(output,report),resolution));
   }
  }else using(var resource=DustweaveSharedResources.Open(assembly,"Live.BindingContract.json")!)
   sources=LiveClientBindings.Adapt(managed,sources,JsonSerializer.Deserialize<LiveBindingContract>(resource)!,Path.Combine(output,"bindings.json"),resolution);
  var refs=new List<MetadataReference>();foreach(var file in Directory.EnumerateFiles(managed,"*.dll")){cancellation.ThrowIfCancellationRequested();try{refs.Add(MetadataReference.CreateFromFile(file));}catch(BadImageFormatException){}}
  refs.Add(MetadataReference.CreateFromImage(DailyHookCompiler.Resource("BD2Daily.Harmony.dll")));
  var compilation=CSharpCompilation.Create("BD2Daily.LiveBridge"+LiveProtocol.BridgeVersion+".Hot."+Fingerprint.Substring(0,12),sources,refs,new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary,optimizationLevel:OptimizationLevel.Release,platform:Platform.X64,deterministic:true));
  using var bytes=new MemoryStream();var result=compilation.Emit(bytes,manifestResources:new[]{new ResourceDescription("BD2Daily.Harmony.dll",()=>new MemoryStream(DailyHookCompiler.Resource("BD2Daily.Harmony.dll")),true)},cancellationToken:cancellation);
  if(!result.Success)throw new Exception(string.Join("\n",result.Diagnostics.Where(d=>d.Severity==DiagnosticSeverity.Error)));
  cancellation.ThrowIfCancellationRequested();
  File.WriteAllBytes(Path.Combine(output,"bridge.dll"),bytes.ToArray());
  using var module=Mono.Cecil.ModuleDefinition.ReadModule(Path.Combine(managed,"Assembly-CSharp.dll"));
  DailyJson.Write(Path.Combine(output,"bridge.json"),new{sha256=Convert.ToHexString(SHA256.HashData(bytes.ToArray())),clientMvid=module.Mvid.ToString(),protocol=1});Console.WriteLine("Prepared passive live bridge, game untouched.");return;
 }
 if(args.Length==2&&(args[0]=="attach"||args[0]=="upgrade")){
  bool upgrading=args[0]=="upgrade";
  var game=new DailyGameHost().Find()??throw new Exception("Game not running");
  var identity=new DailyGameHost().ReadSnapshot()??throw new Exception("Connect the daily observer first");
  if(identity.ProcessId!=game.ProcessId||identity.ProcessStartTicks!=game.StartTicks||identity.FrameUtcTicks<DateTime.UtcNow.AddSeconds(-3).Ticks)throw new Exception("Daily observer is stale");
  var pipe=BD2.LocalIpc.DesktopFiles.Connect(root,game.ProcessId,game.StartTicks);
  try{
   string fp=pipe.Fingerprint();
   var existing=await WaitForReadyFrameAsync(fp,Fingerprint,()=>DailyJson.TryRead<Frame>(Path.Combine(root,"snapshot.json")),()=>new DailyGameHost().IsRunning(game),()=>DateTime.UtcNow.Ticks,(ms,ct)=>Task.Delay(ms,ct),game.ProcessId,game.StartTicks,cancellation);
   if(fp==Fingerprint&&LiveProtocol.Ready(existing,game.ProcessId,game.StartTicks,DateTime.UtcNow.Ticks)){Console.WriteLine("Live bridge already attached");return;}
  }catch(IOException){}catch(TimeoutException){}
  var attempt=Path.Combine(root,$"attach-{game.ProcessId}-{game.StartTicks}.json");
  var payload=Path.GetFullPath(args[1]);var manifest=JsonDocument.Parse(File.ReadAllText(Path.Combine(Path.GetDirectoryName(payload)!,"bridge.json"))).RootElement;
  var bytes=File.ReadAllBytes(payload);if(Convert.ToHexString(SHA256.HashData(bytes))!=manifest.GetProperty("sha256").GetString())throw new Exception("Payload hash mismatch");
  var managed=Path.Combine(Path.GetDirectoryName(game.Executable)!,"BrownDust II_Data","Managed");
  using var module=Mono.Cecil.ModuleDefinition.ReadModule(Path.Combine(managed,"Assembly-CSharp.dll"));
  if(module.Mvid.ToString()!=manifest.GetProperty("clientMvid").GetString())throw new Exception("Client changed; prepare again");
  using var injector=new Injector(game.ProcessId);
  DailyJson.Write(attempt,new{state="attaching",game,at=DateTimeOffset.UtcNow});
  long address=injector.Inject(bytes,"BD2Daily.Live","Bridge","Load").ToInt64();
  DailyJson.Write(attempt,new{state="attached_waiting_frame",game,address,at=DateTimeOffset.UtcNow});
  for(int i=0;i<70;i++){var f=DailyJson.TryRead<Frame>(Path.Combine(root,"snapshot.json"));if(LiveProtocol.Ready(f,game.ProcessId,game.StartTicks,DateTime.UtcNow.Ticks)){DailyJson.Write(Path.Combine(root,"attach-result.json"),new{state="ready",game,address,instance=f!.Instance,bridgeVersion=LiveProtocol.BridgeVersion,at=DateTimeOffset.UtcNow});Console.WriteLine("Live observation ready; no gameplay action performed.");return;}await Task.Delay(500);}
  throw new TimeoutException("Waiting for component handoff or login; inspect pending native operations, then reconnect.");
 }
 throw new ArgumentException("connect | connect-observer | check-current | self-test | prepare <Managed> <output> | taps <Managed> <spec.json> <output.json> | attach/upgrade <bridge.dll>");
}catch(Exception e){if(args.FirstOrDefault()=="attach"||args.FirstOrDefault()=="upgrade")DailyJson.Write(Path.Combine(root,"attach-error.json"),new{state="error",operation=args[0],error=e.GetBaseException().Message,at=DateTimeOffset.UtcNow});if(!configureConsole)throw;Console.Error.WriteLine(e.GetBaseException());Environment.ExitCode=1;}

 }
}

