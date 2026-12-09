using System;
using System.Linq;
using System.Collections.Generic;
using System.Runtime.Serialization;
using UnityEngine;
using gamfs;
using Proto.Design.pack1;
namespace BD2Daily.Live {
 // A bounded movement owner. Pickup remains the game's own collision/network
 // operation; this component never changes reward state or calls pickup directly.
 internal static class FieldPotNative {
  [DataContract] internal sealed class Entry { [DataMember]public int Map,Id,Reset; }
  [DataContract] internal sealed class Pot {
   [DataMember]public int Id,Instance;
   [DataMember]public bool Active,Alive,Reachable;
   [DataMember]public bool? ContactReady;
   [DataMember]public double? Distance;
   [DataMember]public string Reason;
  }
  [DataContract] internal sealed class Snapshot {
   [DataMember]public int Pack,Map,Target,ApproachChanges;
   [DataMember]public string CommandId,Status,Error;
   [DataMember]public bool Running,DashSent,CanDash,NetworkBusy,StealthActive,NativeForcedMove;
   [DataMember]public Pot[] Pots;
   [DataMember]public FieldRoutePilot.State Navigation;
  }
  static int catalogPack;static Entry[] catalog;
  static Entry[] Catalog(int pack){
   if(catalog!=null&&catalogPack==pack)return catalog;
   var raw=Singleton<RawDataManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
   var groups=raw.GetTableList<FieldRewardObjectGroupTable>(ὯὭὣὩὩὦὬὢὯὩὪ.DB_PACK,"FieldRewardObjectGroupTable",pack).Where(g=>g.Type==5&&g.ResetType!=2).ToDictionary(g=>g.Id);
   catalog=raw.GetTableList<FieldRewardObjectTable>(ὯὭὣὩὩὦὬὢὯὩὪ.DB_PACK,"FieldRewardObjectTable",pack)
    .Where(r=>groups.ContainsKey(r.FieldObjectGroupId)).Select(r=>new Entry{Map=r.MapId,Id=r.Id,Reset=groups[r.FieldObjectGroupId].ResetType}).ToArray();
   catalogPack=pack;return catalog;
  }
  static FieldRewardObjectController[] Objects(int pack,int map){
   var ids=new HashSet<int>(Catalog(pack).Select(e=>e.Id));
   return UnityEngine.Object.FindObjectsOfType<FieldRewardObjectController>(true).Where(p=>p!=null&&p.gameObject.scene.name==Bridge.CurrentFrame.Scene
    &&ids.Contains(p.ὪὬὣὧὥὨὦὯὨὮὬ)&&!FieldPotRules.Excluded(pack,map,p.ὪὬὣὧὥὨὦὯὨὮὬ)).ToArray();
  }
  static Pot Read(FieldRewardObjectController p,FieldExclusion[] elites){
   if(!p.ὪὤὦὬὭὪὯὫὦὠὫ)return new Pot{Id=p.ὪὬὣὧὥὨὦὯὨὮὬ,Instance=p.GetInstanceID(),Active=p.gameObject.activeInHierarchy,Alive=false,Reason="",Distance=0};
   Vector3 point;float distance;string error;bool reachable=CollectionProgressNative.TryApproach(p,out point,out distance,out error,elites:elites);
   return new Pot{Id=p.ὪὬὣὧὥὨὦὯὨὮὬ,Instance=p.GetInstanceID(),Active=p.gameObject.activeInHierarchy,Alive=p.ὪὤὦὬὭὪὯὫὦὠὫ,Reachable=reachable,Reason=error,
    ContactReady=ContactReady(p),Distance=!reachable||float.IsInfinity(distance)||float.IsNaN(distance)?(double?)null:distance};
  }
  internal static bool? ContactReady(FieldRewardObjectController pot){
   var circle=pot.GetComponent<CircleSectorCollider>();
   var player=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὪὨὯὢὫὮὨὩὮὡὬ;
   // The native pickup area, including its height/sector rules, is the authority.
   // A stopped agent can be inside it without reaching the sampled point exactly.
   if(!pot.gameObject.activeInHierarchy||!pot.ὪὤὦὬὭὪὯὫὦὠὫ)return false;
   if(circle==null)return null; // No native predicate: retain conservative legacy arrival.
   // A solid corridor to the model pivot is not the game's pickup condition.
   // Native contact can succeed beside/through scenery; let the game decide
   // the dash result rather than rejecting it from a speculative physics cast.
   return circle.isActiveAndEnabled&&circle.IsDetectionInCollisionArea(player.transform.position);
  }
  internal static bool TryContactApproach(FieldObjectBase target,Command c,Func<Vector3,bool> accept,out Vector3 point,out float distance,out string reason){
   point=Vector3.zero;distance=float.PositiveInfinity;reason="pot_context_changed";
   var pot=target as FieldRewardObjectController;
   var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var map=field.ὮὬὬὮὠὮὪὠὧὩὪ;
   if(c.Items==null||c.Items.Length!=4||c.Items[0]!=map.PackId||c.Items[1]!=map.Id||c.Items[3]<0||c.Items[3]>2
    ||pot==null||pot.ὪὬὣὧὥὨὦὯὨὮὬ!=c.Items[2]||!Objects(map.PackId,map.Id).Contains(pot))return false;
   var origin=field.ὪὨὯὢὫὮὨὩὮὡὬ.transform.position;
   var last=FieldRoutePilot.Capture().Goal;
   Vector3? rejected=last!=null&&last.Length==3?new Vector3(last[0],last[1],last[2]):(Vector3?)null;
   return CollectionProgressNative.TryApproach(pot,out point,out distance,out reason,accept:p=>{
    if(accept!=null&&!accept(p))return false;
    if(c.Items[3]==0)return true;
    // A new walk starts at the real current position. Near a blocked endpoint,
    // choose another part of the contact area rather than resending that point.
    if(HorizontalDistance(p,origin)<.4f)return false;
    return !rejected.HasValue||c.Items[3]==1&&HorizontalDistance(origin,rejected.Value)>1.3f
     ||HorizontalDistance(p,rejected.Value)>.6f;
   });
  }
  static bool Stealth(){return TalentSkillManager.ὪὫὢὨὯὭὦὪὦὨὣ.IsTalentSkillDurationing(ὪὯὯὢὨὮὨὠὥὤὬ.Stealth);}
  static bool Forced(){var m=Bridge.Find(typeof(FieldMonsterController)).Cast<FieldMonsterController>().FirstOrDefault();return m!=null&&m.IsProcessingForceMoveWhenOtherEncountMonster();}
  const float arrivalTolerance=.6f;
  static float RunupDistance(){
   var player=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὪὨὯὢὫὮὨὩὮὡὬ;
   var body=SquareRoutePilot.MovementBody(player.ὭὦὫὤὮὧὦὡὨὤὢ);
   float radius=body==null?.24f:body.radius*Math.Max(Math.Abs(body.transform.lossyScale.x),Math.Abs(body.transform.lossyScale.z));
   return Math.Max(.75f,radius*2+.15f);
  }
  static float HorizontalDistance(Vector3 a,Vector3 b){var delta=a-b;delta.y=0;return delta.magnitude;}
  static bool HasRunup(Vector3 from,FieldRewardObjectController pot,float margin=0){
   float distance=HorizontalDistance(from,pot.transform.position);
   return !float.IsNaN(distance)&&!float.IsInfinity(distance)&&distance>=RunupDistance()+margin;
  }
  static bool CrossesPickupArea(Vector3 from,FieldRewardObjectController pot){
   var circle=pot.GetComponent<CircleSectorCollider>();if(circle==null||!circle.isActiveAndEnabled)return true;
   var delta=from-circle.transform.position;delta.y=0;
   var contact=circle.transform.position+delta.normalized*Math.Min(.25f,circle.ὬὦὭὦὢὢὩὬὠὡὯ*.5f);contact.y=from.y;
   // A dash is horizontal: retain the native height/sector rules even though
   // its launch point may now be outside the pickup radius.
   return circle.IsDetectionInCollisionArea(contact);
  }
  // Walking into a pickup area is sufficient for ordinary drops, but not for
  // a collision dash. A previous pot can leave us at the next pot's pivot.
  // Choose reachable ground with a real run-up, including room for navigation
  // to stop short. Observation only samples paths; it never enables the agent.
  static readonly System.Reflection.PropertyInfo moveAreaMask=typeof(MoveController).GetProperty("ὤὥὮὬὡὣὮὢὪὧὨ",System.Reflection.BindingFlags.Instance|System.Reflection.BindingFlags.NonPublic);
  static bool TryApproach(FieldRewardObjectController pot,int side,out Vector3 point,out float distance,out string reason,Func<Vector3,bool> accept=null,Vector3? previousLaunch=null){
   point=Vector3.zero;distance=float.PositiveInfinity;reason="pot_runup_unreachable";
   var player=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὪὨὯὢὫὮὨὩὮὡὬ;
   var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;var agent=move.ὢὮὡὭὢὥὠὧὧὯὬ;
   int mask=(int)moveAreaMask.GetValue(move,null);
   UnityEngine.AI.NavMeshHit start;
   if(!UnityEngine.AI.NavMesh.SamplePosition(player.transform.position,out start,(agent==null?1.1f:agent.height)*2,mask)){reason="player_off_navigation";return false;}
   var center=pot.transform.position;var from=player.transform.position;
   float radius=RunupDistance()+arrivalTolerance+.1f;
   float angle=side==0?(float)Math.Atan2(from.z-center.z,from.x-center.x):(side-1)*Mathf.PI/8;
   if(previousLaunch.HasValue){var last=previousLaunch.Value-center;angle=(float)Math.Atan2(last.z,last.x)+Mathf.PI/2;}
   var candidates=new List<Vector3>();
   if(!previousLaunch.HasValue&&side==0&&HorizontalDistance(from,center)<=radius+.4f)candidates.Add(from);
   // Nearby directions first, with all sides available if a wall blocks one.
   for(int i=0;i<16;i++){
    int offset=i==0?0:(i%2==1?(i+1)/2:-i/2);float a=angle+offset*Mathf.PI/8;
    foreach(float r in new[]{radius,radius+.4f})candidates.Add(new Vector3(center.x+Mathf.Cos(a)*r,from.y,center.z+Mathf.Sin(a)*r));
   }
   var elites=FieldRoutePilot.Elites();var timer=System.Diagnostics.Stopwatch.StartNew();
   foreach(var candidate in candidates){
    if(timer.Elapsed.TotalMilliseconds>=250)break;
    UnityEngine.AI.NavMeshHit hit;
    if(!UnityEngine.AI.NavMesh.SamplePosition(candidate,out hit,.5f,mask)||!HasRunup(hit.position,pot,arrivalTolerance+.05f)
     ||(previousLaunch.HasValue&&HorizontalDistance(hit.position,from)<arrivalTolerance+.45f)
     ||!FieldRoutePilot.SafeEndpoint(hit.position,elites)||(accept!=null&&!accept(hit.position))||!CrossesPickupArea(hit.position,pot))continue;
    var path=new UnityEngine.AI.NavMeshPath();
    if(!UnityEngine.AI.NavMesh.CalculatePath(start.position,hit.position,mask,path)||path.status!=UnityEngine.AI.NavMeshPathStatus.PathComplete)continue;
    point=hit.position;distance=0;for(int i=1;i<path.corners.Length;i++)distance+=Vector3.Distance(path.corners[i-1],path.corners[i]);
    reason="";return true;
   }
   return false;
  }
  static bool running,dashSent,braked;static Command command;static FieldRewardObjectController target;
  static bool movementRequiresStealth;
  static Vector3 goal,dashStart,dashDirection,retryOrigin;static Vector3? previousLaunch;static float dashLimit;static DateTime until,dashed,pausedAt;
  static string status="idle",error="";static int approachChanges;
  internal static Snapshot Capture(){
   if(!Bridge.CollectionReadAllowed)throw new InvalidOperationException("pots.field_unavailable");
   var f=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var map=f.ὮὬὬὮὠὮὪὠὧὩὪ;
   var elites=FieldRoutePilot.Elites();
   return new Snapshot{Pack=map.PackId,Map=map.Id,Target=command==null?0:(int)command.Items[2],CommandId=command==null?"":command.Id,
    Running=running,DashSent=dashSent,Status=status,Error=error,ApproachChanges=approachChanges,Pots=Objects(map.PackId,map.Id).Select(p=>Read(p,elites)).ToArray(),
    CanDash=Singleton<FieldActionManager>.ὪὫὢὨὯὭὦὪὦὨὣ.CanDashAction(),NetworkBusy=ὫὨὪὠὢὨὮὤὩὤὮ.ὩὮὠὠὩὭὭὠὥὬὪ.ὭὬὠὫὯὭὮὭὥὦὭ,
    StealthActive=Stealth(),NativeForcedMove=Forced(),Navigation=FieldRoutePilot.Capture()};
  }
  static void StopMove(){
   bool forced=Forced();FieldRoutePilot.Cancel(forced?"native_forced_return":"pot_stop",!forced);
   Bridge.ReleaseFieldNavigation();
   if(forced)return;
   var f=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;
   if(f==null||f.ὪὨὯὢὫὮὨὩὮὡὬ==null)return;
   Singleton<FieldActionManager>.ὪὫὢὨὯὭὦὪὦὨὣ.StopDashAction();
   f.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);
  }
  internal static void Cancel(string reason){if(!running)return;running=false;status="interrupted";error=reason;StopMove();}
  internal static void Stop(){Cancel("pot_cancelled");}
  internal static void Pause(Command c){
   if(!running||dashSent||status!="walking")return;
   if(c.Value!=target.GetInstanceID()||!c.Items.SequenceEqual(command.Items))throw new InvalidOperationException("pots.pause_target_changed");
   StopMove();pausedAt=DateTime.UtcNow;status="paused";
  }
  internal static void Resume(Command c){
   if(!running||dashSent||status!="paused")return;
   if(c.Value!=target.GetInstanceID()||!c.Items.SequenceEqual(command.Items))throw new InvalidOperationException("pots.resume_target_changed");
   if(movementRequiresStealth&&!Stealth())throw new InvalidOperationException("pots.stealth_required");
   until=until.AddSeconds(Math.Min(30,(DateTime.UtcNow-pausedAt).TotalSeconds));
   FieldRoutePilot.Start(goal,movementRequiresStealth,true);status="walking";
  }
  internal static void Start(Command c){
   if(!Bridge.DailyActionsActive||!FieldPotRules.ValidStart(c.Value,c.Items))throw new InvalidOperationException("pots.invalid_target");
   if(running)throw new InvalidOperationException("pots.previous_move_active");
   var s=Capture();if(s.NetworkBusy||s.NativeForcedMove||s.Pack!=c.Items[0]||s.Map!=c.Items[1])throw new InvalidOperationException("pots.scene_not_ready");
   var p=Objects(s.Pack,s.Map).Single(x=>x.GetInstanceID()==c.Value&&x.ὪὬὣὧὥὨὦὯὨὮὬ==(int)c.Items[2]);
   if(!p.gameObject.activeInHierarchy||!p.ὪὤὦὬὭὪὯὫὦὠὫ)throw new InvalidOperationException("pots.already_depleted");
   // A failed attempt must relocate even if it ended at a valid launch distance.
   // Rotate from the actual last launch, not fixed world directions that may
   // select exactly the same failed stand. Pause/resume is not a new attempt.
   previousLaunch=command!=null&&target==p&&status!="depleted"?(Vector3?)(dashSent?dashStart:goal):null;
   retryOrigin=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὪὨὯὢὫὮὨὩὮὡὬ.transform.position;
   // Publish this attempt before planning. A rejected route must not leave the
   // previous pot's successful command/status visible for another 65 seconds.
   command=c;target=p;goal=retryOrigin;dashSent=braked=false;approachChanges=0;running=true;status="planning";error="";
   try{
   var f=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var player=f.ὪὨὯὢὫὮὨὩὮὡὬ;var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;
   Vector3 point;float distance;string reason;if(!TryApproach(p,(int)c.Items[3],out point,out distance,out reason,null,previousLaunch))throw new InvalidOperationException("pots.approach_unreachable:"+reason);
   var risk=CollectionProgressNative.Travel(Bridge.CurrentFrame);
   // The receipt echoes the submitted command. Keep locally required protection on this move.
   movementRequiresStealth=c.RequireStealth||!risk.ThreatsKnown||risk.ThreatsPresent;
   if(movementRequiresStealth&&!Stealth())throw new InvalidOperationException("pots.stealth_required");
   Bridge.ReleaseFieldNavigation();Singleton<QuestNavigationManager>.ὪὫὢὨὯὭὦὪὦὨὣ.ClearQuestNav(true);
   move.ChangeMoveType(MoveController.ὧὮὧὠὢὢὦὪὭὢὨ.Navigation);player.SetMoveStart();
   // Traps are traversable. Do not build an all-trap detour graph for a pot.
   FieldRoutePilot.Start(point,movementRequiresStealth,true);
   goal=point;until=DateTime.UtcNow.AddSeconds(55);status="walking";
   }catch(Exception ex){Cancel("pot_start_failed:"+ex.GetBaseException().Message);throw;}
  }
  internal static bool IsActive { get { return running; } }
  internal static void Tick(){
   if(!running)return;
   try{
    if(!Bridge.DailyActionsActive){Cancel("pot_owner_inactive");return;}
    var f=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var map=f.ὮὬὬὮὠὮὪὠὧὩὪ;
    if(map.PackId!=command.Items[0]||map.Id!=command.Items[1]){Cancel("pot_scene_changed");return;}
    if(Forced()){Cancel("native_forced_return");return;}
    if(target==null){Cancel("pot_target_changed");return;}
    if(!target.ὪὤὦὬὭὪὯὫὦὠὫ){StopMove();running=false;status="depleted";return;}
    if(status=="paused"){
     if((DateTime.UtcNow-pausedAt).TotalSeconds>30)Cancel("pot_pause_timeout");
     return;
    }
    if(movementRequiresStealth&&!Stealth()){Cancel("pot_stealth_expired");return;}
    if(DateTime.UtcNow>until){Cancel("pot_move_timeout");return;}
    var player=f.ὪὨὯὢὫὮὨὩὮὡὬ;var dash=Singleton<FieldActionManager>.ὪὫὢὨὯὭὦὪὦὨὣ;
    if(!dashSent&&FieldRoutePilot.Capture().Status=="stopped"){Cancel("pot_navigation_stopped:"+FieldRoutePilot.Capture().Reason);return;}
    if(!dashSent&&FieldRoutePilot.Reached(player.transform.position,goal,arrivalTolerance)){
     if(!HasRunup(player.transform.position,target)||(previousLaunch.HasValue&&HorizontalDistance(player.transform.position,retryOrigin)<.4f)||!CrossesPickupArea(player.transform.position,target)){
      // Stopping short or on another height can invalidate the launch position.
      // Replan from the real position; scenery between it and the model pivot
      // does not by itself establish that the native pickup cannot succeed.
      Vector3 point;float distance;string reason;
      if(approachChanges>=2||!TryApproach(target,(int)command.Items[3],out point,out distance,out reason,
       v=>Vector3.Distance(v,player.transform.position)>.3f&&(!previousLaunch.HasValue||HorizontalDistance(v,retryOrigin)>=arrivalTolerance+.45f),previousLaunch)){Cancel("pot_runup_unreachable");return;}
      approachChanges++;goal=point;FieldRoutePilot.Start(goal,movementRequiresStealth,true);return;
     }
     StopMove();if(!dash.CanDashAction()){Cancel("pot_dash_recharging");return;}
     dashStart=player.transform.position;dashDirection=target.transform.position-dashStart;dashDirection.y=0;dashLimit=dashDirection.magnitude+.05f;dashDirection.Normalize();
     player.ὭὦὫὤὮὧὦὡὨὤὢ.ChangeMoveType(MoveController.ὧὮὧὠὢὢὦὪὭὢὨ.CharController);player.SetRotation(dashDirection);player.SetMoveStart();dash.PlayDashAction();
     dashed=DateTime.UtcNow;dashSent=true;status="awaiting_pickup";
     if(!dash.IsInDashAction()){Cancel("pot_dash_unavailable");return;}
    }
    if(dashSent){
     if(!braked&&(Vector3.Dot(player.transform.position-dashStart,dashDirection)>=dashLimit||(DateTime.UtcNow-dashed).TotalSeconds>=.45)){StopMove();braked=true;}
     if((DateTime.UtcNow-dashed).TotalSeconds>6)Cancel("pot_pickup_unconfirmed");
    }
   }catch(Exception ex){Cancel("pot_observation_failed:"+ex.GetBaseException().Message);}
  }
 }
}
