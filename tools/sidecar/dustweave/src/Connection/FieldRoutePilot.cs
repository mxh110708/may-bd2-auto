using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.Serialization;
using UnityEngine;
using UnityEngine.AI;
using gamfs;
namespace BD2Daily.Live {
 // Owns only navigation explicitly requested by the daily controller. It never
 // changes enemies, collision masks, talents, battle state or collection state.
 internal sealed class FieldRoutePilot {
  [DataContract] internal sealed class State {
   [DataMember]public string Status="idle",Reason="";
   [DataMember]public int Map,Replans,Queries,Yields,Evasions,Ticks,Resumes;
   [DataMember]public double Length,WaitSeconds,TotalTickMs,MaxTickMs,PlanningMs;
   [DataMember]public bool Protected;
   [DataMember]public float[] Goal;
   // Bounded failure evidence; never reuse a previous successful route's state.
   [DataMember]public float[] Start;
   [DataMember]public float[] Position,Destination;
   [DataMember]public float[][] FailedPath,GateGeometry;
  }
  sealed class Motion {internal Vector3 Position,Velocity;internal long At;}
  static FieldRoutePilot current;static State state=new State();
  internal static bool IsActive { get { return current!=null; } }
  readonly int map;readonly Vector3 goal;readonly long until;readonly bool stealth;
  readonly FieldExclusion[] gates;
  readonly Dictionary<int,Motion> motions=new Dictionary<int,Motion>();
  Vector3[] path;Vector3 evadeGoal;int corner,progressCorner=-1,stallReplans;long next,waitSince,clearSince,lastPlan,lockedAt,sentAt,progressAt;bool waiting,evading,progressEvading;float speed=4.8f;double bestRemaining=double.PositiveInfinity;
  FieldRoutePilot(Vector3 target,Vector3[] points,bool protect,long expires,FieldExclusion[] gateZones){
   gates=gateZones;
   goal=target;path=points;corner=points.Length>1?1:0;stealth=protect;until=expires;
   map=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὮὬὬὮὠὮὪὠὧὩὪ.Id;
   progressAt=DateTime.UtcNow.Ticks;
  }
  internal static State Capture(){return state;}
  static FieldPoint P(Vector3 p){return new FieldPoint(p.x,p.y,p.z);}
  static Vector3 V(FieldPoint p){return new Vector3((float)p.X,(float)p.Y,(float)p.Z);}
  static Vector3 V(float[] p){return new Vector3(p[0],p[1],p[2]);}
  static readonly System.Reflection.PropertyInfo moveAreaMask=typeof(MoveController).GetProperty("ὤὥὮὬὡὣὮὢὪὧὨ",System.Reflection.BindingFlags.Instance|System.Reflection.BindingFlags.NonPublic);
  static CollectionProgressNative.HazardObservation Scan(bool includeTraps=true){return (CollectionProgressNative.HazardObservation)CollectionProgressNative.Hazards(false,includeTraps);}
  static bool StealthActive(){return TalentSkillManager.ὪὫὢὨὯὭὦὪὦὨὣ.IsTalentSkillDurationing(ὪὯὯὢὨὮὨὠὥὤὬ.Stealth);}
  internal static FieldExclusion[] Elites(){return StealthActive()?Elites(Scan(false)):new FieldExclusion[0];}
  static FieldExclusion[] Elites(CollectionProgressNative.HazardObservation scan){
   return scan.Objects.Where(o=>o.Kind==5&&o.Active&&!o.Suppressible&&o.Respawn<=0&&o.Error==""&&o.ContactRadius>0)
    .Select(o=>new FieldExclusion{Id=o.Instance,Center=P(V(o.Position)),Radius=o.ContactRadius+.25}).ToArray();
  }
  static int Mask(){var move=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὪὨὯὢὫὮὨὩὮὡὬ.ὭὦὫὤὮὧὦὡὨὤὢ;return (int)moveAreaMask.GetValue(move,null);}
  static FieldPoint[] NativePath(FieldPoint a,FieldPoint b,int mask){
   NavMeshHit start,end;if(!NavMesh.SamplePosition(V(a),out start,.7f,mask)||!NavMesh.SamplePosition(V(b),out end,.7f,mask))return null;
   var route=new NavMeshPath();if(!NavMesh.CalculatePath(start.position,end.position,mask,route)||route.status!=NavMeshPathStatus.PathComplete)return null;
   return route.corners.Select(P).ToArray();
  }
  internal static FieldAvoidancePlan Plan(Vector3 start,Vector3 target,FieldExclusion[] hazards){
   var timer=System.Diagnostics.Stopwatch.StartNew();int mask=Mask();var result=FieldAvoidancePlanner.Plan(P(start),P(target),hazards,(a,b)=>NativePath(a,b,mask),p=>{
    NavMeshHit hit;if(!NavMesh.SamplePosition(V(p),out hit,.45f,mask)||Math.Abs(hit.position.y-p.Y)>.7)return null;return (FieldPoint?)P(hit.position);
   },256,()=>timer.Elapsed.TotalMilliseconds>=250);state.PlanningMs+=timer.Elapsed.TotalMilliseconds;return result;
  }
  internal static bool SafeEndpoint(Vector3 point,FieldExclusion[] hazards){return hazards.All(h=>FieldPoint.Distance(P(point),h.Center)>h.Radius+.02);}
  internal static bool Reached(Vector3 from,Vector3 to,float tolerance){return FieldAvoidancePlanner.Reached(P(from),P(to),tolerance,(a,b)=>NativePath(a,b,Mask()));}
  // Local NPC/prop approaches must not walk through an unrelated map trigger.
  // Deliberate gate travel exempts only its selected entrance. Only enabled trigger volumes at the
  // player's elevation participate; no map, monster or collider is disabled.
  internal static FieldExclusion[] GateExclusions(out float[][] geometry,int allowedGate=0){
   var player=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὪὨὯὢὫὮὨὩὮὡὬ;
   var body=SquareRoutePilot.MovementBody(player.ὭὦὫὤὮὧὦὡὨὤὢ);
   float radius=body==null?.25f:body.radius*Math.Max(Math.Abs(body.transform.lossyScale.x),Math.Abs(body.transform.lossyScale.z));
   var extent=body==null?new Bounds(player.transform.position+Vector3.up*.5f,new Vector3(.5f,1,.5f)):body.bounds;
   var colliders=Bridge.Find(typeof(GateSpotData)).Cast<GateSpotData>().Where(g=>g.GetInstanceID()!=allowedGate).Select(g=>g.ὣὥὥὮὣὧὢὠὡὨὬ)
    .Where(c=>c!=null&&c.enabled&&c.isTrigger&&c.gameObject.activeInHierarchy&&c.bounds.max.y>=extent.min.y&&c.bounds.min.y<=extent.max.y).ToArray();
   // [center xyz, size xyz, character radius] of the exact participating bounds.
   geometry=colliders.Take(64).Select(c=>new[]{c.bounds.center.x,c.bounds.center.y,c.bounds.center.z,c.bounds.size.x,c.bounds.size.y,c.bounds.size.z,radius}).ToArray();
   return colliders.Select(c=>{
    var zone=new FieldExclusion{Id=c.GetInstanceID(),Center=new FieldPoint(c.bounds.center.x,player.transform.position.y,c.bounds.center.z),
     HalfWidth=c.bounds.extents.x,HalfDepth=c.bounds.extents.z,Radius=radius+.1};
    var box=c as BoxCollider;
    if(box!=null){
     var x=box.transform.TransformVector(Vector3.right);var z=box.transform.TransformVector(Vector3.forward);
     // Preserve rotation instead of circumscribing the already expanded world
     // AABB a second time. Tilted/sheared shapes retain their conservative AABB.
     if(x.magnitude>0&&z.magnitude>0&&Math.Abs(x.normalized.y)<.001&&Math.Abs(z.normalized.y)<.001&&Math.Abs(Vector3.Dot(x.normalized,z.normalized))<.001){
      var center=box.transform.TransformPoint(box.center);zone.Center=new FieldPoint(center.x,player.transform.position.y,center.z);
      zone.HalfWidth=box.size.x*x.magnitude*.5;zone.HalfDepth=box.size.z*z.magnitude*.5;zone.Angle=Math.Atan2(x.z,x.x);
     }
    }
    return zone;
   }).ToArray();
  }
  static bool MovingTrap(CollectionProgressNative.HazardObject o){return o.Type=="FieldGhostTrainTrapController";}
  internal static float Start(Vector3 target,bool protect,bool avoidGates=false,int allowedGate=0){
   Cancel("replaced");
   var player=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὪὨὯὢὫὮὨὩὮὡὬ;
   bool hidden=StealthActive();
   if(protect&&!hidden){StopMove();throw new InvalidOperationException("travel_unreachable:stealth_expired");}
   float[][] geometry=null;
   var gates=avoidGates?GateExclusions(out geometry,allowedGate):new FieldExclusion[0];
   // Patrol/trap avoidance still requires stealth. Map transitions are separate:
   // a cleared map must not route a local pickup through another entrance.
   if(!hidden&&gates.Length==0){
    var timer=System.Diagnostics.Stopwatch.StartNew();
    var direct=FieldAvoidancePlanner.Plan(P(player.transform.position),P(target),new FieldExclusion[0],(a,b)=>NativePath(a,b,Mask()),p=>null,1);
    state=new State{Status=direct.Found?"native_walk":"stopped",Reason=direct.Reason,Queries=direct.Queries,Length=direct.Length,Goal=new[]{target.x,target.y,target.z},
     Map=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὮὬὬὮὠὮὪὠὧὩὪ.Id,PlanningMs=timer.Elapsed.TotalMilliseconds};
    if(!direct.Found)throw new InvalidOperationException("travel_unreachable:"+direct.Reason);
    SendTo(target);return (float)direct.Length;
   }
   protect=hidden;
   var scan=hidden?Scan():new CollectionProgressNative.HazardObservation{Objects=new CollectionProgressNative.HazardObject[0]};
   // Patrol avoidance is not a substitute for stealth: visible patrols can
   // pursue the player beyond their contact circle. Visible routes scan gates only.
   var patrols=Elites(scan);protect=protect||patrols.Length>0;
   if(protect&&!StealthActive()){StopMove();throw new InvalidOperationException("travel_unreachable:stealth_expired");}
   state=new State{Status="planning",Protected=protect,Map=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὮὬὬὮὠὮὪὠὧὩὪ.Id,
    Start=new[]{player.transform.position.x,player.transform.position.y,player.transform.position.z},Goal=new[]{target.x,target.y,target.z},GateGeometry=geometry};
   var plan=Plan(player.transform.position,target,patrols.Concat(gates).ToArray());
   state.Queries=plan.Queries;state.Length=plan.Length;
   if(!plan.Found){
    state.Status="stopped";state.Reason=plan.Reason;state.GateGeometry=geometry;
    var failed=NativePath(P(player.transform.position),P(target),Mask());
    state.FailedPath=failed==null?null:failed.Take(128).Select(p=>new[]{(float)p.X,(float)p.Y,(float)p.Z}).ToArray();
    throw new InvalidOperationException("travel_unreachable:"+plan.Reason);
   }
   state.Status="walking";
   // Static gates need a checked route, not a stop at every NavMesh corner.
   // SetMoveNav handles those corners continuously, including the controller's
   // ground offset. Keep active avoidance for actual detours or moving hazards.
   if(plan.Direct&&!scan.Objects.Any(o=>o.Active&&(o.Kind==5&&!o.Suppressible||MovingTrap(o)))){state.Status="native_walk";SendTo(target);return (float)plan.Length;}
   current=new FieldRoutePilot(target,plan.Waypoints.Select(V).ToArray(),protect,DateTime.UtcNow.AddSeconds(LiveProtocol.NavigationSeconds(plan.Length)).Ticks,gates);
   current.Send();return (float)plan.Length;
  }
  void Send(){
   var destination=evading?evadeGoal:path[corner];
   var position=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὪὨὯὢὫὮὨὩὮὡὬ.transform.position;
   if(!FieldAvoidancePlanner.Clear(NativePath(P(position),P(destination),Mask()),Elites().Concat(gates)))throw new InvalidOperationException("local_segment_changed");
   state.Destination=new[]{destination.x,destination.y,destination.z};SendTo(destination);sentAt=DateTime.UtcNow.Ticks;
  }
  static void SendTo(Vector3 target){
   var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var player=field.ὪὨὯὢὫὮὨὩὮὡὬ;var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;
   move.ChangeMoveType(MoveController.ὧὮὧὠὢὢὦὪὭὢὨ.Navigation);player.SetMoveStart();
   if(!move.SetMoveNav(target,null,true))throw new InvalidOperationException("Native detour navigation did not start");
  }
  static void StopMove(){var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;if(field!=null&&field.ὪὨὯὢὫὮὨὩὮὡὬ!=null)field.SetPlayerMoveState(MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.Stop);}
  internal static void Cancel(string reason,bool stop=true){if(current==null)return;current=null;state.Status="stopped";state.Reason=reason;if(stop)StopMove();}
  internal static void Tick(){if(current==null||DateTime.UtcNow.Ticks<current.next)return;var timer=System.Diagnostics.Stopwatch.StartNew();try{current.Update();}catch(Exception e){Cancel("pilot_error:"+e.GetBaseException().Message);}finally{state.Ticks++;state.TotalTickMs+=timer.Elapsed.TotalMilliseconds;state.MaxTickMs=Math.Max(state.MaxTickMs,timer.Elapsed.TotalMilliseconds);}}
  bool Evade(Vector3 position,Vector3 center,FieldExclusion[] elites,FieldMovingObstacle[] obstacles){
   int mask=Mask();Vector3 offset=center-position;FieldPoint[] best=null;double score=double.PositiveInfinity;
   foreach(double radius in new[]{1.3,2.1,3.2})for(int i=0;i<16;i++){
    double a=Math.PI*i/8;var desired=position+new Vector3((float)(Math.Cos(a)*radius),0,(float)(Math.Sin(a)*radius));NavMeshHit hit;
    if(!NavMesh.SamplePosition(desired,out hit,.45f,mask)||Math.Abs(hit.position.y-position.y)>.8)continue;
    var route=NativePath(P(position),P(hit.position),mask);if(route==null||!FieldAvoidancePlanner.Clear(route,elites))continue;
    if(!FieldAvoidancePlanner.MotionClear(route.Select(p=>p+P(offset)).ToArray(),speed,obstacles,1.6))continue;
    double value=FieldAvoidancePlanner.Length(route)+FieldPoint.Distance(route[route.Length-1],P(goal));
    if(value<score){score=value;best=route;}
   }
   if(best==null)return false;
   evadeGoal=V(best[best.Length-1]);evading=true;waiting=false;state.Status="avoiding_cart";state.Evasions++;Send();return true;
  }
  void Update(){
   long now=DateTime.UtcNow.Ticks;if(now<next)return;next=now+TimeSpan.TicksPerMillisecond*100;
   var field=GameFieldManager.ὪὫὢὨὯὭὦὪὦὨὣ;var player=field==null?null:field.ὪὨὯὢὫὮὨὩὮὡὬ;
   if(!Bridge.CollectionReadAllowed||now>until||field==null||player==null||field.ὮὬὬὮὠὮὪὠὧὩὪ==null||field.ὮὬὬὮὠὮὪὠὧὩὪ.Id!=map){Cancel("navigation_context_changed");return;}
   if(BattlePlayManager.ὪὫὢὨὯὭὦὪὦὨὣ.ὨὢὤὪὪὢὩὢὬὠὦ.ToString()!="BMT_NONE"){Cancel("battle",false);return;}
   if(stealth&&!StealthActive()){Cancel("stealth_expired");return;}
   var move=player.ὭὦὫὤὮὧὦὡὨὤὢ;var agent=move.ὢὮὡὭὢὥὠὧὧὯὬ;
   // Knockback and short native animations temporarily own movement. Wait for
   // native control to return, then replan from the actual landing position.
   if(move.ὠὭὬὪὫὣὠὡὡὠὫ==MoveController.ὯὣὠὮὤὡὤὯὢὩὯ.DontMove){
    if(lockedAt==0)lockedAt=now;state.Status="waiting_for_native_movement";
    if(now-lockedAt>TimeSpan.TicksPerSecond*6)Cancel("local_movement_locked",false);return;
   }
   var position=player.transform.position;
   state.Position=new[]{position.x,position.y,position.z};
   if(Reached(position,goal,.4f)){current=null;state.Status="arrived";return;}
   if(progressCorner!=corner||progressEvading!=evading){progressCorner=corner;progressEvading=evading;bestRemaining=double.PositiveInfinity;progressAt=now;}
   // Jitter at a corner is not progress. Native remaining distance follows the
   // checked corridor even when that corridor initially leads away from goal.
   if(agent!=null&&!agent.pathPending&&agent.hasPath&&!float.IsInfinity(agent.remainingDistance)&&agent.remainingDistance<bestRemaining-.15){bestRemaining=agent.remainingDistance;progressAt=now;}
   var scan=stealth?Scan():new CollectionProgressNative.HazardObservation{Objects=new CollectionProgressNative.HazardObject[0]};var patrols=Elites(scan);
   if(patrols.Length>0&&!StealthActive()){Cancel("stealth_expired");return;}
   var elites=patrols.Concat(gates).ToArray();
   if(lockedAt!=0){
    lockedAt=0;progressAt=now;var resumed=Plan(position,goal,elites);state.Queries+=resumed.Queries;state.Replans++;
    if(!resumed.Found){Cancel("local_replan_failed:"+resumed.Reason);return;}
    path=resumed.Waypoints.Select(V).ToArray();corner=path.Length>1?1:0;bestRemaining=double.PositiveInfinity;waiting=evading=false;clearSince=0;state.Status="walking";state.Reason="";Send();
   }
   if(evading&&Reached(position,evadeGoal,.4f)){
    evading=false;StopMove();var returnPlan=Plan(position,goal,elites);state.Queries+=returnPlan.Queries;
    if(!returnPlan.Found){Cancel("local_replan_failed:"+returnPlan.Reason);return;}
    path=returnPlan.Waypoints.Select(V).ToArray();corner=path.Length>1?1:0;bestRemaining=double.PositiveInfinity;waiting=true;waitSince=now;clearSince=0;
   }
   // Verify the actual curved native leg, not a chord between waypoints.
   // Subsequent legs are checked again by Send before they can be followed.
   var remaining=NativePath(P(position),P(evading?evadeGoal:path[corner]),Mask());
   if(!FieldAvoidancePlanner.Clear(remaining,elites)){
    // Throttling a new path search must never resume the known blocked path.
    StopMove();
    if(now-lastPlan<TimeSpan.TicksPerMillisecond*400)return;
    lastPlan=now;var plan=Plan(position,goal,elites);state.Queries+=plan.Queries;state.Replans++;
    if(!plan.Found){StopMove();if(!waiting){waiting=true;waitSince=now;}clearSince=0;state.Status="waiting_for_clearance";state.Reason=plan.Reason;if(now-waitSince>TimeSpan.TicksPerSecond*4)Cancel("elite_clearance_timeout");return;}
    path=plan.Waypoints.Select(V).ToArray();corner=path.Length>1?1:0;bestRemaining=double.PositiveInfinity;progressAt=now;state.Length=plan.Length;waiting=false;evading=false;state.Status="walking";state.Reason="";Send();return;
   }
   if(agent!=null&&agent.velocity.magnitude>1)speed=Math.Max(1,agent.velocity.magnitude);
   var obstacles=new List<FieldMovingObstacle>();
   var body=SquareRoutePilot.MovementBody(move);float bodyRadius=body==null?.25f:body.radius*Math.Max(Math.Abs(body.transform.lossyScale.x),Math.Abs(body.transform.lossyScale.z));
   var bodyCenter=body==null?position+Vector3.up*.5f:body.bounds.center;float bodyHalf=body==null?.5f:body.bounds.extents.y;
   foreach(var obj in scan.Objects.Where(o=>o.Active&&o.Enabled&&!o.Paused&&MovingTrap(o)&&o.Error=="")){
    var p=V(obj.Position);Motion previous;Vector3 velocity=Vector3.zero;
    if(motions.TryGetValue(obj.Instance,out previous)){
     double seconds=(now-previous.At)/(double)TimeSpan.TicksPerSecond;if(seconds>.02&&seconds<1){velocity=(p-previous.Position)/(float)seconds;if(velocity.magnitude>25)velocity=Vector3.zero;}
    }
    motions[obj.Instance]=new Motion{Position=p,Velocity=velocity,At=now};
    foreach(var shape in obj.Shapes.Where(s=>s.Enabled&&s.Trigger)){
     var center=V(shape.Center);float radius=Math.Max(shape.Size[0],shape.Size[2])*.5f+bodyRadius+.15f;
     obstacles.Add(new FieldMovingObstacle{Position=P(center),Velocity=P(velocity),Radius=radius,HalfHeight=shape.Size[1]*.5+bodyHalf});
    }
   }
   bool crossing=!FieldAvoidancePlanner.MotionClear(remaining.Select(p=>p+P(bodyCenter-position)).ToArray(),speed,obstacles.ToArray(),.8);
   bool stopSafe=FieldAvoidancePlanner.MotionClear(new[]{P(bodyCenter)},speed,obstacles.ToArray(),1.6);
   if(crossing){
    if((!stopSafe||waiting&&now-waitSince>TimeSpan.TicksPerSecond*2)&&Evade(position,bodyCenter,elites,obstacles.ToArray()))return;
    clearSince=0;if(!waiting){waiting=true;waitSince=now;state.Yields++;StopMove();}state.Status="yielding_to_cart";state.WaitSeconds=(now-waitSince)/(double)TimeSpan.TicksPerSecond;
    // A stopped/broken cart must not turn into an infinite wait. The host gets
    // a bounded, concrete obstruction so it can choose another local approach.
    if(now-waitSince>TimeSpan.TicksPerSecond*4)Cancel("cart_clearance_timeout");return;
   }
   if(waiting){if(clearSince==0){clearSince=now;return;}if(now-clearSince<TimeSpan.TicksPerMillisecond*150)return;waiting=false;progressAt=now;state.Status="walking";state.Reason="";Send();}
   if(!evading&&corner<path.Length-1&&Reached(position,path[corner],.35f)){corner++;Send();}
   // The native arrival callback can finish the previous corner after the next
   // destination was submitted. Resume only our still-owned, checked segment;
   // a real obstruction returns to the host instead of retrying indefinitely.
   if(now-progressAt>TimeSpan.TicksPerSecond*6){
    if(stallReplans++>=2){Cancel("local_navigation_stalled");return;}
    var resumed=Plan(position,goal,elites);state.Queries+=resumed.Queries;state.Replans++;
    if(!resumed.Found){Cancel("local_replan_failed:"+resumed.Reason);return;}
    path=resumed.Waypoints.Select(V).ToArray();corner=path.Length>1?1:0;evading=false;bestRemaining=double.PositiveInfinity;progressAt=now;Send();return;
   }
   if(agent!=null&&!agent.pathPending&&(agent.isStopped||!agent.hasPath)&&now-sentAt>TimeSpan.TicksPerMillisecond*300){state.Resumes++;Send();}
  }
 }
}
