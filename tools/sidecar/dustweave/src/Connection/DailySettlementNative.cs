using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using Proto.Design.common;
using Proto.Net;
using UnityEngine;
using gamfs;

namespace BD2Daily.Live {
 [DataContract] internal sealed class SettlementHuntCandidate {
  [DataMember] public int RoutineType,GroupId,Id,PackId,TypeGroupId,Difficulty,ApPerTime;
  [DataMember] public bool Able;
 }
 [DataContract] internal sealed class DailySettlementState {
  [DataMember] public bool Open,Ready,Loading,Busy,BulkEnabled,RewardPopupOpen;
  [DataMember] public bool HuntingGroundReady,SkyWayReady;
  [DataMember] public long FreeHuntingAp,BonusHuntingAp,FreeTorchLightAp,TorchLightAp,Catalyst;
  [DataMember] public bool GoblinBonus,SlimeBonus;
  [DataMember] public long[] StoneStock=new long[5];
  [DataMember] public SettlementHuntCandidate[] Hunts=new SettlementHuntCandidate[0];
  [DataMember] public int UnlockedMask,CompletedMask,RegisteredMask;
  [DataMember] public bool CafeteriaCanCollect,FishingCanCollect,LifeHelperCanCollect;
  [DataMember] public bool CustomerClaimable;
  [DataMember] public int CostumeFreeDraws,EquipmentFreeDraws;
  [DataMember] public bool ContentTalentAble,ContentEvilCastleAble,ContentTotalWarAble,ContentSquareAble;
  [DataMember] public bool MissionAble;
  [DataMember] public string Error="";
 }
 internal static class DailySettlementNative {
  const BindingFlags Inst=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic;
  const BindingFlags InstDecl=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly;
  const BindingFlags StatDecl=BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly;
  static bool metaReady;
  static string metaError="";
  static FieldInfo uiParentField,uiLoadingField,uiBulkButtonField,registeredField,huntItemsField,bulkRewardsField,routineRowsField;
  static FieldInfo[] uiBoolFields,mgmtFields;
  static Type routineEnum,currencyEnum;
  static object freeHuntCurrency,freeTorchCurrency;
  static MethodInfo setBulkMethod,setSelectedHuntMethod,registerMethod,unregisterMethod,onClickItemMethod,setDailySettlementMethod,getGachaSchedulesMethod;
  static MethodInfo showBulkRewardsMethod,gatherGachaMethod;
  static MethodInfo[] mgmtBoolMethods;
  static MethodInfo mgmtRefreshMethod;
  static FieldInfo rowIdField,rowUnlockedField,rowCompletedField;
  static MethodInfo helperHuntAbleMethod,helperCustomerMethod,skyWayBonusMethod;
  static MethodInfo[] helperStateMethods;
  static FieldInfo huntGroundDictField,huntGroundLoadedField,skyWayLoadedField;
  static MethodInfo reqHuntGroundListMethod,reqHuntGroundMethod,reqSkyWayInfoMethod,packInfoMethod;
  static int huntRefreshUiId,huntRefreshPending;
  static long huntRefreshStartedTicks;

  internal static void Reset(){huntRefreshUiId=0;huntRefreshPending=0;huntRefreshStartedTicks=0;}

