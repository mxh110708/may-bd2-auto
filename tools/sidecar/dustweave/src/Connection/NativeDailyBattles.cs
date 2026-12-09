using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using UnityEngine;
using UnityEngine.UI;
using gamfs;
using TheraBytes.BetterUi.gamfs;
namespace BD2Daily.Live {
 [DataContract] internal sealed class BackgroundBattleModeState {
  [DataMember] public string Mode="";
  [DataMember] public bool HasContext,IsRunning,HasServerStatus,HasUnconfirmedResult;
  [DataMember] public string ProcessState="Stopped",StateType="BbstNone";
  [DataMember] public int TotalBattleCount,CompletedBattleCount,WinCount,LoseCount,StartVp,UpdatedVp,MedalCount;
 }
 [DataContract] internal sealed class MirrorBackgroundState {
  [DataMember] public bool Ready,HasContext,IsRunning,HasServerStatus,HasUnconfirmedResult;
  [DataMember] public string ProcessState="Stopped",StateType="BbstNone";
  [DataMember] public int TotalBattleCount,CompletedBattleCount,WinCount,LoseCount,StartVp,UpdatedVp,MedalCount;
  [DataMember] public BackgroundBattleModeState[] Modes=new BackgroundBattleModeState[0];
  [DataMember] public bool AnyRunning,AnyUnconfirmed,CurrentPackRunning,CurrentPackUnconfirmed;
  [DataMember] public string CurrentPackMode="";
 }
 [DataContract] internal sealed class NativeEventState {
  [DataMember] public int Current,Total;
  [DataMember] public bool Battle,Result,Lost,Continuing;
  [DataMember] public string ExitField="";
 }
 [DataContract] internal sealed class SalvationState {
  [DataMember] public bool Ready,Idle,Unlocked,Season,Popup,FreeOnly;
  [DataMember] public int Level,Selected,Cost,Count,PopupLevel,PopupCost;
  [DataMember] public long Free,Paid,Stones,RemainingCost,Reward;
 }
 // Uses ordinary game menus. Scheduled Mirror batches may use explicitly authorized owned tickets.
 internal static class NativeDailyBattles {
  static void Require(bool ok,string why){if(!ok)throw new InvalidOperationException(why);}
  static object Get(object obj,string name){for(var t=obj.GetType();t!=null;t=t.BaseType){var f=t.GetField(name,BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly);if(f!=null)return f.GetValue(obj);}throw new MissingFieldException(obj.GetType().Name,name);}
  static bool Active(object obj,string field){var go=Get(obj,field) as GameObject;return go!=null&&go.activeInHierarchy;}
  static bool FreeOnly(object popup){var q=Get(popup,"_buttonFreeOnly");return (bool)q.GetType().GetProperty("IsEnable").GetValue(q,null);}
  internal static NativeEventState Event(){return Event(Bridge.Find(typeof(BattleResultUI)).Cast<BattleResultUI>().FirstOrDefault());}
  static NativeEventState Event(BattleResultUI result){
   var bpm=BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ;
   var tuple=ὥὬὢὮὫὯὥὨὬὣὤ.ὤὪὬὯὤὩὩὩὮὭὫ;
   bool eventBattle=bpm!=null&&bpm.IsEventBattleMode();
   bool lost=eventBattle&&result!=null&&Active(result,"_loseObject");
   bool continuing=eventBattle&&!lost&&ὥὬὢὮὫὯὥὨὬὣὤ.ὧὯὦὡὨὥὡὮὤὣὤ()&&!ὥὬὢὮὫὯὥὨὬὣὤ.ὫὯὣὮὠὭὥὠὯὯὠ();
   string exit=result==null?"":EventBattleResultRules.ExitField(eventBattle,continuing,name=>Active(result,name));
   return new NativeEventState{Current=tuple.Item1,Total=tuple.Item2,Battle=eventBattle,Result=exit.Length>0,Lost=lost,
    Continuing=continuing,ExitField=exit};
  }
  internal static bool EventExitReady(UIBase ui){
   var result=ui as BattleResultUI;if(result==null)return false;
   var state=Event(result);return state.Result&&!state.Continuing&&Active(result,state.ExitField);
  }
  internal static SalvationState Salvation(){
   var lobby=Bridge.Find(typeof(RogueLikeLobbyUI)).Cast<RogueLikeLobbyUI>().FirstOrDefault();
   var popup=Bridge.Find(typeof(RogueLikeSkipPopupUI)).Cast<RogueLikeSkipPopupUI>().FirstOrDefault();
   var currency=ὣὡὧὡὦὣὣὬὨὪὫ.ὬὯὧὣὪὢὡὬὬὯὦ;
   var s=new SalvationState{Ready=lobby!=null,Idle=ὠὦὯὪὦὠὩὦὫὫὡ.ὩὬὡὬὡὣὢὢὪὥὨ(),
    Unlocked=ὣὡὧὡὦὣὣὬὨὪὫ.ὦὤὡὧὯὠὬὬὦὣὭ(Proto.Net.Define_ContentOpenType.ContentUnlockEvilCastleRogueLike,1),
    Season=ὫὨὪὠὢὨὮὤὩὤὮ.ὤὪὦὠὡὠὠὣὮὡὮ.SeasonState(5)==Proto.Net.Define_ScheduleStateType.ScheduleSeason,
    Free=ὣὡὧὡὦὣὣὬὨὪὫ.ὧὮὢὬὢὬὠὥὡὡὬ(ὥὯὯὠὣὪὦὢὫὠὮ.RoguelikeTicketFree,0),Paid=ὣὡὧὡὦὣὣὬὨὪὫ.ὧὮὢὬὢὬὠὥὡὡὬ(ὥὯὯὠὣὪὦὢὫὠὮ.RoguelikeTicketPaid,0),Stones=ὣὡὧὡὦὣὣὬὨὪὫ.ὧὮὢὬὢὬὠὥὡὡὬ(ὥὯὯὠὣὪὦὢὫὠὮ.RoguelikeGrowthPoint,0),
    Level=ὠὦὯὪὦὠὩὦὫὫὡ.ὬὭὩὮὢὯὮὥὫὪὭ,Cost=ὢὭὠὯὨὭὪὡὣὪὧ.ὧὩὡὨὠὥὪὭὢὪὡ.RoguelikeApCount};
   if(lobby==null)return s; // Growth cache is populated by the native lobby info response.
   s.Selected=lobby.ὧὣὨὪὩὡὭὪὧὭὩ.ὤὧὧὦὮὧὪὣὬὦὨ;
   var growth=ὠὦὯὪὦὠὩὦὫὫὡ.ὨὦὯὩὣὦὣὠὦὫὤ;
   Require(growth!=null,"Salvation growth data unavailable");
   foreach(var type in Enum.GetValues(typeof(ὢὭὠὯὨὭὪὡὣὪὧ.ὦὤὫὥὦὨὡὨὪὤὡ)).Cast<ὢὭὠὯὨὭὪὡὣὪὧ.ὦὤὫὥὦὨὡὨὪὤὡ>()){
    if(type.ToString()=="NONE"||type.ToString()=="MAX")continue;
    var levels=ὢὭὠὯὨὭὪὡὣὪὧ.ὨὤὫὨὠὪὧὣὤὦὣ((int)type);
    Require(levels!=null&&levels.Count>0,"Salvation growth table unavailable");
    int current=growth.Where(x=>x.Type==(int)type).Select(x=>x.Level).DefaultIfEmpty(0).Single();
    foreach(var row in levels.Where(x=>x.Id>current)){
     Require(row.PriceType==(int)ὥὯὯὠὣὪὦὢὫὠὮ.RoguelikeGrowthPoint&&row.PriceCount>=0,"Salvation growth price changed");
     s.RemainingCost=checked(s.RemainingCost+row.PriceCount);
    }
   }
   if(s.Level>0){var row=ὢὭὠὯὨὭὪὡὣὪὧ.ὭὠὬὫὯὪὪὮὠὧὤ(s.Level);Require(row!=null,"Salvation cleared level unavailable");s.Reward=checked((long)Math.Truncate(ὢὭὠὯὨὭὪὡὣὪὧ.ὧὩὡὨὠὥὪὭὢὪὡ.ObsidianChangeRate*Math.Truncate(row.QuickBattleScore*row.ScoreBonusRate)));}
   s.Popup=popup!=null;
   if(popup!=null){s.FreeOnly=FreeOnly(popup);s.Count=(int)Get(popup,"ὭὮὭὢὮὫὬὦὣὣὧ");s.PopupLevel=(int)Get(popup,"ὭὦὫὫὣὨὪὨὡὥὤ");s.PopupCost=(int)Get(popup,"ὩὤὦὯὯὨὫὧὥὡὯ");}
   return s;
  }
  const BindingFlags DeclaredFlags=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly;
  static readonly FieldInfo messageOkField=typeof(MessagePopupUI).GetField("_buttonOK",DeclaredFlags);
  static readonly FieldInfo messageCancelField=typeof(MessagePopupUI).GetField("_buttonCancel",DeclaredFlags);
  static readonly FieldInfo messageCurrencyLayoutField=typeof(MessagePopupUI).GetField("_currencyLayout",DeclaredFlags);
  static readonly FieldInfo[] messageDelegateFields=typeof(MessagePopupUI).GetFields(DeclaredFlags).Where(f=>typeof(Delegate).IsAssignableFrom(f.FieldType)).ToArray();
  static readonly FieldInfo autoHistoryMedalField=typeof(PVPAutoHistoryPopupUI).GetField("_objMedal",DeclaredFlags);
  static bool bgManagerResolved;
  static Type bgManagerType,bgDataType,bgCachedCtxType;
  static FieldInfo bgDictField,bgCtxDataField,bgDataProcField,bgDataStateField;
  static FieldInfo[] bgCtxBoolFields,bgDataBoolFields,bgDataIntFields;
  static MethodInfo bgPackModeResolver;
  static bool ResolveBackgroundManager(out Type managerType,out Type dataType,out FieldInfo dictField){
   if(bgManagerResolved){managerType=bgManagerType;dataType=bgDataType;dictField=bgDictField;return dictField!=null;}
   bgManagerResolved=true;
   managerType=null;dataType=null;dictField=null;
   var setHistory=typeof(PVPAutoHistoryPopupUI).GetMethod("SetBackgroundBattleHistory",BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic);
   if(setHistory==null)return false;
   var pars=setHistory.GetParameters();if(pars.Length<2)return false;
   dataType=pars[1].ParameterType;
   managerType=dataType.DeclaringType;
   if(managerType==null)return false;
   dictField=managerType.GetFields(BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic)
    .FirstOrDefault(f=>f.FieldType.IsGenericType&&f.FieldType.GetGenericTypeDefinition()==typeof(Dictionary<,>)&&f.FieldType.GetGenericArguments()[0]==typeof(Proto.Net.Define_BattleModeType));
   bgManagerType=managerType;bgDataType=dataType;bgDictField=dictField;
   if(dictField!=null){
    var fields=dataType.GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic).OrderBy(f=>f.MetadataToken).ToArray();
    bgDataProcField=fields.FirstOrDefault(f=>f.FieldType.IsEnum&&f.FieldType.DeclaringType==bgManagerType);
    bgDataStateField=fields.FirstOrDefault(f=>f.FieldType==typeof(Proto.Net.Define_BackgroundBattleStateType));
    bgDataBoolFields=fields.Where(f=>f.FieldType==typeof(bool)).ToArray();
    bgDataIntFields=fields.Where(f=>f.FieldType==typeof(int)).ToArray();
    bgPackModeResolver=managerType.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic)
     .FirstOrDefault(m=>m.ReturnType==typeof(Proto.Net.Define_BattleModeType)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType==typeof(Proto.Net.Define_PackType));
   }
   return dictField!=null;
  }
  static BackgroundBattleModeState ReadModeState(object ctx,Type managerType,Type dataType,Proto.Net.Define_BattleModeType mode){
   var s=new BackgroundBattleModeState{Mode=mode.ToString()};
   if(ctx==null)return s;
   var ctxType=ctx.GetType();
   if(ctxType!=bgCachedCtxType){
    var allCtx=ctxType.GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic);
    bgCtxDataField=allCtx.FirstOrDefault(f=>f.FieldType==dataType);
    bgCtxBoolFields=allCtx.Where(f=>f.FieldType==typeof(bool)).ToArray();
    bgCachedCtxType=ctxType;
   }
   if(bgCtxDataField==null)return s;
   var data=bgCtxDataField.GetValue(ctx);
   if(data==null)return s;
   s.HasContext=true;
   bool seasonExpired=bgCtxBoolFields.Length==1&&(bool)bgCtxBoolFields[0].GetValue(ctx);
   if(bgDataProcField!=null)s.ProcessState=bgDataProcField.GetValue(data).ToString();
   if(bgDataStateField!=null)s.StateType=bgDataStateField.GetValue(data).ToString();
   if(bgDataBoolFields.Length>=2){
    s.HasServerStatus=(bool)bgDataBoolFields[0].GetValue(data);
    s.HasUnconfirmedResult=!seasonExpired&&(bool)bgDataBoolFields[1].GetValue(data);
   }
   if(bgDataIntFields.Length>=7){
    s.TotalBattleCount=(int)bgDataIntFields[0].GetValue(data);
    s.CompletedBattleCount=(int)bgDataIntFields[1].GetValue(data);
    s.WinCount=(int)bgDataIntFields[2].GetValue(data);
    s.LoseCount=(int)bgDataIntFields[3].GetValue(data);
    s.StartVp=(int)bgDataIntFields[4].GetValue(data);
    s.UpdatedVp=(int)bgDataIntFields[5].GetValue(data);
    s.MedalCount=(int)bgDataIntFields[6].GetValue(data);
   }
   s.IsRunning=(s.ProcessState=="Running"||s.ProcessState=="Cancelling")&&(!s.HasServerStatus||s.StateType=="BbstRunning");
   return s;
  }
  static Proto.Net.Define_BattleModeType ResolveCurrentPackMode(Type managerType){
   try{
    var pm=Singleton<PackManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
    var pack=pm==null?null:pm.ὪὩὣὪὭὩὪὬὣὦὣ;
    if(pack==null)return Proto.Net.Define_BattleModeType.None;
    var packType=(Proto.Net.Define_PackType)pack.PackType;
    if(bgPackModeResolver!=null)return (Proto.Net.Define_BattleModeType)bgPackModeResolver.Invoke(null,new object[]{packType});
    if(packType==Proto.Net.Define_PackType.PackPvp)return Proto.Net.Define_BattleModeType.Pvp;
    if(packType==Proto.Net.Define_PackType.PackColosseum)return Proto.Net.Define_BattleModeType.Colosseum;
   }catch{}
   return Proto.Net.Define_BattleModeType.None;
  }
  internal static MirrorBackgroundState MirrorBackground(){
   var s=new MirrorBackgroundState();
   try{
    Type managerType,dataType;FieldInfo dictField;
    if(!ResolveBackgroundManager(out managerType,out dataType,out dictField))return s;
    s.Ready=true;
    var dict=dictField.GetValue(null) as IDictionary;
    var modes=new List<BackgroundBattleModeState>();
    if(dict!=null){
     foreach(DictionaryEntry entry in dict){
      if(!(entry.Key is Proto.Net.Define_BattleModeType))continue;
      var mode=(Proto.Net.Define_BattleModeType)entry.Key;
      var state=ReadModeState(entry.Value,managerType,dataType,mode);
      if(!state.HasContext)continue;
      modes.Add(state);
      if(state.IsRunning)s.AnyRunning=true;
      if(state.HasUnconfirmedResult)s.AnyUnconfirmed=true;
      if(mode==Proto.Net.Define_BattleModeType.Pvp){
       s.HasContext=state.HasContext;s.IsRunning=state.IsRunning;s.HasServerStatus=state.HasServerStatus;s.HasUnconfirmedResult=state.HasUnconfirmedResult;
       s.ProcessState=state.ProcessState;s.StateType=state.StateType;
       s.TotalBattleCount=state.TotalBattleCount;s.CompletedBattleCount=state.CompletedBattleCount;
       s.WinCount=state.WinCount;s.LoseCount=state.LoseCount;
       s.StartVp=state.StartVp;s.UpdatedVp=state.UpdatedVp;s.MedalCount=state.MedalCount;
      }
     }
    }
    s.Modes=modes.ToArray();
    var currentMode=ResolveCurrentPackMode(managerType);
    if(currentMode!=Proto.Net.Define_BattleModeType.None){
     s.CurrentPackMode=currentMode.ToString();
     var matched=modes.FirstOrDefault(m=>m.Mode==s.CurrentPackMode);
     if(matched!=null){
      s.CurrentPackRunning=matched.IsRunning;
      s.CurrentPackUnconfirmed=matched.HasUnconfirmedResult;
     }
    }
   }catch{}
   return s;
  }
  internal static string MenuContext(){
   var bg=MirrorBackground();
   if(!bg.Ready)return "";
   if(bg.CurrentPackRunning)return "background_battle_running";
   if(bg.CurrentPackUnconfirmed)return "background_battle_unconfirmed";
   return "";
  }
  internal static string CancelPopupContext(UIBase ui){
   try{
    if(!(ui is MessagePopupUI))return "";
    Type managerType,dataType;FieldInfo dictField;
    if(!ResolveBackgroundManager(out managerType,out dataType,out dictField))return "";
    var currencyLayout=messageCurrencyLayoutField==null?null:messageCurrencyLayoutField.GetValue(ui) as GameObject;
    if(currencyLayout!=null&&currencyLayout.activeInHierarchy)return "";
    var ok=messageOkField==null?null:messageOkField.GetValue(ui) as Button;
    var cancel=messageCancelField==null?null:messageCancelField.GetValue(ui) as Button;
    if(ok==null||!ok.gameObject.activeInHierarchy||cancel==null||!cancel.gameObject.activeInHierarchy)return "";
    var callbacks=new List<Delegate>(messageDelegateFields.Length);
    for(int i=0;i<messageDelegateFields.Length;i++){var d=messageDelegateFields[i].GetValue(ui) as Delegate;if(d!=null)callbacks.Add(d);}
    if(callbacks.Count!=1)return "";
    var list=callbacks[0].GetInvocationList();
    if(list.Length!=1)return "";
    var targetDelegate=list[0];
    if(targetDelegate.Target==null||targetDelegate.Method==null||targetDelegate.Method.ReturnType!=typeof(void))return "";
    if(targetDelegate.Method.DeclaringType==null||targetDelegate.Method.DeclaringType.DeclaringType!=managerType)return "";
    var ps=targetDelegate.Method.GetParameters();
    if(ps.Length!=2||ps[0].ParameterType!=typeof(bool)||ps[1].ParameterType!=typeof(MessagePopupUI))return "";
    var modeField=targetDelegate.Target.GetType().GetFields(DeclaredFlags).FirstOrDefault(f=>f.FieldType==typeof(Proto.Net.Define_BattleModeType));
    if(modeField==null)return "";
    var mode=(Proto.Net.Define_BattleModeType)modeField.GetValue(targetDelegate.Target);
    if(mode==Proto.Net.Define_BattleModeType.None)return "";
    return "background_battle_cancel";
   }catch{return "";}
  }
  internal static void DismissBackgroundCancel(UIBase ui){
   if(CancelPopupContext(ui)!="background_battle_cancel")throw new InvalidOperationException("Background battle cancel confirmation changed; no input sent");
   var button=messageCancelField.GetValue(ui) as Button;
   if(button==null||!button.gameObject.activeInHierarchy||!button.interactable)throw new InvalidOperationException("Background battle cancel button is not ready");
   ui.OnClickUI(button.gameObject);
  }
  internal static string AutoHistoryContext(UIBase ui){
   try{
    if(!(ui is PVPAutoHistoryPopupUI))return "";
    if(Bridge.Find(typeof(BattleUIBase)).Any()||Bridge.Find(typeof(BattleResultUI)).Any())return "";
    var bpm=BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ;
    if(bpm!=null&&bpm.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE")return "";
    var medal=autoHistoryMedalField==null?null:autoHistoryMedalField.GetValue(ui) as GameObject;
    if(medal==null)return "";
    if(!medal.activeSelf)return "colosseum_auto_history";
    var bg=MirrorBackground();
    if(bg.Ready&&bg.HasContext&&!bg.IsRunning&&(bg.HasUnconfirmedResult||bg.TotalBattleCount>0))return "pvp_background_history";
    return "";
   }catch{return "";}
  }
  internal static void Execute(Command c,UIBase ui){
   if(c.Kind=="pack_list_open"){
    Require(ui is MenuUI,"MenuUI required to open pack list");
    ὩὭὨὪὨὨὮὣὪὣὥ.ὢὣὠὮὩὭὧὭὦὪὨ<PackListUI>(delegate{});return;
   }
   if(c.Kind=="mirror_toggle"){
    var popup=(BattleAutoSettingPopupUI)ui;
    bool wantBg=c.Value==1,wantSkip=c.Items[0]==1;
    var bg=(ButtonOnOffComponent)Get(popup,"_buttonBackground");
    var skip=(ButtonOnOffComponent)Get(popup,"_buttonSkip");
    if(bg.IsOn()!=wantBg){
     var btn=bg.GetVisibleButtonObject()??bg.gameObject;Require(btn!=null,"Mirror background toggle unavailable");
     popup.OnClickUI(btn);
     Require(bg.IsOn()==wantBg,"Mirror background toggle did not change");
    }
    if(!wantBg&&skip.IsOn()!=wantSkip){
     var btn=skip.GetVisibleButtonObject()??skip.gameObject;Require(btn!=null,"Mirror skip toggle unavailable");
     popup.OnClickUI(btn);
     Require(skip.IsOn()==wantSkip,"Mirror skip toggle did not change");
    }
    return;
   }
   if(c.Kind=="mirror_count"){
    var popup=(BattleAutoSettingPopupUI)ui;
    bool freeOnly=FreeOnly(popup),allowPaid=c.Items[0]==1;
    var currency=ὣὡὧὡὦὣὣὬὨὪὫ.ὬὯὧὣὪὢὡὬὬὯὦ;
    Require(freeOnly==!allowPaid&&(int)Get(popup,"ὣὤὥὪὥὡὥὢὧὮὠ")==1,"Mirror ticket permission or multiplier changed");
    Require(c.Value>=1&&c.Value<=10&&c.Value<=currency.PvpTicket+(allowPaid?currency.PvpTicketStack:0),"Mirror batch exceeds ticket budget");
    var slider=(SliderSelectCount)Get(popup,"_sliderAutoCount");
    slider.SetCountByMinMax(c.Value);
    Require(slider.ὮὢὥὯὥὧὤὭὨὨὪ==c.Value&&(int)Get(popup,"ὯὠὭὣὮὠὯὬὤὯὠ")==c.Value,"Mirror count was clamped or not applied");return;
   }
   if(c.Kind=="salvation_open"){
    var pack=ὤὫὬὭὯὪὢὬὬὩὣ.ὬὣὢὥὫὪὬὮὣὠὦ(3003);
    Require(pack!=null&&pack.PackType==4&&ὣὡὧὡὦὣὣὬὨὪὫ.ὬὣὢὥὫὪὬὮὣὠὦ(3003)!=null,"Salvation cartridge not owned");
    PackListLoopScrollItem.StartPackSelection(pack);return;
   }
   if(c.Kind=="salvation_walk"){
    var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;
    Require(field.ὮὬὬὮὠὮὪὠὧὩὪ.PackId==3003&&BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()=="BMT_NONE","Salvation field changed");
    var player=field.ὪὨὯὢὫὮὨὩὮὡὬ;var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;
    if(c.Value==0){field.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);return;}
    var gate=Bridge.Find(typeof(EvilCastleLobbyGateController)).Cast<EvilCastleLobbyGateController>().Single();
    var collider=gate.GetComponentsInChildren<Collider>().FirstOrDefault(x=>x.isTrigger&&x.enabled);
    Require(collider!=null,"Salvation entrance trigger unavailable");
    var point=collider.bounds.center;point.y=player.transform.position.y;
    Require(move.CanNavReach(point),"Salvation entrance unreachable");
    Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);
    move.ChangeMoveType(MoveController.ὧὮὧὠὢὢὦὪὭὢὨ.Navigation);player.SetMoveStart();
    Require(move.SetMoveNav(point,null,true),"Salvation entrance navigation did not start");return;
   }
   if(c.Kind=="salvation_select"||c.Kind=="salvation_popup"){
    var s=Salvation();Require(s.Ready&&s.Idle&&s.Unlocked&&s.Season&&s.Level==c.Items[0]&&s.Level>0,"Salvation sweep eligibility changed");
    var page=((RogueLikeLobbyUI)ui).ὧὣὨὪὩὡὭὪὧὭὩ;
    if(c.Kind=="salvation_popup"){Require(s.Selected==s.Level&&Active(page,"_objQuickClearButtonEnable"),"Salvation sweep button unavailable");page.OnClickUI((GameObject)Get(page,"_objQuickClearButton"));return;}
    var ids=page.ὢὧὠὩὦὬὦὩὧὦὠ;int index=ids.IndexOf(s.Level);Require(index>=0,"Salvation level missing");
    if(c.Value==0){((BetterLoopScrollRect)Get(page,"_levelScroll")).FocusToIndex(index,2,true,ids.Count);return;}
    var row=page.GetComponentsInChildren<RogueLikeLevelScrollItem>().Single(x=>(int)Get(x,"ὪὥὧὮὫὤὮὧὪὣὪ")==index);
    row.OnClickItem(row.gameObject);return;
   }
   if(c.Kind=="salvation_confirm"||c.Kind=="salvation_count"){
    var s=Salvation();Require(s.Ready&&s.Idle&&s.Unlocked&&s.Season&&s.Popup&&s.FreeOnly,"Salvation sweep is not ready");
    Require(c.Items[0]==s.Level&&s.Selected==s.Level&&s.PopupLevel==s.Level&&c.Items[2]==s.Free&&c.Items[3]==s.Stones&&c.Items[4]==s.RemainingCost,"Salvation plan changed");
    Require(s.Cost>0&&s.PopupCost==s.Cost&&s.Reward>0,"Salvation resource data unavailable");
    bool fixedCount=c.Items.Length==6;
    Require(fixedCount||s.RemainingCost>s.Stones,"Salvation growth is already funded");
    long needed=fixedCount?c.Items[5]:(s.RemainingCost-s.Stones-1)/s.Reward+1;
    Require(c.Value>0&&c.Value<=needed&&(long)c.Value*s.Cost<=s.Free-c.Items[1],"Salvation sweep exceeds free key budget");
    var popup=(RogueLikeSkipPopupUI)ui;Require(!(bool)Get(popup,"ὮὩὪὪὦὤὯὯὧὨὪ"),"Salvation popup is closing");
    if(c.Kind=="salvation_count"){
     // Let the native slider notify the popup and refresh its price/count together.
     var slider=(SliderSelectCount)Get(popup,"_sliderAutoCount");
     slider.SetCountByMinMax(c.Value);
     Require(slider.ὮὢὥὯὥὧὤὭὨὨὪ==c.Value&&(int)Get(popup,"ὭὮὭὢὮὫὬὦὣὣὧ")==c.Value,"Salvation count was clamped or not applied");return;
    }
    Require(c.Value==s.Count,"Salvation sweep count changed");
    popup.OnClickUI((GameObject)Get(popup,"_buttonBattle"));return;
   }
   if(c.Kind=="event_native_select"){
    var lobby=(EventBattleUI)ui;int id=checked((int)c.Items[2]);
    Require(lobby.ὤὮὯὫὪὡὤὡὫὬὪ==c.Items[0]&&lobby.ὢὣὤὬὮὩὡὬὥὫὩ==c.Items[1]&&id==lobby.ὣὨὭὢὦὪὮὫὣὦὥ,"Event frontier changed");
    if(c.Value==0){((BetterLoopScrollRect)Get(lobby,"_battleStageScroll")).FocusToIndex(lobby.ὥὣὤὧὥὬὤὧὣὤὠ.IndexOf(id),2,true,lobby.ὥὣὤὧὥὬὤὧὣὤὠ.Count);return;}
    var row=lobby.GetComponentsInChildren<EventBattleStageScrollItem>().Single(x=>x.ὯὫὪὡὭὤὪὮὫὬὣ==id);
    EventStageSelection.Select(lobby,row,lobby.SetSelectItem);return;
   }
   if(c.Kind=="event_native_confirm"||c.Kind=="event_native_count"){
    var popup=(BattleSkipPopupUI)ui;var lobby=Bridge.Find(typeof(EventBattleUI)).Cast<EventBattleUI>().Single();
    Require(lobby.ὤὮὯὫὪὡὤὡὫὬὪ==c.Items[0]&&lobby.ὢὣὤὬὮὩὡὬὥὫὩ==c.Items[1]&&lobby.ὪὣὨὣὭὤὥὮὡὬὦ==c.Items[2]&&lobby.ὣὨὭὢὦὪὮὫὣὦὥ==c.Items[2],"Event auto target changed");
    Require(Get(popup,"ὩὥὭὬὬὥὡὠὥὧὭ").ToString()=="PackEventBattle"&&Get(popup,"ὥὩὢὦὫὩὭὬὬὦὥ").ToString()=="Auto","Not event native auto popup");
    var t=ὥὬὢὮὫὯὥὨὬὣὤ.ὡὥὡὭὯὫὥὥὮὮὥ((int)c.Items[1],(int)c.Items[2]);
    Require((int)Get(popup,"ὠὬὦὫὩὨὣὫὤὢὨ")==c.Items[1]&&(int)Get(popup,"ὦὠὠὧὩὩὮὥὫὧὡ")==c.Items[2]&&(int)Get(popup,"ὪὪὥὧὡὪὥὡὡὣὡ")==t.BattleDeckId,"Event auto popup changed");
    Require(FreeOnly(popup)&&t.EventApCount>0&&c.Value>0&&c.Value<=ὣὡὧὡὦὣὣὬὨὪὫ.ὬὯὧὣὪὢὡὬὬὯὦ.EventApFree/t.EventApCount,"Event auto exceeds free AP");
    if(c.Kind=="event_native_count"){
     // Use the game's slider setter directly instead of stepping +1 one click at a time.
     var slider=(SliderSelectCount)Get(popup,"_sliderAutoCount");
     slider.SetCountByMinMax(c.Value);
     Require(slider.ὮὢὥὯὥὧὤὭὨὨὪ==c.Value&&(int)Get(popup,"ὭὮὭὢὮὫὬὦὣὣὧ")==c.Value,"Event auto count was clamped or not applied");return;
    }
    Require((int)Get(popup,"ὭὮὭὢὮὫὬὦὣὣὧ")==c.Value,"Event auto count changed");
    popup.OnClickUI((GameObject)Get(popup,"_buttonBattle"));return;
   }
   if(c.Kind=="event_native_exit"){
    var result=(BattleResultUI)ui;var state=Event(result);Require(state.Result&&!state.Continuing,"Event result is not ready to exit");
    string name=state.ExitField;
    Require(Active(result,name),"Event result exit not ready");result.OnClickUI((GameObject)Get(result,name));return;
   }
   throw new InvalidOperationException("Unknown native daily battle operation");
  }
 }
}
