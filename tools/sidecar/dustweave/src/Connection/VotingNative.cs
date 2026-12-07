using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using Proto.Design.common;
using Proto.Net;
using UnityEngine;
using UnityEngine.UI;
namespace BD2Daily.Live {
 [DataContract] internal sealed class VotingCandidateState {
  [DataMember] public int CandidateId,UniqueCharId,MyRoundVotes,MyTotalVotes;
  [DataMember] public bool VotedNormalToday;
 }
 [DataContract] internal sealed class VotingMissionState {
  [DataMember] public int Id,GroupId,ConditionType,ConditionSubType,RewardType,RewardId,RewardCount;
  [DataMember] public long Value,Required;
  [DataMember] public bool Complete,Claimable;
 }
 [DataContract] internal sealed class VotingCountRewardState {
  [DataMember] public int Id,RoundId,RequiredCount;
  [DataMember] public bool Claimed;
 }
 [DataContract] internal sealed class VotingPopupState {
  [DataMember] public bool Open,CanAfford,IsNormalMode,SliderActive;
  [DataMember] public int CandidateId,UniqueCharId,ItemId,ItemCost,SliderCount,SliderMax;
 }
 [DataContract] internal sealed class VotingState {
  [DataMember] public bool Active,Unlocked,InfoLoaded,Ended,InResultPeriod,InAggregation,InVotingWindow,IsFinalRound;
  [DataMember] public bool MainOpen,VotingOpen,MissionOpen,RewardOpen,RankingOpen;
  [DataMember] public bool MenuButtonVisible,MainVoteEnabled,MainMissionRedDot,MissionAllClaimable;
  [DataMember] public int EventId,ScheduleId,CurrentRound,RoundType,MissionGroupId;
  [DataMember] public int NormalTicketItemId,NormalTicketItemType,NormalTicketCost;
  [DataMember] public int AdditionalTicketItemId,AdditionalTicketItemType,AdditionalTicketCost;
  [DataMember] public long NormalTicketBalance,AdditionalTicketBalance,ServerNowUnix,NextRoundStartUnix;
  [DataMember] public int MyCurrentRoundVotes,MyTotalVotes;
  [DataMember] public VotingCandidateState[] Candidates=new VotingCandidateState[0];
  [DataMember] public VotingMissionState[] Missions=new VotingMissionState[0];
  [DataMember] public VotingCountRewardState[] CountRewards=new VotingCountRewardState[0];
  [DataMember] public VotingPopupState Popup=new VotingPopupState();
 }
 internal static class VotingNative {
  const BindingFlags AnyStatic=BindingFlags.Static|BindingFlags.Public|BindingFlags.NonPublic;
  const BindingFlags DeclaredInstance=BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.DeclaredOnly;
  static readonly Assembly gameAsm=typeof(UIBase).Assembly;

  static readonly Lazy<MethodInfo> scheduleByTypeMethod=new Lazy<MethodInfo>(()=>
   typeof(ὧὫὫὠὪὫὯὢὩὮὤ).GetMethods(AnyStatic)
    .FirstOrDefault(m=>m.ReturnType==typeof(EventScheduleDBInfo)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType==typeof(Define_EventType)));

  static readonly Lazy<FieldInfo> eventMissionListField=new Lazy<FieldInfo>(()=>
   typeof(ὢὮὥὡὩὥὧὨὥὢὢ).GetFields(AnyStatic)
    .FirstOrDefault(f=>f.FieldType==typeof(List<EventMissionDBInfo>)));

  sealed class TableAccessor {
   public MethodInfo GetEvent,GetCandidates,GetRounds,GetCountRewards;
  }
  static readonly Lazy<TableAccessor> tables=new Lazy<TableAccessor>(()=>{
   foreach(var t in SafeTypes()){
    var ms=t.GetMethods(AnyStatic);
    var getEvent=ms.FirstOrDefault(m=>m.ReturnType==typeof(VotingEventTable)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType==typeof(int));
    if(getEvent==null)continue;
    return new TableAccessor{
     GetEvent=getEvent,
     GetCandidates=ms.FirstOrDefault(m=>m.ReturnType==typeof(List<VotingCandidateTable>)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType==typeof(int)),
     GetRounds=ms.FirstOrDefault(m=>m.ReturnType==typeof(List<VotingRoundTable>)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType==typeof(int)),
     GetCountRewards=ms.FirstOrDefault(m=>m.ReturnType==typeof(List<VotingCountRewardTable>)&&m.GetParameters().Length==1&&m.GetParameters()[0].ParameterType==typeof(int))
    };
   }
   return null;
  });