  static void Require(bool ok,string why){if(!ok)throw new InvalidOperationException(why);}
  static void EnsureMeta(){
   if(metaReady)return;
   try{
    var uiType=typeof(DailySettlementUI);
    uiParentField=uiType.GetField("_goDailySettlementParent",Inst);
    uiLoadingField=uiType.GetField("_goLoading",Inst);
    uiBulkButtonField=uiType.GetField("_buttonBulkSettlement",Inst);
    uiBoolFields=uiType.GetFields(InstDecl).Where(f=>f.FieldType==typeof(bool)).OrderBy(f=>f.MetadataToken).ToArray();
    var remainMethod=uiType.GetMethod("GetRemainCurrency",BindingFlags.Instance|BindingFlags.Public);
    Require(remainMethod!=null&&remainMethod.GetParameters().Length==1,"DailySettlementUI.GetRemainCurrency missing");
    routineEnum=remainMethod.GetParameters()[0].ParameterType;
    setBulkMethod=uiType.GetMethod("SetBulkSettlementCurrencyItems",BindingFlags.Instance|BindingFlags.Public);
    Require(setBulkMethod!=null&&setBulkMethod.GetParameters().Length>=4,"DailySettlementUI.SetBulkSettlementCurrencyItems missing");
    currencyEnum=setBulkMethod.GetParameters()[1].ParameterType;
    freeHuntCurrency=Enum.Parse(currencyEnum,"FreeHuntingAP");
    freeTorchCurrency=Enum.Parse(currencyEnum,"FreeTorchLightAP");
    setSelectedHuntMethod=uiType.GetMethod("SetSelectedHunt",BindingFlags.Instance|BindingFlags.Public);
    registerMethod=uiType.GetMethod("RegisterExistReward",BindingFlags.Instance|BindingFlags.Public);
    unregisterMethod=uiType.GetMethod("UnRegisterExistReward",BindingFlags.Instance|BindingFlags.Public);
    onClickItemMethod=uiType.GetMethod("OnClickItem",BindingFlags.Instance|BindingFlags.Public);
    setDailySettlementMethod=uiType.GetMethod("SetDailySettlementUI",BindingFlags.Instance|BindingFlags.Public);
    getGachaSchedulesMethod=uiType.GetMethod("GetAvailableGachaSchedules",BindingFlags.Instance|BindingFlags.Public);
    Require(setSelectedHuntMethod!=null&&registerMethod!=null&&unregisterMethod!=null&&onClickItemMethod!=null&&setDailySettlementMethod!=null&&getGachaSchedulesMethod!=null,"DailySettlementUI public methods missing");

    registeredField=uiType.GetFields(InstDecl).Single(f=>f.FieldType.IsGenericType&&f.FieldType.GetGenericTypeDefinition()==typeof(HashSet<>)&&f.FieldType.GetGenericArguments()[0]==routineEnum);
    huntItemsField=uiType.GetFields(InstDecl).Single(f=>f.FieldType.IsGenericType&&f.FieldType.GetGenericTypeDefinition()==typeof(Dictionary<,>)&&f.FieldType.GetGenericArguments()[0]==routineEnum&&f.FieldType.GetGenericArguments()[1].IsGenericType);

    showBulkRewardsMethod=uiType.GetMethods(InstDecl).Single(m=>!m.IsPublic&&m.ReturnType==typeof(void)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType.IsGenericType&&m.GetParameters()[0].ParameterType.GetGenericTypeDefinition()==typeof(List<>));
    var bulkListType=showBulkRewardsMethod.GetParameters()[0].ParameterType;
    bulkRewardsField=uiType.GetFields(InstDecl).Single(f=>f.FieldType==bulkListType);

    gatherGachaMethod=uiType.GetMethods(InstDecl).Single(m=>!m.IsPublic&&m.ReturnType==typeof(void)&&m.GetParameters().Length==5&&m.GetParameters()[0].ParameterType==typeof(Define_GachaType)&&m.GetParameters()[2].ParameterType==typeof(List<int>).MakeByRefType());

    routineRowsField=uiType.GetFields(InstDecl).Single(f=>{
     if(!f.FieldType.IsGenericType||f.FieldType.GetGenericTypeDefinition()!=typeof(List<>))return false;
     var elem=f.FieldType.GetGenericArguments()[0];
     var fs=elem.GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly);
     return fs.Length==3&&fs.Count(x=>x.FieldType==typeof(int))==1&&fs.Count(x=>x.FieldType==typeof(bool))==2;
    });
    var rowFields=routineRowsField.FieldType.GetGenericArguments()[0].GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly).OrderBy(f=>f.MetadataToken).ToArray();
    rowIdField=rowFields.Single(f=>f.FieldType==typeof(int));
    var rowBools=rowFields.Where(f=>f.FieldType==typeof(bool)).ToArray();
    rowUnlockedField=rowBools[0];
    rowCompletedField=rowBools[1];

