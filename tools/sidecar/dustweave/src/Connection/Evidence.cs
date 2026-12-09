using System;
using System.Collections;
using System.Diagnostics;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;
using HarmonyLib;
using Google.Protobuf;
namespace BD2Daily.Live {
 [DataContract] public sealed class EvidenceConfig {
  [DataMember] public string Mvid="";
  [DataMember] public int SendToken;
  [DataMember] public TapRule[] Taps=new TapRule[0];
  [DataMember] public ReadRule[] Reads=new ReadRule[0];
  [DataMember] public ClientAlias[] Aliases=new ClientAlias[0];
 }
 [DataContract] public sealed class TapRule {
  [DataMember] public string Role="",RequestType="",ResponseType="";
  [DataMember] public int RequestToken,ResponseToken;
  [DataMember] public int[] ResponseTokens;
  [DataMember] public string[] Paths=new string[0];
 }
 [DataContract] public sealed class ReadRule {
  [DataMember] public string Id="",Type="",StaticMember="";
  [DataMember] public string CollectionPath="";
  [DataMember] public string[] ItemPaths=new string[0];
  [DataMember] public int MaxItems=300;
  [DataMember] public string[] Paths=new string[0];
 }
 [DataContract] public sealed class Value {
  [DataMember] public string Path="",Json="",Error="";
 }
 [DataContract] public sealed class Reading {
  [DataMember] public string Id="",Error="";
  [DataMember] public int InstanceId;
  [DataMember] public Value[] Values=new Value[0];
 }
 [DataContract] public sealed class ObservationRequest {
  [DataMember] public long ExpiresUtcTicks;
  [DataMember] public string Id="";
  [DataMember] public string[] Prefixes=new string[0];
 }
 [DataContract] public sealed class EvidenceState {
  [DataMember] public long AtUtcTicks;
  [DataMember] public Frame Frame;
  [DataMember] public string Error="",Config="",ObservationRequest="";
  [DataMember] public string[] Taps=new string[0];
  [DataMember] public Reading[] Readings=new Reading[0];
 }
 [DataContract] public sealed class EvidenceEvent {
  [DataMember] public long AtUtcTicks,Sequence;
  [DataMember] public string Role="",Kind="",Error="";
  [DataMember] public Frame Frame;
  [DataMember] public int ErrorCode;
  [DataMember] public bool Accepted;
  [DataMember] public Value[] Values=new Value[0];
 }
 internal static class Evidence {
  internal static EvidenceAliases Aliases=new EvidenceAliases(new ClientAlias[0]);
  internal static string[] Costs=new string[0];
  private static readonly ObservationMetadata metadata=new ObservationMetadata();
  private static readonly string emptyConfigHash=HashConfig("");
  private static readonly Surface[] emptySurfaces=new Surface[0];
  private static readonly string[] emptyStrings=new string[0];
  private static readonly Reading[] emptyReadings=new Reading[0];
  private static readonly HashSet<string> resetClockMethods=new HashSet<string>(StringComparer.Ordinal){"Now()","GetDailyResetTime()","GetWeeklyResetTime()"};
  private static readonly double MsPerTick=1000.0/Stopwatch.Frequency;
  private static string configHash=emptyConfigHash;
  private static byte[] lastConfigBytes;
  private static string[] cachedTaps=emptyStrings;
  private static readonly Dictionary<string,Type> readTypes=new Dictionary<string,Type>(StringComparer.Ordinal);
  private static MethodInfo networkRequestingMethod;
  private static long cachedRequestSeq=-1;
  private static ObservationRequest cachedRequest;
  private static Frame lastEventFrameSource,lastEventFrameHeader;
  private static int totalInFlight,queuedCount;
  sealed class CompiledTap {
   internal TapRule Rule;
   internal object Parser;
   internal MethodInfo ParseFrom;
   internal string[][] ParsedPaths;
  }
  private static string HashConfig(string text){using(var hash=System.Security.Cryptography.SHA256.Create())return Convert.ToBase64String(hash.ComputeHash(Encoding.UTF8.GetBytes(text)));}
  private static bool SameBytes(byte[] a,byte[] b){if(ReferenceEquals(a,b))return true;if(a==null||b==null||a.Length!=b.Length)return false;for(int i=0;i<a.Length;i++)if(a[i]!=b[i])return false;return true;}
  [ThreadStatic] private static Dictionary<Type,DataContractJsonSerializer> serializers;
  private static DataContractJsonSerializer Serializer(Type type){var map=serializers;if(map==null)serializers=map=new Dictionary<Type,DataContractJsonSerializer>();DataContractJsonSerializer s;if(!map.TryGetValue(type,out s))map[type]=s=new DataContractJsonSerializer(type);return s;}
  private static string requestPath,configPath,evidencePath,eventsDir;
  private static ObservationRequest Request(){
   if(requestPath==null)return null;
   long seq=BD2.LocalIpc.RuntimeFiles.WriteSequence;
   if(seq>0&&seq==cachedRequestSeq)return cachedRequest;
   var bytes=BD2.LocalIpc.RuntimeFiles.Read(requestPath);
   ObservationRequest req=null;
   if(bytes!=null)using(var memory=new MemoryStream(bytes))req=(ObservationRequest)Serializer(typeof(ObservationRequest)).ReadObject(memory);
   cachedRequest=req;cachedRequestSeq=seq;
   return req;
  }
  private static readonly Dictionary<string,int> inFlight=new Dictionary<string,int>();
  private static readonly DailyHandoffQuiescence handoffQuiet=new DailyHandoffQuiescence();
  internal static bool HasInFlight{get{return System.Threading.Volatile.Read(ref totalInFlight)>0;}}
  internal static bool HasPendingQueue{get{return System.Threading.Volatile.Read(ref queuedCount)>0;}}
  internal static bool Waiting{get{if(System.Threading.Volatile.Read(ref totalInFlight)==0)return false;lock(queue)return inFlight.Any(p=>p.Value>0&&p.Key!="missions.event_query"&&p.Key!="missions.query"&&p.Key!="rewards.dice_query"&&p.Key!="voting.info");}}
  internal static string HandoffPending(){
   bool pending=Waiting;bool? networkBusy=null;
   if(pending)try{
    // The game's getter observes its actual request queue. Missing/changed
    // metadata remains unknown, never equivalent to an idle network.
    object network=ὫὨὪὠὢὨὮὤὩὤὮ.ὩὮὠὠὩὭὭὠὥὬὪ;
    var method=networkRequestingMethod;
    if(method==null&&network!=null)networkRequestingMethod=method=network.GetType().GetMethod("get_IsRequesting",BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance,null,Type.EmptyTypes,null);
    if(method!=null&&method.ReturnType==typeof(bool))networkBusy=(bool)method.Invoke(network,null);
   }catch{}
   lock(queue){
    if(!handoffQuiet.Waiting(pending,networkBusy,DateTime.UtcNow.Ticks))return "";
    return "daily request awaiting response: "+string.Join(", ",inFlight.Where(p=>p.Value>0).OrderBy(p=>p.Key).Select(p=>p.Key+"="+p.Value).ToArray())+"; network="+(networkBusy.HasValue?(networkBusy.Value?"busy":"idle"):"unknown");
   }
  }