  sealed class ManagerAccessor {
   public FieldInfo CurrentRound,CandidateIds,NormalVotedIds,VoteInfo,RewardInfo,RoundSchedules;
   public MethodInfo RequestInfo;
  }
  static readonly Lazy<ManagerAccessor> manager=new Lazy<ManagerAccessor>(()=>{
   foreach(var t in SafeTypes()){
    var fs=t.GetFields(AnyStatic).OrderBy(f=>f.MetadataToken).ToArray();
    var sched=fs.FirstOrDefault(f=>f.FieldType==typeof(List<CharVoteRoundScheduleDBInfo>));
    var votes=fs.FirstOrDefault(f=>f.FieldType==typeof(List<CharVoteUserDBInfo>));
    var rewards=fs.FirstOrDefault(f=>f.FieldType==typeof(List<CharVoteCountRewardDBInfo>));
    if(sched==null||votes==null||rewards==null)continue;
    var intFields=fs.Where(f=>f.FieldType==typeof(int)).ToArray();
    var intLists=fs.Where(f=>f.FieldType==typeof(List<int>)).ToArray();
    var req=t.GetMethods(AnyStatic).FirstOrDefault(m=>m.ReturnType==typeof(void)&&m.GetParameters().Length==2&&m.GetParameters()[0].ParameterType==typeof(Action)&&m.GetParameters()[1].ParameterType==typeof(bool));
    if(intFields.Length<1||intLists.Length<3)continue;
    return new ManagerAccessor{
     CurrentRound=intFields[0],
     CandidateIds=intLists[0],
     NormalVotedIds=intLists[2],
     VoteInfo=votes,
     RewardInfo=rewards,
     RoundSchedules=sched,
     RequestInfo=req
    };
   }
   return null;
  });

  static readonly FieldInfo[] popupIntFields=typeof(CharacterVotingPopupUI).GetFields(DeclaredInstance).Where(f=>f.FieldType==typeof(int)).OrderBy(f=>f.MetadataToken).ToArray();
  static readonly FieldInfo[] popupBoolFields=typeof(CharacterVotingPopupUI).GetFields(DeclaredInstance).Where(f=>f.FieldType==typeof(bool)).OrderBy(f=>f.MetadataToken).ToArray();
  static readonly FieldInfo sliderField=typeof(SliderSelectCount).GetField("_sliderCount",DeclaredInstance);

  static Type[] SafeTypes(){
   try{return gameAsm.GetTypes();}
   catch(ReflectionTypeLoadException ex){return ex.Types.Where(t=>t!=null).ToArray();}
  }

  static object GetField(object obj,string name){
   if(obj==null)return null;
   for(var t=obj.GetType();t!=null;t=t.BaseType){
    var f=t.GetField(name,DeclaredInstance);
    if(f!=null)return f.GetValue(obj);
   }
   return null;
  }

  static GameObject AsGameObject(object value){
   var go=value as GameObject;if(go!=null)return go;
   var c=value as Component;return c==null?null:c.gameObject;
  }

  static bool ButtonOn(object owner,string name){
   var b=GetField(owner,name) as ButtonOnOffComponent;
   return b!=null&&b.gameObject.activeInHierarchy&&b.IsOn();
  }

  static EventScheduleDBInfo ActiveSchedule(){
   var method=scheduleByTypeMethod.Value;
   if(method==null)return null;
   try{return method.Invoke(null,new object[]{Define_EventType.EventCharVote}) as EventScheduleDBInfo;}
   catch{return null;}
  }

  static VotingPopupState CapturePopup(CharacterVotingPopupUI popup){
   var p=new VotingPopupState();
   if(popup==null)return p;
   p.Open=true;
   if(popupIntFields.Length>=6){
    p.CandidateId=(int)popupIntFields[1].GetValue(popup);
    p.UniqueCharId=(int)popupIntFields[2].GetValue(popup);
    p.ItemId=(int)popupIntFields[3].GetValue(popup);
    p.ItemCost=(int)popupIntFields[5].GetValue(popup);
   }
   if(popupBoolFields.Length>=2){
    p.CanAfford=(bool)popupBoolFields[0].GetValue(popup);
    p.IsNormalMode=(bool)popupBoolFields[1].GetValue(popup);
   }
   var slider=GetField(popup,"_slideAutoCount") as SliderSelectCount;
   if(slider!=null){
    p.SliderActive=slider.IsActive();
    var unitySlider=sliderField==null?null:sliderField.GetValue(slider) as Slider;
    if(unitySlider!=null){
     p.SliderCount=Math.Max(1,(int)Math.Round(unitySlider.value));
     p.SliderMax=Math.Max(0,(int)Math.Round(unitySlider.maxValue));
    }else p.SliderCount=1;
   }else p.SliderCount=1;
   return p;
  }