    var mgmtGroup=uiType.GetFields(InstDecl)
     .Where(f=>f.IsInitOnly&&f.FieldType.BaseType!=null&&f.FieldType.BaseType!=typeof(object)&&f.FieldType.BaseType.IsAbstract)
     .GroupBy(f=>f.FieldType.BaseType)
     .Single(g=>g.Count()==3);
    mgmtFields=mgmtGroup.OrderBy(f=>f.MetadataToken).ToArray();
    var mgmtBase=mgmtGroup.Key;
    mgmtBoolMethods=mgmtBase.GetMethods(BindingFlags.Instance|BindingFlags.Public|BindingFlags.DeclaredOnly)
     .Where(m=>m.IsAbstract&&m.ReturnType==typeof(bool)&&m.GetParameters().Length==0)
     .OrderBy(m=>m.MetadataToken).ToArray();
    Require(mgmtBoolMethods.Length==2,"Management helper bool methods changed");
    mgmtRefreshMethod=mgmtBase.GetMethods(BindingFlags.Instance|BindingFlags.Public|BindingFlags.DeclaredOnly)
     .Single(m=>m.IsVirtual&&!m.IsAbstract&&m.ReturnType==typeof(void)&&m.GetParameters().Length==0&&mgmtFields.All(f=>f.FieldType.GetMethod(m.Name,BindingFlags.Instance|BindingFlags.Public|BindingFlags.DeclaredOnly,null,Type.EmptyTypes,null)!=null));

