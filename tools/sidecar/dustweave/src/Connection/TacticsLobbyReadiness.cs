using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Reflection.Emit;
using System.Runtime.CompilerServices;
using HarmonyLib;
using Proto.Net;
using Proto.Design.common;
namespace BD2Daily.Live {
 // UIBase enables input before TacticsBingoInfo has refreshed the board. Observe
 // native initialization; never replace its callback, swallow its exception or
 // issue another request. Both the host and extensions use Bridge.InputReady.
 internal static class TacticsLobbyReadiness {
  const BindingFlags Fields=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
  sealed class State {public State(){} internal bool Begun,Complete,Closing,Failed;}
  static ConditionalWeakTable<TarosTacticsBingoUI,State> states=new ConditionalWeakTable<TarosTacticsBingoUI,State>();
  static Harmony hooks;
  static MethodInfo init,callback,close,scheduleGetter,networkGetter,requesting,batchCount;
  static FieldInfo boundSchedule,itemTable;
  static string bindingError="";
  static readonly Dictionary<short,OpCode> codes=typeof(OpCodes).GetFields(BindingFlags.Public|BindingFlags.Static)
   .Where(f=>f.FieldType==typeof(OpCode)).Select(f=>(OpCode)f.GetValue(null)).ToDictionary(c=>c.Value);
  // Resolve native roles from Init's calls, not obfuscated names or an MVID.
  internal static IEnumerable<MethodInfo> Methods(MethodInfo method, bool delegates=false){
   var body=method.GetMethodBody();if(body==null)yield break;
   var il=body.GetILAsByteArray();int at=0;
   while(at<il.Length){
    short value=il[at++];if(value==0xfe)value=(short)(0xfe00|il[at++]);
    var code=codes[value];int size;
    switch(code.OperandType){
     case OperandType.InlineNone:size=0;break;
     case OperandType.ShortInlineBrTarget:case OperandType.ShortInlineI:case OperandType.ShortInlineVar:size=1;break;
     case OperandType.InlineVar:size=2;break;
     case OperandType.InlineI8:case OperandType.InlineR:size=8;break;
     case OperandType.InlineSwitch:size=4+4*BitConverter.ToInt32(il,at);break;
     default:size=4;break;
    }
    if(code.OperandType==OperandType.InlineMethod && (delegates?code==OpCodes.Ldftn:code==OpCodes.Call||code==OpCodes.Callvirt)){
     var found=method.Module.ResolveMethod(BitConverter.ToInt32(il,at)) as MethodInfo;
     if(found!=null)yield return found;
    }
    at+=size;
   }
  }
  internal static void Start(){
   if(hooks!=null)return;
   try{
    init=typeof(TarosTacticsBingoUI).GetMethod("Init",new[]{typeof(bool)});
    close=typeof(TarosTacticsBingoUI).GetMethod("CloseBingoUI",new[]{typeof(bool)});
    callback=Methods(init,true).Single(m=>m.DeclaringType==typeof(TarosTacticsBingoUI)&&m.ReturnType==typeof(void)&&m.GetParameters().Length==0);
    scheduleGetter=Methods(init).Single(m=>m.IsStatic&&m.ReturnType==typeof(EventScheduleDBInfo)&&m.GetParameters().Length==0);
    var request=Methods(init).Single(m=>m.IsStatic&&m.ReturnType==typeof(void)&&m.GetParameters().Select(p=>p.ParameterType).SequenceEqual(new[]{typeof(int),typeof(Action)}));
    networkGetter=Methods(request).Single(m=>m.IsStatic&&m.ReturnType==typeof(BDNetwork.NetworkManager)&&m.GetParameters().Length==0);
    // The stable getter methods remain named, while the corresponding
    // property metadata is renamed in this client.
    requesting=typeof(BDNetwork.NetworkManager).GetMethod("get_IsRequesting",Fields,null,Type.EmptyTypes,null);
    batchCount=typeof(BDNetwork.NetworkManager).GetMethod("get_BatchCount",Fields,null,Type.EmptyTypes,null);
    if(requesting==null||requesting.ReturnType!=typeof(bool)||batchCount==null||batchCount.ReturnType!=typeof(int))
     throw new InvalidOperationException("Tactics lobby native network readiness is unavailable");
    boundSchedule=typeof(TarosTacticsBingoUI).GetFields(Fields).Single(f=>f.FieldType==typeof(EventScheduleDBInfo));
    itemTable=typeof(TacticsBingoGridItem).GetFields(Fields).Single(f=>f.FieldType==typeof(TacticsBingoTable));
    hooks=new Harmony("dustweave.tactics.lobby-readiness.v1");
    hooks.Patch(init,prefix:new HarmonyMethod(typeof(TacticsLobbyReadiness),"Begin"));
    hooks.Patch(callback,finalizer:new HarmonyMethod(typeof(TacticsLobbyReadiness),"Initialized"));
    hooks.Patch(close,prefix:new HarmonyMethod(typeof(TacticsLobbyReadiness),"Closing"));
    bindingError="";
   }catch(Exception e){Stop();bindingError=e.GetBaseException().Message;}
  }
  internal static void Stop(){
   if(hooks!=null)foreach(var method in new[]{init,callback,close})if(method!=null)hooks.Unpatch(method,HarmonyPatchType.All,hooks.Id);
   hooks=null;states=new ConditionalWeakTable<TarosTacticsBingoUI,State>();
  }
  static void Begin(TarosTacticsBingoUI __instance){
   states.Remove(__instance);states.Add(__instance,new State{Begun=true});
  }
  static void Initialized(TarosTacticsBingoUI __instance,Exception __exception){
   var state=states.GetOrCreateValue(__instance);state.Complete=__exception==null;state.Failed=__exception!=null;
  }
  static void Closing(TarosTacticsBingoUI __instance){states.GetOrCreateValue(__instance).Closing=true;}
  internal static string Status(TarosTacticsBingoUI ui){
   if(hooks==null)return "tactics_lobby_binding_unavailable"+(bindingError.Length==0?"":": "+bindingError);
   try{
    if(ui==null||!ui.gameObject.activeInHierarchy)return "tactics_lobby_absent";
    var state=states.GetOrCreateValue(ui);
    if(state.Closing)return "tactics_lobby_leaving";
    if(state.Failed)return "tactics_lobby_refresh_failed";
    if(state.Begun&&!state.Complete)return "tactics_lobby_initializing";
    // On attach/reconnect a lobby may already be open. Adopt authoritative
    // bound data once native networking is idle, without requiring a locally
    // recorded entry or replaying Init. This also covers attach mid-request.
    var network=networkGetter.Invoke(null,null) as BDNetwork.NetworkManager;
    if(network==null||(bool)requesting.Invoke(network,null)||(int)batchCount.Invoke(network,null)!=0)return "tactics_lobby_network_pending";
    var current=scheduleGetter.Invoke(null,null) as EventScheduleDBInfo;
    var bound=boundSchedule.GetValue(ui) as EventScheduleDBInfo;
    if(current==null||bound==null||current.Id<=0||current.Id!=bound.Id)return "tactics_lobby_schedule_pending";
    var items=ui.GetComponentsInChildren<TacticsBingoGridItem>(false).Where(i=>i.gameObject.activeInHierarchy).ToArray();
    if(items.Length==0||items.Any(i=>itemTable.GetValue(i)==null))return "tactics_lobby_board_pending";
    return "tactics_lobby_ready";
   }catch(Exception){return "tactics_lobby_observation_pending";}
  }
  internal static bool Ready(UIBase ui){var lobby=ui as TarosTacticsBingoUI;return lobby==null||Status(lobby)=="tactics_lobby_ready";}
 }
}