  internal static VotingState Capture(){
   var s=new VotingState();
   var timer=ὫὨὪὠὢὨὮὤὩὤὮ.ὠὥὬὪὮὬὢὨὬὮὫ;
   if(timer!=null)s.ServerNowUnix=timer.DateTimeToUnixTimestamp(timer.Now());
   s.Unlocked=ὣὡὧὡὦὣὣὬὨὪὫ.ὦὤὡὧὯὠὬὬὦὣὭ(Define_ContentOpenType.ContentUnlockCharVote,1);

   var menu=Bridge.Find(typeof(MenuUI)).Cast<MenuUI>().FirstOrDefault();
   var mainUi=Bridge.Find(typeof(CharacterVotingMainUI)).Cast<CharacterVotingMainUI>().FirstOrDefault();
   var voteUi=Bridge.Find(typeof(CharacterVotingUI)).Cast<CharacterVotingUI>().FirstOrDefault();
   var missionUi=Bridge.Find(typeof(CharacterVotingMissionPopupUI)).Cast<CharacterVotingMissionPopupUI>().FirstOrDefault();
   var rewardUi=Bridge.Find(typeof(CharacterVotingRewardPopupUI)).Cast<CharacterVotingRewardPopupUI>().FirstOrDefault();
   var rankingUi=Bridge.Find(typeof(CharacterVotingRankingUI)).Cast<CharacterVotingRankingUI>().FirstOrDefault();
   var popupUi=Bridge.Find(typeof(CharacterVotingPopupUI)).Cast<CharacterVotingPopupUI>().FirstOrDefault();

   s.MainOpen=mainUi!=null;
   s.VotingOpen=voteUi!=null;
   s.MissionOpen=missionUi!=null;
   s.RewardOpen=rewardUi!=null;
   s.RankingOpen=rankingUi!=null;
   s.Popup=CapturePopup(popupUi);

   if(menu!=null){
    var btn=GetField(menu,"_characterVotingButton") as Component;
    s.MenuButtonVisible=btn!=null&&btn.gameObject.activeInHierarchy;
   }
   if(mainUi!=null){
    s.MainVoteEnabled=ButtonOn(mainUi,"_btnVote");
    var issue=GetField(mainUi,"_objIssueMission") as GameObject;
    s.MainMissionRedDot=issue!=null&&issue.activeInHierarchy;
   }else if(voteUi!=null){
    var issue=GetField(voteUi,"_objIssueMission") as GameObject;
    s.MainMissionRedDot=issue!=null&&issue.activeInHierarchy;
   }
   if(missionUi!=null)s.MissionAllClaimable=ButtonOn(missionUi,"_btnAllGet");

   var schedule=ActiveSchedule();
   if(schedule==null)return s;
   s.ScheduleId=schedule.Id;
   s.EventId=schedule.EventId;
   s.Active=s.ServerNowUnix>=schedule.StartDate&&s.ServerNowUnix<schedule.EndDate;
   if(!s.Active||!s.Unlocked)return s;

   var ta=tables.Value;
   if(ta==null||ta.GetEvent==null)return s;
   VotingEventTable ev=null;
   try{ev=ta.GetEvent.Invoke(null,new object[]{schedule.EventId}) as VotingEventTable;}catch{return s;}
   if(ev==null)return s;

   s.NormalTicketItemId=ev.NormalVoteTicketItemId;
   s.NormalTicketItemType=ev.NormalVoteTicketItemType;
   s.NormalTicketCost=Math.Max(1,ev.NormalVoteTicketItemCount);
   s.AdditionalTicketItemId=ev.AdditionalVoteTicketItemId;
   s.AdditionalTicketItemType=ev.AdditionalVoteTicketItemType;
   s.AdditionalTicketCost=Math.Max(1,ev.AdditionalVoteTicketItemCount);
   s.NormalTicketBalance=ὣὡὧὡὦὣὣὬὨὪὫ.ὧὮὢὬὢὬὠὥὡὡὬ((ὥὯὯὠὣὪὦὢὫὠὮ)ev.NormalVoteTicketItemType,ev.NormalVoteTicketItemId);
   s.AdditionalTicketBalance=ὣὡὧὡὦὣὣὬὨὪὫ.ὧὮὢὬὢὬὠὥὡὡὬ((ὥὯὯὠὣὪὦὢὫὠὮ)ev.AdditionalVoteTicketItemType,ev.AdditionalVoteTicketItemId);

   var mgr=manager.Value;
   List<int> activeCandidateIds=null,normalVotedIds=null;
   List<CharVoteUserDBInfo> voteInfos=null;
   List<CharVoteCountRewardDBInfo> rewardInfos=null;
   List<CharVoteRoundScheduleDBInfo> roundSchedules=null;
   if(mgr!=null){
    s.CurrentRound=(int)mgr.CurrentRound.GetValue(null);
    activeCandidateIds=mgr.CandidateIds.GetValue(null) as List<int>;
    normalVotedIds=mgr.NormalVotedIds.GetValue(null) as List<int>;
    voteInfos=mgr.VoteInfo.GetValue(null) as List<CharVoteUserDBInfo>;
    rewardInfos=mgr.RewardInfo.GetValue(null) as List<CharVoteCountRewardDBInfo>;
    roundSchedules=mgr.RoundSchedules.GetValue(null) as List<CharVoteRoundScheduleDBInfo>;
   }
   s.InfoLoaded=s.CurrentRound>0||(roundSchedules!=null&&roundSchedules.Count>0);

   List<VotingRoundTable> rounds=null;
   if(ta.GetRounds!=null)try{rounds=ta.GetRounds.Invoke(null,new object[]{ev.VotingRoundGroupId}) as List<VotingRoundTable>;}catch{}
   var roundById=(rounds??new List<VotingRoundTable>()).ToDictionary(r=>r.Id);
   if(roundById.TryGetValue(s.CurrentRound,out var curRoundTable))s.RoundType=curRoundTable.RoundType;
   s.IsFinalRound=s.RoundType==3;

   long maxVotingEnd=0,resultStart=0,resultEnd=0;
   CharVoteRoundScheduleDBInfo curSched=null,nextSched=null;
   if(roundSchedules!=null&&roundSchedules.Count>0){
    foreach(var rs in roundSchedules){
     if(rs==null)continue;
     if(rs.Round==s.CurrentRound)curSched=rs;
     if(rs.Round==s.CurrentRound+1)nextSched=rs;
     if(roundById.TryGetValue(rs.Round,out var rt)){
      if(rt.RoundType==1||rt.RoundType==3){if(rs.EndTime>maxVotingEnd)maxVotingEnd=rs.EndTime;}
      else if(rt.RoundType==2&&resultStart==0){resultStart=rs.StartTime;resultEnd=rs.EndTime;}
     }
    }
    if(nextSched==null&&curSched!=null){
     nextSched=roundSchedules.Where(r=>r!=null&&r.StartTime>curSched.EndTime).OrderBy(r=>r.StartTime).FirstOrDefault();
    }
   }
   s.InResultPeriod=s.RoundType==2||(resultStart>0&&s.ServerNowUnix>=resultStart&&(resultEnd<=0||s.ServerNowUnix<resultEnd));
   s.Ended=s.InResultPeriod||(maxVotingEnd>0&&s.ServerNowUnix>=maxVotingEnd)||s.ServerNowUnix>=schedule.EndDate;
   if(!s.Ended&&curSched!=null&&s.ServerNowUnix>=curSched.EndTime&&nextSched!=null&&s.ServerNowUnix<nextSched.StartTime){
    s.InAggregation=true;
    s.NextRoundStartUnix=nextSched.StartTime;
   }
   s.InVotingWindow=s.InfoLoaded&&!s.Ended&&!s.InAggregation&&(s.RoundType==1||s.RoundType==3)&&(curSched==null||(s.ServerNowUnix>=curSched.StartTime&&s.ServerNowUnix<curSched.EndTime));

   // Candidates for current round (filtering by advancing CandidateId list when present, matching CharacterVotingUI).
   List<VotingCandidateTable> candTables=null;
   if(ta.GetCandidates!=null)try{candTables=ta.GetCandidates.Invoke(null,new object[]{ev.VotingCandidateGroupId}) as List<VotingCandidateTable>;}catch{}
   var activeSet=activeCandidateIds!=null&&activeCandidateIds.Count>0?new HashSet<int>(activeCandidateIds):null;
   var normalSet=new HashSet<int>(normalVotedIds??new List<int>());
   var myRoundVotes=new Dictionary<int,int>();
   var myTotalVotes=new Dictionary<int,int>();
   if(voteInfos!=null){
    foreach(var vi in voteInfos){
     if(vi==null)continue;
     s.MyTotalVotes+=vi.TotalCount;
     int cur;myTotalVotes.TryGetValue(vi.CandidateId,out cur);myTotalVotes[vi.CandidateId]=cur+vi.TotalCount;
     if(vi.Round==s.CurrentRound){
      s.MyCurrentRoundVotes+=vi.TotalCount;
      int rc;myRoundVotes.TryGetValue(vi.CandidateId,out rc);myRoundVotes[vi.CandidateId]=rc+vi.TotalCount;
     }
    }
   }
   if(candTables!=null){
    var list=new List<VotingCandidateState>();
    foreach(var ct in candTables){
     if(ct==null)continue;
     if(activeSet!=null&&!activeSet.Contains(ct.Id))continue;
     int rv,tv;myRoundVotes.TryGetValue(ct.Id,out rv);myTotalVotes.TryGetValue(ct.Id,out tv);
     list.Add(new VotingCandidateState{
      CandidateId=ct.Id,UniqueCharId=ct.UniqueCharId,
      MyRoundVotes=rv,MyTotalVotes=tv,
      VotedNormalToday=normalSet.Contains(ct.Id)
     });
    }
    s.Candidates=list.ToArray();
   }

   // Voting missions for current round group (same index logic as VoteHelper: [1] for finals, [0] otherwise).
   if(ev.VotingEventMissionGroupId!=null&&ev.VotingEventMissionGroupId.Count>0){
    int idx=(s.IsFinalRound&&ev.VotingEventMissionGroupId.Count>1)?1:0;
    s.MissionGroupId=ev.VotingEventMissionGroupId[idx];
    try{
     var emg=ὮὦὮὣὥὢὠὫὭὫὭ.ὡὨὩὩὡὤὩὤὯὧὭ(s.MissionGroupId);
     if(emg!=null&&emg.MissionGroupId!=null){
      var dbList=eventMissionListField.Value==null?null:eventMissionListField.Value.GetValue(null) as List<EventMissionDBInfo>;
      var rows=new List<VotingMissionState>();
      foreach(var mgid in emg.MissionGroupId){
       var mids=ὮὦὮὣὥὢὠὫὭὫὭ.ὯὧὠὠὥὫὡὫὤὧὥ(mgid);
       if(mids==null)continue;
       foreach(var mid in mids){
        var mt=ὮὦὮὣὥὢὠὫὭὫὭ.ὢὦὩὩὢὪὫὯὫὯὩ(mid);
        if(mt==null)continue;
        EventMissionDBInfo db=null;
        if(dbList!=null){
         db=dbList.FirstOrDefault(x=>x!=null&&x.EventId==s.MissionGroupId&&x.Id==mid)
          ??dbList.FirstOrDefault(x=>x!=null&&x.Id==mid);
        }
        long val=db==null?0:db.Value;
        bool complete=db!=null&&db.IsComplete;
        rows.Add(new VotingMissionState{
         Id=mid,GroupId=mgid,
         ConditionType=mt.ConditionType,ConditionSubType=mt.ConditionSubType,
         RewardType=mt.RewardType,RewardId=mt.RewardId,RewardCount=mt.RewardCount,
         Value=val,Required=mt.ConditionValue,
         Complete=complete,Claimable=!complete&&val>=mt.ConditionValue
        });
       }
      }
      s.Missions=rows.ToArray();
     }
    }catch{}
   }

   // Cumulative vote-count rewards.
   List<VotingCountRewardTable> rewardTables=null;
   if(ta.GetCountRewards!=null)try{rewardTables=ta.GetCountRewards.Invoke(null,new object[]{ev.VotingCountRewardGroupId}) as List<VotingCountRewardTable>;}catch{}
   if(rewardTables!=null){
    var claimedSet=new HashSet<int>((rewardInfos??new List<CharVoteCountRewardDBInfo>()).Where(x=>x!=null).Select(x=>x.RewardId));
    s.CountRewards=rewardTables.Where(r=>r!=null).Select(r=>new VotingCountRewardState{
     Id=r.Id,RoundId=r.VotingRoundId,RequiredCount=r.VotingCount,Claimed=claimedSet.Contains(r.Id)
    }).ToArray();
   }
   return s;
  }