    var asmTypes=uiType.Assembly.GetTypes();
    Type helperType=null;
    foreach(var t in asmTypes){
     var m=t.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.DeclaredOnly)
      .FirstOrDefault(x=>x.ReturnType==typeof(bool)&&x.GetParameters().Length==2&&x.GetParameters()[0].ParameterType==typeof(HuntDispatchTable)&&x.GetParameters()[1].ParameterType==typeof(int));
     if(m!=null){Require(helperType==null,"Ambiguous DailySettlement helper");helperType=t;helperHuntAbleMethod=m;}
    }
    Require(helperType!=null,"DailySettlement helper missing");
    var helperStateEnum=helperType.GetNestedTypes(BindingFlags.Public|BindingFlags.NonPublic)
     .Single(t=>t.IsEnum&&Enum.GetNames(t).SequenceEqual(new[]{"Able","Disable","Complete"}));
    helperStateMethods=helperType.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.DeclaredOnly)
     .Where(m=>m.ReturnType==helperStateEnum&&m.GetParameters().Length==0)
     .OrderBy(m=>m.MetadataToken).ToArray();
    Require(helperStateMethods.Length==5,"DailySettlement helper state methods changed");
    helperCustomerMethod=helperType.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.DeclaredOnly)
     .Single(m=>m.ReturnType==typeof(bool)&&m.GetParameters().Length==1&&m.GetParameters()[0].IsOut);

    Type skyWayType=null;
    foreach(var t in asmTypes){
     if(t.GetFields(StatDecl).Any(f=>f.FieldType==typeof(List<SkyWayScheduleDBInfo>))){
      Require(skyWayType==null,"Ambiguous SkyWay manager");skyWayType=t;
     }
    }
    Require(skyWayType!=null,"SkyWay manager missing");
    skyWayBonusMethod=skyWayType.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.DeclaredOnly)
     .Single(m=>m.ReturnType==typeof(bool)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType==typeof(int));
    skyWayLoadedField=skyWayType.GetFields(StatDecl).SingleOrDefault(f=>f.FieldType==typeof(bool)&&!f.Name.Contains("k__BackingField"));
    reqSkyWayInfoMethod=skyWayType.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.DeclaredOnly)
     .SingleOrDefault(m=>m.ReturnType==typeof(void)&&m.GetParameters().Length==2&&m.GetParameters()[0].ParameterType==typeof(int)&&m.GetParameters()[1].ParameterType==typeof(bool));

    Type huntMgrType=null;
    foreach(var t in asmTypes){
     var df=t.GetFields(StatDecl).FirstOrDefault(f=>f.FieldType==typeof(Dictionary<int,HuntingGroundDBInfo>));
     if(df!=null){Require(huntMgrType==null,"Ambiguous HuntDispatch manager");huntMgrType=t;huntGroundDictField=df;}
    }
    if(huntMgrType!=null){
     huntGroundLoadedField=huntMgrType.GetFields(StatDecl).SingleOrDefault(f=>f.FieldType==typeof(bool)&&!f.Name.Contains("k__BackingField"));
     reqHuntGroundListMethod=huntMgrType.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.DeclaredOnly)
      .SingleOrDefault(m=>m.ReturnType==typeof(void)&&m.GetParameters().Length==2&&m.GetParameters()[0].ParameterType==typeof(List<int>)&&m.GetParameters()[1].ParameterType==typeof(Action));
     reqHuntGroundMethod=huntMgrType.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.DeclaredOnly)
      .SingleOrDefault(m=>m.ReturnType==typeof(void)&&m.GetParameters().Length==2&&m.GetParameters()[0].ParameterType==typeof(int)&&m.GetParameters()[1].ParameterType==typeof(Action));
    }
    var packGetters=asmTypes.SelectMany(t=>t.GetMethods(BindingFlags.Static|BindingFlags.Public|BindingFlags.DeclaredOnly))
     .Where(m=>m.ReturnType==typeof(PackDBInfo)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType==typeof(int)
      &&m.DeclaringType.GetFields(StatDecl).Any(f=>f.FieldType==typeof(Dictionary<int,PackDBInfo>)||f.FieldType==typeof(List<PackDBInfo>)))
     .ToArray();
    if(packGetters.Length==1)packInfoMethod=packGetters[0];

    metaReady=true;metaError="";
   }catch(Exception ex){
    metaError=ex.GetBaseException().Message;
   }
  }

  static bool HuntAble(HuntDispatchTable table){
   if(table==null||table.ApPerTime<=0||helperHuntAbleMethod==null)return false;
   return (bool)helperHuntAbleMethod.Invoke(null,new object[]{table,table.ApPerTime});
  }
  static bool HelperAble(int idx){
   if(helperStateMethods==null||idx>=helperStateMethods.Length)return false;
   var v=helperStateMethods[idx].Invoke(null,null);
   return v!=null&&v.ToString()=="Able";
  }
  static bool MgmtCanCollect(DailySettlementUI ui,int idx){
   var h=mgmtFields[idx].GetValue(ui);
   if(h==null)return false;
   if((bool)mgmtBoolMethods[0].Invoke(h,null))return false;
   mgmtRefreshMethod.Invoke(h,null);
   return (bool)mgmtBoolMethods[1].Invoke(h,null);
  }
  static int FreeDrawCount(DailySettlementUI ui,Define_GachaType gachaType){
   var schedules=getGachaSchedulesMethod.Invoke(ui,new object[]{gachaType}) as IList;
   if(schedules==null||schedules.Count==0)return 0;
   var args=new object[]{gachaType,null,null,null,null};
   gatherGachaMethod.Invoke(ui,args);
   var ids=args[2] as List<int>;
   return ids==null?0:ids.Count;
  }
  static List<HuntDispatchTable> AllHuntTables(){
   var data=Singleton<RawDataManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
   return data.GetTableList<HuntDispatchTable>(ὯὭὣὩὩὦὬὢὯὩὪ.DB_COMMON,"HuntDispatchTable") ?? new List<HuntDispatchTable>();
  }
  static PackDBInfo GetPackInfo(int packId){
   if(packInfoMethod==null||packId<=0)return null;
   try{return packInfoMethod.Invoke(null,new object[]{packId}) as PackDBInfo;}catch{return null;}
  }
  static bool EnsureHuntProgressLoaded(DailySettlementUI ui,out bool hgReady,out bool swReady){
   bool hgLoaded=huntGroundLoadedField==null||(bool)huntGroundLoadedField.GetValue(null);
   var hgDict=huntGroundDictField!=null?huntGroundDictField.GetValue(null) as IDictionary:null;
   bool swLoaded=skyWayLoadedField==null||(bool)skyWayLoadedField.GetValue(null);
   var allOrdinaryPacks=AllHuntTables().Where(r=>r!=null&&r.TypeGroupId==0&&r.PackId>0).Select(r=>r.PackId).Distinct().OrderBy(x=>x).ToList();
   var ownedOrdinaryPacks=packInfoMethod==null?allOrdinaryPacks:allOrdinaryPacks.Where(pid=>{var p=GetPackInfo(pid);return p!=null&&p.IsBuy;}).ToList();
   var missingPacks=ownedOrdinaryPacks.Where(pid=>hgDict==null||!hgDict.Contains(pid)).ToList();
   var skyPack=GetPackInfo(3004);
   bool skyUnlocked=packInfoMethod==null||(skyPack!=null&&skyPack.IsPackComplete);
   bool needHgList=!hgLoaded&&reqHuntGroundListMethod!=null&&ownedOrdinaryPacks.Count>0;
   bool needHgSingle=hgLoaded&&reqHuntGroundMethod!=null&&missingPacks.Count>0;
   bool needSkyWay=!swLoaded&&skyUnlocked&&reqSkyWayInfoMethod!=null;
   int uiId=ui.GetInstanceID();
   if(huntRefreshUiId!=uiId){
    huntRefreshUiId=uiId;huntRefreshPending=0;huntRefreshStartedTicks=0;
    if(needHgList||needHgSingle||needSkyWay){
     huntRefreshStartedTicks=DateTime.UtcNow.Ticks;
     if(needHgList){
      huntRefreshPending++;
      int captured=uiId;
      Action cb=delegate{if(huntRefreshUiId==captured&&huntRefreshPending>0)huntRefreshPending--;};
      try{reqHuntGroundListMethod.Invoke(null,new object[]{ownedOrdinaryPacks,cb});}
      catch{if(huntRefreshUiId==captured&&huntRefreshPending>0)huntRefreshPending--;}
     }else if(needHgSingle){
      foreach(int pid in missingPacks){
       huntRefreshPending++;
       int captured=uiId;
       Action cb=delegate{if(huntRefreshUiId==captured&&huntRefreshPending>0)huntRefreshPending--;};
       try{reqHuntGroundMethod.Invoke(null,new object[]{pid,cb});}
       catch{if(huntRefreshUiId==captured&&huntRefreshPending>0)huntRefreshPending--;}
      }
     }
     if(needSkyWay){
      try{reqSkyWayInfoMethod.Invoke(null,new object[]{3004,false});}catch{}
     }
    }
   }
   hgLoaded=huntGroundLoadedField==null||(bool)huntGroundLoadedField.GetValue(null);
   swLoaded=skyWayLoadedField==null||(bool)skyWayLoadedField.GetValue(null);
   hgReady=(hgLoaded||ownedOrdinaryPacks.Count==0)&&huntRefreshPending==0;
   swReady=swLoaded||!skyUnlocked||reqSkyWayInfoMethod==null;
   if(huntRefreshStartedTicks<=0)return false;
   bool timedOut=DateTime.UtcNow.Ticks-huntRefreshStartedTicks>=TimeSpan.FromSeconds(6).Ticks;
   return !timedOut&&(!hgReady||!swReady);
  }
  static SettlementHuntCandidate BestCandidate(int routineType,IEnumerable<HuntDispatchTable> rows){
   HuntDispatchTable bestAble=null,fallback=null;
   foreach(var r in rows){
    if(r==null||r.ApPerTime<=0)continue;
    if(fallback==null||r.Difficulty<fallback.Difficulty||(r.Difficulty==fallback.Difficulty&&r.Id<fallback.Id))fallback=r;
    if(HuntAble(r)&&(bestAble==null||r.Difficulty>bestAble.Difficulty||(r.Difficulty==bestAble.Difficulty&&r.Id>bestAble.Id)))bestAble=r;
   }
   var chosen=bestAble??fallback;
   if(chosen==null)return null;
   return new SettlementHuntCandidate{
    RoutineType=routineType,GroupId=chosen.GroupId,Id=chosen.Id,PackId=chosen.PackId,
    TypeGroupId=chosen.TypeGroupId,Difficulty=chosen.Difficulty,ApPerTime=chosen.ApPerTime,Able=bestAble!=null
   };
  }
  static SettlementHuntCandidate[] CaptureHunts(){
   var tables=AllHuntTables();
   var list=new List<SettlementHuntCandidate>();
   foreach(var grp in tables.Where(r=>r!=null&&r.TypeGroupId==0&&r.PackId>0).GroupBy(r=>r.PackId).OrderBy(g=>g.Key)){
    var c=BestCandidate(1,grp);if(c!=null)list.Add(c);
   }
   var goblin=BestCandidate(2,tables.Where(r=>r!=null&&r.TypeGroupId==1));if(goblin!=null)list.Add(goblin);
   var slime=BestCandidate(3,tables.Where(r=>r!=null&&r.TypeGroupId==2));if(slime!=null)list.Add(slime);
   for(int tg=3;tg<=7;tg++){
    var elem=BestCandidate(4,tables.Where(r=>r!=null&&r.TypeGroupId==tg));if(elem!=null)list.Add(elem);
   }
   return list.ToArray();
  }

  internal static bool InputReady(UIBase u){
   var ui=u as DailySettlementUI;
   if(ui==null)return true;
   EnsureMeta();
   if(!metaReady)return false;
   var parent=uiParentField!=null?uiParentField.GetValue(ui) as GameObject:null;
   if(parent!=null&&!parent.activeSelf)return false;
   var loading=uiLoadingField!=null?uiLoadingField.GetValue(ui) as GameObject:null;
   if(loading!=null&&loading.activeSelf)return false;
   if(uiBoolFields==null||uiBoolFields.Length<5)return false;
   bool loaded=(bool)uiBoolFields[0].GetValue(ui);
   bool gachaBusy=(bool)uiBoolFields[1].GetValue(ui);
   bool huntBusy=(bool)uiBoolFields[2].GetValue(ui);
   bool busy=(bool)uiBoolFields[4].GetValue(ui);
   return loaded&&!gachaBusy&&!huntBusy&&!busy;
  }

  internal static DailySettlementState Capture(){
   var s=new DailySettlementState();
   EnsureMeta();
   if(!metaReady){s.Error=metaError;return s;}
   try{
    var cur=ὣὡὧὡὦὣὣὬὨὪὫ.ὬὯὧὣὪὢὡὬὬὯὦ;
    if(cur!=null){
     s.FreeHuntingAp=cur.FreeHuntingAp;
     s.BonusHuntingAp=cur.BonusHuntingAp;
     s.FreeTorchLightAp=cur.FreeTorchLightAp;
     s.TorchLightAp=cur.TorchLightAp;
     s.Catalyst=cur.Catalyst;
    }
    for(int i=0;i<5;i++)s.StoneStock[i]=ὣὡὧὡὦὣὣὬὨὪὫ.ὧὮὢὬὢὬὠὥὡὡὬ((ὥὯὯὠὣὪὦὢὫὠὮ)8,111+i);
    s.GoblinBonus=(bool)skyWayBonusMethod.Invoke(null,new object[]{1});
    s.SlimeBonus=(bool)skyWayBonusMethod.Invoke(null,new object[]{2});
    s.RewardPopupOpen=Bridge.Find(typeof(RewardReceivePopupUI)).Cast<RewardReceivePopupUI>().Any(x=>x!=null&&x.gameObject.activeInHierarchy);

    var ui=Bridge.Find(typeof(DailySettlementUI)).Cast<DailySettlementUI>().FirstOrDefault(x=>x!=null&&x.gameObject.activeInHierarchy);
    if(ui==null)return s;
    s.Open=true;
    var parent=uiParentField!=null?uiParentField.GetValue(ui) as GameObject:null;
    var loading=uiLoadingField!=null?uiLoadingField.GetValue(ui) as GameObject:null;
    bool loaded=(bool)uiBoolFields[0].GetValue(ui);
    bool gachaBusy=(bool)uiBoolFields[1].GetValue(ui);
    bool huntBusy=(bool)uiBoolFields[2].GetValue(ui);
    bool busy=(bool)uiBoolFields[4].GetValue(ui);
    s.Loading=loading!=null&&loading.activeSelf;
    s.Busy=busy||gachaBusy||huntBusy;
    s.Ready=loaded&&(parent==null||parent.activeSelf)&&!s.Loading&&!s.Busy;
    var bulkBtn=uiBulkButtonField!=null?uiBulkButtonField.GetValue(ui) as ButtonOnOffComponent:null;
    s.BulkEnabled=bulkBtn!=null&&bulkBtn.IsOn();

    var rows=routineRowsField.GetValue(ui) as IList;
    if(rows!=null){
     foreach(var row in rows){
      if(row==null)continue;
      int id=(int)rowIdField.GetValue(row);
      if(id<1||id>12)continue;
      int bit=1<<(id-1);
      if((bool)rowUnlockedField.GetValue(row))s.UnlockedMask|=bit;
      if((bool)rowCompletedField.GetValue(row))s.CompletedMask|=bit;
     }
    }
    var reg=registeredField.GetValue(ui) as IEnumerable;
    if(reg!=null){
     foreach(var item in reg){
      int id=Convert.ToInt32(item);
      if(id>=1&&id<=12)s.RegisteredMask|=1<<(id-1);
     }
    }
    if(!loaded)return s;

    bool hgReady,swReady;
    bool waitingHuntProgress=EnsureHuntProgressLoaded(ui,out hgReady,out swReady);
    s.HuntingGroundReady=hgReady;
    s.SkyWayReady=swReady;
    if(waitingHuntProgress){s.Loading=true;s.Ready=false;return s;}

    s.Hunts=CaptureHunts();
    s.CafeteriaCanCollect=MgmtCanCollect(ui,0);
    s.FishingCanCollect=MgmtCanCollect(ui,1);
    s.LifeHelperCanCollect=MgmtCanCollect(ui,2);
    var custArgs=new object[]{null};
    s.CustomerClaimable=(bool)helperCustomerMethod.Invoke(null,custArgs);
    s.CostumeFreeDraws=FreeDrawCount(ui,Define_GachaType.GtCostume);
    s.EquipmentFreeDraws=FreeDrawCount(ui,Define_GachaType.GtEquip);
    s.ContentTalentAble=HelperAble(0);
    s.ContentEvilCastleAble=HelperAble(1);
    s.ContentTotalWarAble=HelperAble(2);
    s.ContentSquareAble=HelperAble(3);
    s.MissionAble=HelperAble(4);
   }catch(Exception ex){
    s.Error=ex.GetBaseException().Message;
   }
   return s;
  }

  sealed class AuthorizedStep {
   public int RoutineId;
   public object RoutineValue;
   public HuntDispatchTable HuntTable;
   public int HuntCount;
  }

  static IEnumerator RunAuthorizedBulk(DailySettlementUI ui,List<AuthorizedStep> steps){
   var bulkRewards=bulkRewardsField.GetValue(ui) as IList;
   if(bulkRewards!=null)bulkRewards.Clear();
   uiBoolFields[3].SetValue(ui,false);
   var loading=uiLoadingField!=null?uiLoadingField.GetValue(ui) as GameObject:null;
   if(loading!=null)loading.SetActive(true);
   uiBoolFields[4].SetValue(ui,true);
   var huntDict=huntItemsField.GetValue(ui) as IDictionary;
   foreach(var step in steps){
    if((bool)uiBoolFields[3].GetValue(ui))break;
    bool finished=false;
    Action cb=delegate{finished=true;};
    onClickItemMethod.Invoke(ui,new object[]{step.RoutineValue,true,cb,step.HuntTable,step.HuntCount});
    while(!finished)yield return null;
    if(step.HuntTable!=null&&huntDict!=null&&huntDict.Contains(step.RoutineValue))huntDict.Remove(step.RoutineValue);
    unregisterMethod.Invoke(ui,new object[]{step.RoutineValue});
   }
   showBulkRewardsMethod.Invoke(ui,new object[]{bulkRewards});
   setDailySettlementMethod.Invoke(ui,new object[]{true});
  }

  internal static void Execute(Command c,UIBase baseUi){
   EnsureMeta();
   Require(metaReady,"DailySettlement metadata unavailable: "+metaError);
   var ui=baseUi as DailySettlementUI;
   Require(ui!=null,"DailySettlementUI required");
   var state=Capture();
   Require(string.IsNullOrEmpty(state.Error),"DailySettlement state unavailable: "+state.Error);
   Require(state.Open&&state.Ready&&!state.Loading&&!state.Busy&&!state.RewardPopupOpen,"DailySettlementUI not ready");
   Require(c.Items!=null&&c.Items.Length==9,"Invalid settlement_execute payload");

   int mask=c.Value;
   int riceRoutine=checked((int)c.Items[0]);
   int riceGroupId=checked((int)c.Items[1]);
   int riceId=checked((int)c.Items[2]);
   int riceCount=checked((int)c.Items[3]);
   int stoneGroupId=checked((int)c.Items[4]);
   int stoneId=checked((int)c.Items[5]);
   int stoneCount=checked((int)c.Items[6]);
   bool allowMissionPass=c.Items[7]==1;
   int torchCap=checked((int)c.Items[8]);

   var tables=AllHuntTables();
   HuntDispatchTable riceTable=null,stoneTable=null;
   if(riceCount>0){
    Require(riceRoutine>=1&&riceRoutine<=3&&(mask&(1<<(riceRoutine-1)))!=0,"Rice hunt routine not authorized");
    riceTable=tables.FirstOrDefault(r=>r!=null&&r.GroupId==riceGroupId&&r.Id==riceId);
    Require(riceTable!=null&&HuntAble(riceTable),"Selected rice hunt unavailable");
    int expectedTg=riceRoutine==1?0:(riceRoutine==2?1:2);
    Require(riceTable.TypeGroupId==expectedTg,"Rice hunt category mismatch");
    var bestRice=BestCandidate(riceRoutine,tables.Where(r=>r!=null&&r.TypeGroupId==expectedTg&&(riceRoutine!=1||r.PackId==riceTable.PackId)));
    Require(bestRice!=null&&bestRice.Able&&bestRice.GroupId==riceTable.GroupId&&bestRice.Id==riceTable.Id,"Selected rice hunt is not the highest sweepable difficulty");
    Require((long)riceCount*riceTable.ApPerTime<=state.FreeHuntingAp,"Rice hunt exceeds free hunting AP");
   }
   if(stoneCount>0){
    Require((mask&(1<<3))!=0,"Element hunt routine not authorized");
    stoneTable=tables.FirstOrDefault(r=>r!=null&&r.GroupId==stoneGroupId&&r.Id==stoneId);
    Require(stoneTable!=null&&HuntAble(stoneTable),"Selected stone hunt unavailable");
    Require(stoneTable.TypeGroupId>=3&&stoneTable.TypeGroupId<=7,"Stone hunt category mismatch");
    var bestStone=BestCandidate(4,tables.Where(r=>r!=null&&r.TypeGroupId==stoneTable.TypeGroupId));
    Require(bestStone!=null&&bestStone.Able&&bestStone.GroupId==stoneTable.GroupId&&bestStone.Id==stoneTable.Id,"Selected stone hunt is not the highest sweepable difficulty");
    long budget=Math.Min(state.FreeTorchLightAp,Math.Max(0,torchCap));
    Require((long)stoneCount*stoneTable.ApPerTime<=budget,"Stone hunt exceeds free torch budget");
   }

   var huntDict=huntItemsField.GetValue(ui) as IDictionary;
   if(huntDict!=null)huntDict.Clear();
   var regObj=registeredField.GetValue(ui);
   regObj.GetType().GetMethod("Clear").Invoke(regObj,null);

   var steps=new List<AuthorizedStep>();
   Action<int,HuntDispatchTable,int,object> addStep=(id,table,count,currency)=>{
    var rv=Enum.ToObject(routineEnum,id);
    if(table!=null){
     setSelectedHuntMethod.Invoke(ui,new object[]{rv,table});
     setBulkMethod.Invoke(ui,new object[]{rv,currency,count,table});
    }
    registerMethod.Invoke(ui,new object[]{rv});
    steps.Add(new AuthorizedStep{RoutineId=id,RoutineValue=rv,HuntTable=table,HuntCount=count});
   };

   if(riceCount>0)addStep(riceRoutine,riceTable,riceCount,freeHuntCurrency);
   if(stoneCount>0)addStep(4,stoneTable,stoneCount,freeTorchCurrency);
   if((mask&(1<<4))!=0&&state.CafeteriaCanCollect)addStep(5,null,0,null);
   if((mask&(1<<5))!=0&&state.CustomerClaimable)addStep(6,null,0,null);
   if((mask&(1<<6))!=0&&state.FishingCanCollect)addStep(7,null,0,null);
   if((mask&(1<<7))!=0&&state.LifeHelperCanCollect)addStep(8,null,0,null);
   bool wantGacha=((mask&(1<<8))!=0||(mask&(1<<9))!=0)&&(state.CostumeFreeDraws+state.EquipmentFreeDraws>0);
   if(wantGacha){
    int gachaRoutine=state.CostumeFreeDraws>0?9:10;
    addStep(gachaRoutine,null,0,null);
   }
   bool contentClaimable=state.ContentTalentAble||state.ContentEvilCastleAble||state.ContentTotalWarAble||state.ContentSquareAble;
   if((mask&(1<<10))!=0&&contentClaimable)addStep(11,null,0,null);
   if(allowMissionPass&&(mask&(1<<11))!=0&&state.MissionAble&&steps.Count==0)addStep(12,null,0,null);

   Require(steps.Count>0,"No claimable authorized settlement items");
   steps.Sort((a,b)=>a.RoutineId.CompareTo(b.RoutineId));

   if(allowMissionPass){
    var bulkBtn=uiBulkButtonField!=null?uiBulkButtonField.GetValue(ui) as ButtonOnOffComponent:null;
    Require(bulkBtn!=null&&bulkBtn.IsOn(),"DailySettlement bulk button not enabled");
    var btnGo=bulkBtn.GetVisibleButtonObject()??bulkBtn.gameObject;
    Require(btnGo!=null,"DailySettlement bulk button object unavailable");
    ui.OnClickUI(btnGo);
   }else{
    ui.StartCoroutine(RunAuthorizedBulk(ui,steps));
   }
  }
 }
}