  private static string root,last="",error="",servedRequest="";private static long seq;
  internal static bool NewDemand(long now){
   if(root==null)return false;
   try{var request=Request();return request!=null&&request.ExpiresUtcTicks>=now&&request.Id!=servedRequest;}catch{return false;}
  }
  private static Frame frame;private static Harmony harmony;private static EvidenceConfig config;
  private static MethodBase sendMethod;
  private static readonly Dictionary<Type,TapRule> sendRequests=new Dictionary<Type,TapRule>();
  private static readonly Dictionary<MethodBase,TapRule> requests=new Dictionary<MethodBase,TapRule>();
  private static readonly Dictionary<MethodBase,CompiledTap> responses=new Dictionary<MethodBase,CompiledTap>();
  private static readonly Queue<EvidenceEvent> queue=new Queue<EvidenceEvent>();
  private static Frame EventHeader(Frame source){
   if(source==null)return null;
   if(ReferenceEquals(source,lastEventFrameSource)&&lastEventFrameHeader!=null)return lastEventFrameHeader;
   var header=new Frame{Protocol=source.Protocol,BridgeVersion=source.BridgeVersion,ProcessId=source.ProcessId,ProcessStartTicks=source.ProcessStartTicks,AtUtcTicks=source.AtUtcTicks,Sequence=source.Sequence,Instance=source.Instance,Scene=source.Scene,AccountKey=source.AccountKey,PlayerKey=source.PlayerKey,UiToken=source.UiToken,Error=source.Error,PluginAvailable=source.PluginAvailable,PluginFingerprint=source.PluginFingerprint,Surfaces=emptySurfaces};
   lastEventFrameSource=source;lastEventFrameHeader=header;
   return header;
  }
  internal static void Start(string path){root=path;requestPath=Path.Combine(root,"observation-request.json");configPath=Path.Combine(root,"evidence-config.json");evidencePath=Path.Combine(root,"evidence.json");eventsDir=Path.Combine(root,"events");cachedRequestSeq=-1;cachedRequest=null;harmony=new Harmony("bd2.daily.live.evidence.v1");Directory.CreateDirectory(eventsDir);}
  private static void UnpatchHooks(){
   if(harmony!=null){if(sendMethod!=null)harmony.Unpatch(sendMethod,HarmonyPatchType.All,harmony.Id);foreach(var m in requests.Keys.Concat(responses.Keys))harmony.Unpatch(m,HarmonyPatchType.All,harmony.Id);}
   sendMethod=null;sendRequests.Clear();requests.Clear();responses.Clear();cachedTaps=emptyStrings;harmony=null;
  }
  private static void DrainQueue(){
   while(System.Threading.Volatile.Read(ref queuedCount)>0){EvidenceEvent item;lock(queue){if(queue.Count==0){System.Threading.Volatile.Write(ref queuedCount,0);break;}item=queue.Peek();}Write(Path.Combine(eventsDir,item.AtUtcTicks+"-"+item.Sequence+".json"),item);lock(queue){if(queue.Count>0){queue.Dequeue();System.Threading.Interlocked.Decrement(ref queuedCount);}}}
  }
  internal static void Stop(){CollectionProgressNative.StopHazardTrace();UnpatchHooks();readTypes.Clear();cachedRequestSeq=-1;cachedRequest=null;lastEventFrameSource=null;lastEventFrameHeader=null;
   // A retired assembly can be resumed in the same game. Its old configuration
   // is not evidence that the Harmony subscriptions still exist.
   config=null;last="";lastConfigBytes=null;configHash=emptyConfigHash;error="";frame=null;servedRequest="";
   lock(queue){inFlight.Clear();queue.Clear();System.Threading.Volatile.Write(ref totalInFlight,0);System.Threading.Volatile.Write(ref queuedCount,0);handoffQuiet.Reset();}
  }
  private static string JsonString(string text){
   var sb=new StringBuilder(text.Length+2);
   sb.Append('"');
   for(int i=0;i<text.Length;i++){
    char c=text[i];
    switch(c){
     case '"':sb.Append("\\\"");break;
     case '\\':sb.Append("\\\\");break;
     case '\b':sb.Append("\\b");break;
     case '\f':sb.Append("\\f");break;
     case '\n':sb.Append("\\n");break;
     case '\r':sb.Append("\\r");break;
     case '\t':sb.Append("\\t");break;
     default:
      if(c<0x20)sb.Append("\\u").Append(((int)c).ToString("x4"));
      else sb.Append(c);
      break;
    }
   }
   sb.Append('"');
   return sb.ToString();
  }
  private static string Scalar(object value){
   if(value==null)return "null";
   var msg=value as IMessage;if(msg!=null)return JsonFormatter.Default.Format(msg);
   if(value is DateTime)return ((DateTime)value).Ticks.ToString(System.Globalization.CultureInfo.InvariantCulture);
   if(!Bridge.LegacyObservation){
    if(value is bool)return (bool)value?"true":"false";
    if(value is int)return ((int)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    if(value is long)return ((long)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    var text=value as string;if(text!=null)return JsonString(text);
    if(value is double){var d=(double)value;if(!double.IsNaN(d)&&!double.IsInfinity(d))return d.ToString("R",System.Globalization.CultureInfo.InvariantCulture);}
    if(value is float){var fl=(float)value;if(!float.IsNaN(fl)&&!float.IsInfinity(fl))return fl.ToString("R",System.Globalization.CultureInfo.InvariantCulture);}
    if(value is uint)return ((uint)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    if(value is ulong)return ((ulong)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    if(value is short)return ((short)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    if(value is ushort)return ((ushort)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    if(value is byte)return ((byte)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    if(value is sbyte)return ((sbyte)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    if(value is decimal)return ((decimal)value).ToString(System.Globalization.CultureInfo.InvariantCulture);
    var enumType=value.GetType();
    if(enumType.IsEnum)return JsonString(value.ToString());
   }
   var items=value as IEnumerable;
   if(items!=null&&!(value is string)){
    var sb=new StringBuilder("[");int count=0;
    foreach(var item in items){if(count==300)break;if(count>0)sb.Append(',');sb.Append(Scalar(item));count++;}
    sb.Append(']');return sb.ToString();
   }
   if(value.GetType().IsEnum)value=value.ToString();
   using(var ms=new MemoryStream()){(Bridge.LegacyObservation?new DataContractJsonSerializer(value.GetType()):Serializer(value.GetType())).WriteObject(ms,value);return Encoding.UTF8.GetString(ms.ToArray());}
  }
  private static object Member(object instance,Type type,string name,bool isStatic=false){
   name=Aliases.Current(name);
   if(name.EndsWith("()",StringComparison.Ordinal)){
    bool clock=name=="UnixTimeStamp()"&&type.FullName=="gamfs.Thread.TimerManager";
    bool resetClock=type.FullName=="gamfs.Thread.TimerManager"&&resetClockMethods.Contains(name);
    bool instanceId=name=="GetInstanceID()"&&instance is UnityEngine.Object;
    bool monsterPredicate=typeof(FieldMonsterController).IsAssignableFrom(type)&&name=="IsAliveWithRespawnCheck()";
    bool fieldPredicate=type==typeof(GameFieldManager)&&name=="CanSpawnAnyObject()";
    bool packPredicate=type==typeof(PackManager)&&(name=="IsNoneFieldPack()"||name=="HasNotCheckedDispatchObject()");
    bool movementSpeed=type==typeof(TalentSkillManager)&&name=="GetTalentMoveSpeedUpValue()";
    bool buttonOnOff=type==typeof(ButtonOnOffComponent)&&name=="IsOn()";
    if(isStatic||!(monsterPredicate||fieldPredicate||packPredicate||movementSpeed||buttonOnOff||instanceId||clock||resetClock||name=="IsCanSettlement()"||name=="IsDisable()"||name=="IsUnlocked()"||name=="IsCanOverwhelm()"||name=="HasCanOverwhelmMonster()"||name=="IsOverwhelmActive()"))throw new InvalidOperationException("Only vetted read-only predicates allowed");
    var method=metadata.Method(type,name.Substring(0,name.Length-2),isStatic);
    if(method==null||method.ReturnType!=(movementSpeed?typeof(double):instanceId?typeof(int):clock?typeof(long):resetClock?typeof(DateTime):typeof(bool)))throw new MissingMemberException(name);return method.Invoke(instance,null);
   }
   return metadata.Read(instance,type,name,isStatic);
  }
  private static Value[] Values(object item,string[] paths,string[][] preSplit=null){
   var output=new Value[paths.Length];
   for(int i=0;i<paths.Length;i++){
    var path=paths[i];
    var result=new Value{Path=path};
    try{
     object value=item;
     var parts=preSplit!=null?preSplit[i]:(path=="$self"?emptyStrings:path.Split('.'));
     for(int j=0;j<parts.Length;j++){if(value==null)break;value=Member(value,value.GetType(),parts[j]);}
     result.Json=Scalar(value);
    }catch(Exception e){result.Error=e.GetBaseException().Message;}
    output[i]=result;
   }
   return output;
  }
  private static Value[] ReadValues(object value,ReadRule rule){
   if(string.IsNullOrEmpty(rule.CollectionPath))return Values(value,rule.Paths);
   var baseValues=Values(value,rule.Paths);
   var result=new Value[baseValues.Length+1];
   Array.Copy(baseValues,result,baseValues.Length);
   var projected=new Value{Path="$items"};
   try{projected.Json=ObservationProjection.Capture(value,rule.CollectionPath,rule.ItemPaths,rule.MaxItems,(obj,name)=>Member(obj,obj.GetType(),name),Scalar);}
   catch(Exception e){projected.Error=e.GetBaseException().Message;}
   result[baseValues.Length]=projected;
   return result;
  }
  private static void WriteBytes(string file,byte[] bytes,bool durable=true){
   if(BD2.LocalIpc.RuntimeFiles.Write(file,bytes))return;
   var tmp=file+"."+Guid.NewGuid().ToString("N")+".tmp";
   try{using(var f=File.Create(tmp)){f.Write(bytes,0,bytes.Length);f.Flush(durable);}if(File.Exists(file))File.Replace(tmp,file,null);else File.Move(tmp,file);}finally{if(File.Exists(tmp))File.Delete(tmp);}
  }
  private static void Write(string file,object value,bool durable=true){var serializer=Serializer(value.GetType());byte[] bytes;using(var memory=new MemoryStream()){serializer.WriteObject(memory,value);bytes=memory.ToArray();}WriteBytes(file,bytes,durable);}
  // Replace top-level `"Frame":null` in serialized EvidenceState with already-serialized
  // Splice pre-serialized Frame bytes into the top-level `"Frame":null` slot to
  // avoid serializing the large Frame graph twice per tick.
  internal static byte[] SpliceFrame(byte[] stateBytes,byte[] frameBytes){return ObservationProjection.SpliceFrame(stateBytes,frameBytes);}
  private static void Configure(string text){
   EvidenceConfig next;using(var ms=new MemoryStream(Encoding.UTF8.GetBytes(text)))next=(EvidenceConfig)Serializer(typeof(EvidenceConfig)).ReadObject(ms);
   var game=typeof(UIBase).Assembly;if(next.Mvid!=game.ManifestModule.ModuleVersionId.ToString())throw new InvalidOperationException("Evidence client MVID mismatch");
   if(next.Taps.Select(r=>r.Role).Distinct().Count()!=next.Taps.Length)throw new InvalidOperationException("Duplicate evidence role");
   MethodBase resolvedSend=null;
   if(next.SendToken!=0){
    resolvedSend=game.ManifestModule.ResolveMethod(next.SendToken);
    var sendParams=resolvedSend.GetParameters();
    if(resolvedSend.IsStatic||resolvedSend.DeclaringType==null||resolvedSend.DeclaringType.FullName!="BDNetwork.NetworkManager"||resolvedSend.Name!="Send"||sendParams.Length==0||sendParams[0].ParameterType!=typeof(IMessage))
     throw new InvalidOperationException("Unsupported send method shape");
   }
   var plannedSend=new Dictionary<Type,TapRule>();
   var planned=new List<Tuple<CompiledTap,MethodBase,MethodInfo>>();
   foreach(var r in next.Taps){
    MethodBase req=null;
    if(!string.IsNullOrEmpty(r.RequestType)){
     if(resolvedSend==null)throw new InvalidOperationException("Missing send token: "+r.Role);
     var reqType=game.GetType(r.RequestType,true);
     if(!typeof(IMessage).IsAssignableFrom(reqType))throw new InvalidOperationException("Invalid request DTO: "+r.Role);
     if(plannedSend.ContainsKey(reqType))throw new InvalidOperationException("Duplicate request DTO: "+r.RequestType);
     plannedSend.Add(reqType,r);
    }else{
     req=game.ManifestModule.ResolveMethod(r.RequestToken);
    }
    var respType=game.GetType(r.ResponseType,true);
    if(!typeof(IMessage).IsAssignableFrom(respType))throw new InvalidOperationException("Invalid DTO");
    var parserProp=respType.GetProperty("Parser");
    object parser=parserProp==null?null:parserProp.GetValue(null,null);
    MethodInfo parseFrom=parser==null?null:parser.GetType().GetMethod("ParseFrom",new[]{typeof(byte[])});
    var splitPaths=new string[r.Paths.Length][];
    for(int pi=0;pi<r.Paths.Length;pi++)splitPaths[pi]=r.Paths[pi]=="$self"?emptyStrings:r.Paths[pi].Split('.');
    var compiled=new CompiledTap{Rule=r,Parser=parser,ParseFrom=parseFrom,ParsedPaths=splitPaths};
    foreach(int token in r.ResponseTokens??new[]{r.ResponseToken}){var resp=(MethodInfo)game.ManifestModule.ResolveMethod(token);
    var pars=resp.GetParameters();if(resp.ReturnType!=typeof(bool)||pars.Length!=3||pars[0].ParameterType!=typeof(byte[])||pars[1].ParameterType!=typeof(int)||pars[2].ParameterType!=typeof(int))throw new InvalidOperationException("Unsupported response shape: "+r.Role);
    planned.Add(Tuple.Create(compiled,req,resp));}
   }
   string nextHash=HashConfig(text);
   DrainQueue();
   UnpatchHooks();
   lock(queue){inFlight.Clear();System.Threading.Volatile.Write(ref totalInFlight,0);handoffQuiet.Reset();}
   harmony=new Harmony("bd2.daily.live.evidence.v1");
   if(plannedSend.Count>0){
    foreach(var pair in plannedSend)sendRequests.Add(pair.Key,pair.Value);
    sendMethod=resolvedSend;
    harmony.Patch(sendMethod,prefix:new HarmonyMethod(typeof(Evidence).GetMethod("BeforeSend",BindingFlags.NonPublic|BindingFlags.Static)));
   }
   foreach(var pair in planned){
    if(pair.Item2!=null){
     if(!requests.ContainsKey(pair.Item2)){
      requests.Add(pair.Item2,pair.Item1.Rule);
      harmony.Patch(pair.Item2,prefix:new HarmonyMethod(typeof(Evidence).GetMethod("Before",BindingFlags.NonPublic|BindingFlags.Static)));
     }else if(requests[pair.Item2].Role!=pair.Item1.Rule.Role)throw new InvalidOperationException("Request has conflicting roles");
    }
    responses.Add(pair.Item3,pair.Item1);
    harmony.Patch(pair.Item3,postfix:new HarmonyMethod(typeof(Evidence).GetMethod("After",BindingFlags.NonPublic|BindingFlags.Static)));
   }
   cachedTaps=requests.Values.Concat(sendMethod!=null?(IEnumerable<TapRule>)sendRequests.Values:new TapRule[0]).Select(r=>r.Role).Intersect(responses.Values.Select(c=>c.Rule.Role)).Distinct().ToArray();
   Aliases=new EvidenceAliases(next.Aliases??new ClientAlias[0]);config=next;last=text;configHash=nextHash;error="";
  }
  private static void RecordRequest(TapRule rule,string traceName){
   bool tracing=BD2.LocalIpc.LoadingTrace.Enabled;
   long trace=tracing?BD2.LocalIpc.LoadingTrace.Begin(traceName):0;
   try{
    lock(queue){handoffQuiet.Reset();int n;inFlight.TryGetValue(rule.Role,out n);inFlight[rule.Role]=n+1;System.Threading.Interlocked.Increment(ref totalInFlight);queue.Enqueue(new EvidenceEvent{AtUtcTicks=DateTime.UtcNow.Ticks,Role=rule.Role,Kind="request",Frame=EventHeader(frame),Sequence=++seq});System.Threading.Interlocked.Increment(ref queuedCount);}
   }catch{}finally{if(tracing)BD2.LocalIpc.LoadingTrace.End(traceName,trace);}
  }
  private static void BeforeSend(IMessage __0){
   if(Bridge.IsDormant||__0==null)return;
   TapRule rule;
   if(!sendRequests.TryGetValue(__0.GetType(),out rule))return;
   RecordRequest(rule,BD2.LocalIpc.LoadingTrace.Enabled?"evidence.request."+rule.Role:null);
  }
  private static void Before(MethodBase __originalMethod){
   if(Bridge.IsDormant)return;
   TapRule rule;if(!requests.TryGetValue(__originalMethod,out rule))return;
   RecordRequest(rule,BD2.LocalIpc.LoadingTrace.Enabled?"evidence.request."+__originalMethod.MetadataToken:null);
  }
  private static void After(MethodBase __originalMethod,byte[] __0,int __2,bool __result){
   if(Bridge.IsDormant&&System.Threading.Volatile.Read(ref totalInFlight)==0)return;
   bool tracing=BD2.LocalIpc.LoadingTrace.Enabled;
   string traceName=tracing?"evidence.response."+__originalMethod.MetadataToken:null;
   long trace=tracing?BD2.LocalIpc.LoadingTrace.Begin(traceName):0;
   try{CompiledTap compiled;if(!responses.TryGetValue(__originalMethod,out compiled))return;
    var rule=compiled.Rule;
    var e=new EvidenceEvent{AtUtcTicks=DateTime.UtcNow.Ticks,Role=rule.Role,Kind="response",ErrorCode=__2,Accepted=__result,Sequence=++seq};
    try{if(__0!=null&&compiled.Parser!=null&&compiled.ParseFrom!=null){e.Values=Values(compiled.ParseFrom.Invoke(compiled.Parser,new object[]{__0}),rule.Paths,compiled.ParsedPaths);}}catch(Exception ex){e.Error=ex.GetBaseException().Message;}
    lock(queue){handoffQuiet.Reset();e.Frame=EventHeader(frame);int n;inFlight.TryGetValue(rule.Role,out n);if(n>0){inFlight[rule.Role]=n-1;System.Threading.Interlocked.Decrement(ref totalInFlight);}queue.Enqueue(e);System.Threading.Interlocked.Increment(ref queuedCount);}
   }catch{}finally{if(tracing)BD2.LocalIpc.LoadingTrace.End(traceName,trace);}
  }
  internal static void Tick(Frame current,byte[] frameBytes=null){
   frame=current;
   try{
    var bytes=BD2.LocalIpc.RuntimeFiles.Read(configPath);if(bytes!=null&&(config==null||!SameBytes(bytes,lastConfigBytes))&&!Waiting){string text=Encoding.UTF8.GetString(bytes);if(config==null||text!=last){Configure(text);lastConfigBytes=bytes;}}
    var state=new EvidenceState{AtUtcTicks=DateTime.UtcNow.Ticks,Frame=frameBytes==null?current:null,Config=configHash};
    var request=Request();state.ObservationRequest=request==null?"":request.Id;List<string> costs=null;
    if(config!=null){
     state.Taps=cachedTaps;List<Reading> readings=null;
     var nowTicks=DateTime.UtcNow.Ticks;
     if(LivePolicy.GameplayReady(current)&&(Bridge.LegacyObservation||(request!=null&&request.ExpiresUtcTicks>=nowTicks))){
      var rules=config.Reads;
      for(int ri=0;ri<rules.Length;ri++){
       var r=rules[ri];
       if(!Bridge.LegacyObservation){
        bool matched=false;
        var prefixes=request.Prefixes;
        for(int pi=0;pi<prefixes.Length;pi++){var prefix=prefixes[pi];if(prefix=="*"||r.Id==prefix||r.Id.StartsWith(prefix+".",StringComparison.Ordinal)){matched=true;break;}}
        if(!matched)continue;
       }
       if(readings==null)readings=new List<Reading>(8);
       if(costs==null)costs=new List<string>(8);
       long t0=Stopwatch.GetTimestamp();
       try{
        if(r.Id=="lastnight.configuration"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(LastNightNative.Capture())}}});}
        else if(r.Id=="field.pots"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(FieldPotNative.Capture())}}});}
        else if(r.Id=="golden.presets"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(GoldenPresetNative.Capture())}}});}
        else if(r.Id=="trade.boxes"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(TradeBoxesNative.Capture())}}});}
        else if(r.Id=="equipment.craft_recipes"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(EquipmentToolsNative.CraftRecipes())}}});}
        else if(r.Id=="mainline.pack_access"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.EventPackAccess())}}});}
        else if(r.Id=="event.preset"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(EventPresetNative.Capture())}}});}
        else if(r.Id=="salvation.native"||r.Id=="event.native"){object data=r.Id=="salvation.native"?(object)NativeDailyBattles.Salvation():NativeDailyBattles.Event();readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(data)}}});}
        else if(r.Id=="mainline.talent_training"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(BargainTrainingNative.Capture(true))}}});}
        else if(r.Id=="mainline.bargain_training"||r.Id=="trade.bargain_training"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(BargainTrainingNative.Capture())}}});}
        else if(r.Id=="mainline.research"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(TalentSafetyNative.Research())}}});}
        else if(r.Id=="mirror.period"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(RewardNative.MirrorPeriod())}}});}
        else if(r.Id=="mirror.background"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(NativeDailyBattles.MirrorBackground())}}});}
        else if(r.Id=="settlement.native"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(DailySettlementNative.Capture())}}});}
        else if(r.Id=="weekly_npc.native"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(WeeklyNpcNative.Capture())}}});}
        else if(r.Id=="mainline.steal_npcs"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.StealNpcs())}}});}
        else if(r.Id=="friendship.native"||r.Id=="monster.schedules"){object data=r.Id=="friendship.native"?(object)FriendshipNative.Capture():FriendshipNative.MonsterSeasons();readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(data)}}});}
        else if(r.Id=="weekly.sichuan"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(MiniGamesNative.Sichuan())}}});}
        else if(r.Id=="mainline.talent_limits"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.TalentLimits())}}});}
        else if(r.Id=="mainline.talent_rows"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.TalentRows())}}});}
        else if(r.Id=="mainline.quickbar"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(FieldQuickbarNative.Capture())}}});}
        else if(r.Id=="route.hazards"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.Hazards(true))}}});}
        else if(r.Id=="route.context"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.Context())}}});}
        else if(r.Id=="route.gates"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.GateContacts())}}});}
        else if(r.Id=="route.exploration"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.Probe(current))}}});}
        else if(r.Id=="route.quick"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(QuickTravelNative.Capture())}}});}
        else if(r.Id=="mainline.travel"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.Travel(current))}}});}
        else if(r.Id=="mainline.network"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(CollectionProgressNative.Capture())}}});}
        else if(r.Id=="tactics.lobby"||r.Id=="tactics.battle"){object value=PluginHost.Capture(r.Id);readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(value)}}});}
        else if(r.Id=="event.lobby"||r.Id=="event.battle"||r.Id=="event.bench"){object value=r.Id=="event.lobby"?(object)EventObservation.Lobby():PluginHost.Capture(r.Id);readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(value)}}});}
        else if(r.Id=="minigames.quiz"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(MiniGamesNative.Capture())}}});}
        else if(r.Id=="pass.definition"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(RewardNative.CapturePass())}}});}
        else if(r.Id=="rewards.native"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(RewardNative.Capture())}}});}
        else if(r.Id=="voting.native"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(VotingNative.Capture())}}});}
        else if(r.Id=="trade.navigation"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(TradeObservation.Navigation())}}});}
        else if(r.Id=="trade.native"){readings.Add(new Reading{Id=r.Id,Values=new[]{new Value{Path="$self",Json=Scalar(TradeObservation.Capture())}}});}
        else{
         Type type;if(!readTypes.TryGetValue(r.Type,out type)){type=typeof(UIBase).Assembly.GetType(r.Type,true);readTypes[r.Type]=type;}
         if(!string.IsNullOrEmpty(r.StaticMember)){var value=Member(null,type,r.StaticMember,true);readings.Add(new Reading{Id=r.Id,Values=ReadValues(value,r)});}
         else foreach(var value in (Bridge.LegacyObservation?UnityEngine.Object.FindObjectsOfType(type):Bridge.Find(type))){var component=value as UnityEngine.Component;if(component!=null&&component.gameObject.activeInHierarchy)readings.Add(new Reading{Id=r.Id,InstanceId=component.GetInstanceID(),Values=ReadValues(value,r)});}
        }
       }catch(Exception e){readings.Add(new Reading{Id=r.Id,Error=e.GetBaseException().Message});}
       costs.Add(r.Id+"="+((Stopwatch.GetTimestamp()-t0)*MsPerTick).ToString("F2",System.Globalization.CultureInfo.InvariantCulture));
      }
     }
     state.Readings=readings==null?emptyReadings:readings.ToArray();
    }
    DrainQueue();
    Costs=costs==null?emptyStrings:costs.ToArray();state.Error="";
    if(frameBytes!=null){
     byte[] stateBytes;using(var ms=new MemoryStream()){Serializer(typeof(EvidenceState)).WriteObject(ms,state);stateBytes=ms.ToArray();}
     var spliced=SpliceFrame(stateBytes,frameBytes);
     if(spliced!=null)WriteBytes(evidencePath,spliced,false);
     else{state.Frame=current;Write(evidencePath,state,false);}
    }else Write(evidencePath,state,false);
    servedRequest=state.ObservationRequest;error="";
   }catch(Exception e){error=e.GetBaseException().ToString();Write(evidencePath,new EvidenceState{AtUtcTicks=DateTime.UtcNow.Ticks,Frame=current,Error=error});}
  }
 }
}
