using System;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using System.Collections.Generic;
using UnityEngine;
using gamfs;
namespace BD2Daily.Live {
 [DataContract] internal sealed class QuickTravelTarget {
  [DataMember] public int Npc,Map;
  [DataMember] public string Name="";
  [DataMember] public float X,Y,Z;
  [DataMember] public bool AtTarget;
 }
 [DataContract] internal sealed class QuickTravelState {
  [DataMember] public int Pack,Map,Npc;
  [DataMember] public string State="idle",Error="";
  [DataMember] public QuickTravelTarget[] Targets=new QuickTravelTarget[0];
 }
 // MiniMapAutoMoveItem's NPC/QuikAutoMove==1 path, not quest auto-walking.
 // Only native quick-list entries are eligible; no arbitrary coordinates or maps.
 internal static class QuickTravelNative {
  const BindingFlags Members=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
  static Type objectType;
  static int npcTypeValue;
  static FieldInfo itemId,itemType,objRootField,objEnableField,goNormalField;
  static MethodInfo destination,nearby;
  static int cachedPackId=int.MinValue;
  static HashSet<int> cachedQuickNpcs;
  static readonly List<MiniMapAutoMoveQuickListButton> buttonBuffer=new List<MiniMapAutoMoveQuickListButton>(4);
  static readonly List<MiniMapAutoMoveItem> itemBuffer=new List<MiniMapAutoMoveItem>(32);
  static void Resolve(){
   if(nearby!=null)return;
   objectType=typeof(GameFieldManager).GetMethod("MoveAutoMoveTarget").GetParameters()[1].ParameterType;
   npcTypeValue=Convert.ToInt32(Enum.Parse(objectType,"NPC"));
   itemId=typeof(MiniMapAutoMoveItem).GetFields(Members).Single(x=>x.FieldType==typeof(int));
   itemType=typeof(MiniMapAutoMoveItem).GetFields(Members).Single(x=>x.FieldType==objectType);
   objRootField=typeof(MiniMapAutoMoveQuickListButton).GetField("_objRoot",Members);
   objEnableField=typeof(MiniMapAutoMoveQuickListButton).GetField("_objEnable",Members);
   goNormalField=typeof(MiniMapAutoMoveItem).GetField("_goNormal",Members);
   destination=Find(typeof(int),typeof(int).MakeByRefType(),typeof(Vector3).MakeByRefType());
   nearby=Find(typeof(int),typeof(float));
  }
  static string state="idle";static int requestedNpc;static long generation;
  static MethodInfo Find(params Type[] parameters){return typeof(GameFieldManager).GetMethods(Members).Single(m=>m.ReturnType==typeof(bool)&&m.GetParameters().Select(p=>p.ParameterType).SequenceEqual(parameters));}
  static HashSet<int> QuickNpcs(int packId){
   if(cachedQuickNpcs!=null&&cachedPackId==packId)return cachedQuickNpcs;
   var raw=Singleton<RawDataManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
   var table=raw.GetMapUIObjectDTOs(packId);
   var set=new HashSet<int>();
   foreach(var t in table)if(t.Type==npcTypeValue&&t.QuikAutoMove==1)set.Add(t.Id);
   cachedPackId=packId;cachedQuickNpcs=set;return set;
  }
  internal static QuickTravelState Capture(){
   var result=new QuickTravelState{State=state,Npc=requestedNpc};
   try {
    // An optional shortcut changing in a later client must not break ordinary
    // field observations through a failed static type initializer.
    Resolve();
    var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var map=field.ὮὬὬὮὠὮὪὠὧὩὪ;
    if(map==null)return result;result.Pack=map.PackId;result.Map=map.Id;
    var ui=Bridge.Find(typeof(GameFieldDefaultUI)).Cast<GameFieldDefaultUI>().SingleOrDefault();
    if(ui==null)return result;
    buttonBuffer.Clear();
    ui.GetComponentsInChildren<MiniMapAutoMoveQuickListButton>(true,buttonBuffer);
    if(buttonBuffer.Count>1)throw new InvalidOperationException("Multiple quick travel buttons");
    var button=buttonBuffer.Count==1?buttonBuffer[0]:null;
    buttonBuffer.Clear();
    if(button==null||!((GameObject)objRootField.GetValue(button)).activeInHierarchy||!((GameObject)objEnableField.GetValue(button)).activeSelf)return result;
    var quickNpcs=QuickNpcs(map.PackId);
    var targets=new List<QuickTravelTarget>();
    var seen=new HashSet<int>();
    var destArgs=new object[3];
    var nearArgs=new object[]{0,3f};
    itemBuffer.Clear();
    ui.GetComponentsInChildren<MiniMapAutoMoveItem>(true,itemBuffer);
    for(int i=0;i<itemBuffer.Count;i++){
     var item=itemBuffer[i];
     if(!item.gameObject.activeSelf||Convert.ToInt32(itemType.GetValue(item))!=npcTypeValue)continue;
     int npc=(int)itemId.GetValue(item);
     if(!quickNpcs.Contains(npc)||!seen.Add(npc))continue;
     destArgs[0]=npc;destArgs[1]=0;destArgs[2]=Vector3.zero;
     if(!(bool)destination.Invoke(field,destArgs))continue;
     var position=(Vector3)destArgs[2];int mapId=(int)destArgs[1];
     // Follow the game's own expanded interaction-area check: nearby quick travel
     // is a no-op, even when the normal interaction indicator is not lit yet.
     nearArgs[0]=npc;
     bool atTarget=mapId==map.Id&&(bool)nearby.Invoke(field,nearArgs);
     var title=((GameObject)goNormalField.GetValue(item)).GetComponentInChildren<TMPro.TMP_Text>(true);
     targets.Add(new QuickTravelTarget{Npc=npc,Map=mapId,Name=title==null?"":title.text,X=position.x,Y=position.y,Z=position.z,AtTarget=atTarget});
    }
    itemBuffer.Clear();
    result.Targets=targets.ToArray();
   }catch(Exception error){buttonBuffer.Clear();itemBuffer.Clear();result.Error=error.GetType().Name+": "+error.Message;}
   return result;
  }
  internal static string Preflight(Command command){
   var snapshot=Capture();
   return snapshot.Targets.Any(x=>x.Npc==command.Value&&x.Map==command.Items[0]&&!x.AtTarget)?"":"quick_travel_unavailable";
  }
  internal static void Execute(Command command){
   var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;
   Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);
   Bridge.Find(typeof(GameFieldDefaultUI)).Cast<GameFieldDefaultUI>().Single().SetActiveAutoMoveList(false);
   requestedNpc=command.Value;state="moving";long current=++generation;
   field.MoveMapNpcPosition(command.Value,()=>{if(current==generation)state="arrived";});
  }
 }
}