  internal static void Dispatch(Command c,UIBase owner){
   if(c.Kind=="voting_refresh"){
    var menu=(MenuUI)owner;
    var btn=GetField(menu,"_characterVotingButton") as MenuUI_CharacterVotingButton;
    if(btn!=null)btn.SetCharacterVoting();
    else{
     var mgr=manager.Value;
     if(mgr!=null&&mgr.RequestInfo!=null)mgr.RequestInfo.Invoke(null,new object[]{null,false});
    }
    ὢὮὥὡὩὥὧὨὥὢὢ.ὣὮὢὩὤὯὬὯὩὪὣ();
    return;
   }
   var state=Capture();
   if(c.Kind=="voting_open"){
    var menu=(MenuUI)owner;
    if(!state.Active||!state.Unlocked||state.Ended||state.InResultPeriod||state.InAggregation)
     throw new InvalidOperationException("Voting event is not open for voting");
    var btn=GetField(menu,"_characterVotingButton") as MenuUI_CharacterVotingButton;
    if(btn==null||!btn.gameObject.activeInHierarchy)throw new InvalidOperationException("Voting button unavailable on MenuUI");
    if(!btn.OnClickUI(btn.gameObject))throw new InvalidOperationException("Voting button rejected click");
    return;
   }
   if(c.Kind=="voting_open_missions"){
    GameObject go=AsGameObject(GetField(owner,"_btnMission"));
    if(go==null||!go.activeInHierarchy)throw new InvalidOperationException("Voting mission button unavailable");
    owner.OnClickUI(go);
    return;
   }
   if(c.Kind=="voting_claim_missions"){
    var popup=(CharacterVotingMissionPopupUI)owner;
    var btn=GetField(popup,"_btnAllGet") as ButtonOnOffComponent;
    if(btn==null||!btn.gameObject.activeInHierarchy||!btn.IsOn())throw new InvalidOperationException("No claimable voting missions");
    popup.OnClickUI(btn.gameObject);
    return;
   }
   if(c.Kind=="voting_open_board"){
    var main=(CharacterVotingMainUI)owner;
    var btn=GetField(main,"_btnVote") as ButtonOnOffComponent;
    if(btn==null||!btn.gameObject.activeInHierarchy||!btn.IsOn())throw new InvalidOperationException("Voting board button disabled");
    main.OnClickUI(btn.gameObject);
    return;
   }
   if(c.Kind=="voting_open_candidate"){
    var voting=(CharacterVotingUI)owner;
    if(!state.InVotingWindow)throw new InvalidOperationException("Voting round is not active");
    if(!state.Candidates.Any(x=>x.UniqueCharId==c.Value))throw new InvalidOperationException("Candidate not eligible in current round");
    voting.OpenVotePopup(c.Value);
    return;
   }
   if(c.Kind=="voting_set_count"){
    var popup=(CharacterVotingPopupUI)owner;
    if(!state.Popup.Open||state.Popup.IsNormalMode||!state.Popup.SliderActive)throw new InvalidOperationException("Voting count slider unavailable");
    if(c.Value<1||c.Value>state.Popup.SliderMax)throw new InvalidOperationException("Requested vote count out of range");
    var slider=GetField(popup,"_slideAutoCount") as SliderSelectCount;
    if(slider==null||!slider.IsActive())throw new InvalidOperationException("Voting count slider missing");
    slider.SetCountByMinMax(c.Value);
    return;
   }
   if(c.Kind=="voting_confirm"){
    var popup=(CharacterVotingPopupUI)owner;
    if(!state.Popup.Open||!state.Popup.CanAfford)throw new InvalidOperationException("Voting confirmation unavailable or insufficient tickets");
    int expectedCand=(int)c.Items[0],expectedChar=(int)c.Items[1],expectedCount=(int)c.Items[2],expectedType=(int)c.Items[3];
    int actualType=state.Popup.IsNormalMode?0:1;
    int actualCount=state.Popup.IsNormalMode?1:state.Popup.SliderCount;
    if(state.Popup.CandidateId!=expectedCand||state.Popup.UniqueCharId!=expectedChar||actualType!=expectedType||actualCount!=expectedCount)
     throw new InvalidOperationException("Voting popup target or count changed before confirmation");
    var btn=GetField(popup,"_btnVote") as GameObject;
    if(btn==null||!btn.activeInHierarchy)throw new InvalidOperationException("Vote confirm button missing");
    popup.OnClickUI(btn);
    return;
   }
   throw new InvalidOperationException("Unsupported voting command: "+c.Kind);
  }
 }
}
