using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using UnityEngine;
using B=BD2Territory.Runtime.TerritoryBindings;
namespace BD2Territory.Runtime
{
 internal sealed partial class RuntimeEngine
 {
  private bool jumping,jumpAirborne;private long jumpAt,nextJump;private Vector3 jumpStart,jumpDirection,jumpLanding;
  private int plannedJumpIndex=-1;private long plannedJumpWait;
  private readonly RouteMemo<RouteDirectionKey,RouteJump[]> jumpFrontierPlans=new RouteMemo<RouteDirectionKey,RouteJump[]>(32768);
  private readonly List<Vector3> jumpAttempts=new List<Vector3>();
  private static readonly FieldInfo[] jumpSpeedFields=TerritoryClient.JumpSpeedFields.Select(n=>typeof(MoveController).GetField(n,BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic)).ToArray();
  private bool JumpSweep(Vector3 from,Vector3 to)
  {
   Vector3 low,high;float radius;BodyCapsule(from,out low,out high,out radius);var delta=to-from;
   if(delta.sqrMagnitude<1e-6f)return true;
   var mid=(from+to)*.5f;
   // Account for CharacterController's horizontal skin inflation while keeping slight
   // contact compliance so jump arcs do not falsely graze neighboring walls/boxes.
   radius=Math.Max(.05f,BodyRadius+Math.Max(0f,Skin*.5f));
   return !Physics.CapsuleCastAll(low,high,radius,delta.normalized,delta.magnitude,~0,QueryTriggerInteraction.Ignore)
    .Any(h=>MovementCollider(h.collider,false,mid)&&!(delta.y>=0&&TraversalRules.WalkableNormal(h.normal.y,SlopeLimit)));
  }
  private bool JumpLanding(Vector3 from,Vector3 input,double frame,out Vector3 landing)
  {return PredictJumpLanding(from,input,frame,jumpSpeedFields.Length==3&&jumpSpeedFields[0]!=null?Convert.ToDouble(jumpSpeedFields[0].GetValue(move)):0,out landing);}
  private bool PredictJumpLanding(Vector3 from,Vector3 input,double frame,double speed,out Vector3 landing)
  {
   landing=from;if(jumpSpeedFields.Length!=3||jumpSpeedFields.Any(f=>f==null))return false;var previous=from;var direction=input.normalized;
   double maximum=Convert.ToDouble(jumpSpeedFields[1].GetValue(move)),acceleration=Convert.ToDouble(jumpSpeedFields[2].GetValue(move));
   if(!double.IsNaN(maximum)&&maximum>0&&maximum<30&&speed>=0&&acceleration>=0)
   {
    if(Math.Abs(direction.z)==1f)maximum*=1.3;
    foreach(var sample in JumpTrajectory.Samples(speed,maximum,acceleration,input.magnitude,frame))
    {
     var point=from+direction*(float)sample.X+Vector3.up*(float)sample.Y;
     // Do not ban water underneath mid-air points: 20 m native WallLayer river banks
     // already block illegal river jumps in JumpSweep, while landing still requires dry ground or bridge.
     Vector3 ground;
     if(point.y<previous.y&&GroundPointFromAir(point,previous.y,out ground)&&point.y<=ground.y+.05f)
     {
      if(FlatDistance(from,ground)<.55f||!JumpSweep(previous,ground+Vector3.up*.06f))return false;
      landing=ground;return true;
     }
     if(!JumpSweep(previous,point))return false;previous=point;
    }
   }
   return false;
  }
  private bool PlannedLanding(Vector3 from,Vector3 input,out Vector3 landing)
  {
   Vector3 b;landing=from;
   // Planned takeoff starts from rest, including after dismounting.
   if(!PredictJumpLanding(from,input,1.0/30,0,out landing)||!PredictJumpLanding(from,input,1.0/60,0,out b))return false;
   if(FlatDistance(landing,b)>.55f||!StaticLocalEdge(Point(landing),Point(b),false))return false;
   // Keep a short dry-surface margin ahead of touchdown so momentum never drops into water,
   // without rejecting tight courtyards that have a wall 0.5 m past the landing spot.
   return SurfaceSegmentAllowed(landing,landing+input.normalized*.32f);
  }
  private void ResetJumpPlanning(){plannedJumpWait=0;}
  private void ClearJumpFrontierCache(){jumpFrontierPlans.Clear();}
  private IEnumerable<RouteJump> PlanJumps(RoutePoint p)=>new RouteJump[0];
  private IEnumerable<RouteJump> PlanFrontierJumps(RoutePoint p,RoutePoint dirPt)
  {
   if(jumpSpeedFields.Length!=3||jumpSpeedFields.Any(f=>f==null)||walkTarget==null)return new RouteJump[0];
   var key=new RouteDirectionKey(p,dirPt);
   return jumpFrontierPlans.Get(key,TerritoryClock.NowTicks(),()=>{
    var from=Vector(p);var dir=Vector(dirPt);dir.y=0;
    if(dir.sqrMagnitude<.01f||!StandClear(from))return new RouteJump[0];
    dir.Normalize();
    // Only evaluate jumps when the blocked neighbor ahead is a low jumpable obstacle
    // (0.37..0.78 m) or a narrow drop/gap—never waste sweeps against 2.6 m houses or 20 m river walls.
    float baseFloor=from.y-RootLift;
    bool lowAhead=IsJumpableLowObstacleAt(from+dir*.45f,baseFloor)||IsJumpableLowObstacleAt(from+dir*.85f,baseFloor);
    if(!lowAhead)return new RouteJump[0];
    var found=new List<RouteJump>();
    // Include steep-arc low horizontal strength (0.45) so standing close to a 0.45-0.60 m fence still clears cleanly.
    // Cardinal directions on the 45-deg aligned grid already match fence normals; no extra angle fan needed.
    foreach(float strength in new[]{1f,.72f,.45f})
    {
     var input=dir*strength;Vector3 land;
     if(!PlannedLanding(from,input,out land)||StaticLocalEdge(p,Point(land),false))continue;
     found.Add(new RouteJump(Point(land),input.x,input.z));
     if(found.Count>=2)return found.ToArray();
    }
    return found.ToArray();
   });
  }
  private void ContinuePlannedJump(TerritorySnapshot s,long now,TerritoryControl c,RouteJump plan)
  {
   move.ClearMove();move.StopMove();CancelVehicle();if(player.IsGetOnVehicle())player.GetOffVehicle();
   if(plannedJumpWait==0)plannedJumpWait=now;
   var manager=B.Singleton(typeof(FieldActionManager)) as FieldActionManager;
   if(vehiclePending||!Body.isGrounded||player.IsGetOnVehicle()||manager==null||!manager.CanJump()||manager.IsInDashAction()||manager.IsInActionWithFieldItem()||network.Waiting||ToolLoading()||(tool!=null&&(bool)B.Read("Tool.Busy",tool)))
   {s.Reason="已到起跳点，等待下车与动作收尾";if(now-plannedJumpWait>TimeSpan.FromSeconds(2).Ticks)RetryLocal(s,now,"planned_jump_not_ready",player.transform.position);return;}
   Vector3 landing;var input=new Vector3((float)plan.InputX,0,(float)plan.InputZ);
   var planLand=Vector(plan.Landing);
   bool ok=PlannedLanding(player.transform.position,input,out landing)&&FlatDistance(landing,planLand)<=.65f;
   if(!ok&&input.sqrMagnitude>.0001f)
   {
    var dir=input.normalized;
    foreach(float strength in new[]{1f,.72f,.45f})
    {
     var alt=dir*strength;Vector3 altLand;
     if(PlannedLanding(player.transform.position,alt,out altLand)&&FlatDistance(altLand,planLand)<=.65f)
     {input=alt;landing=altLand;ok=true;break;}
    }
   }
   if(!ok)
   {RetryLocal(s,now,"planned_jump_changed",planLand);return;}
   StartJump(s,now,manager,input,landing,localIndex);
  }
  private bool TryJumpRecovery(TerritorySnapshot s,long now,TerritoryControl c,Vector3 goal)
  {
   if(jumping||now<nextJump||jumpAttempts.Count>=3||vehiclePending||player==null||move==null||Body==null||!Body.isGrounded||player.IsGetOnVehicle()||network.Waiting||ToolLoading()||(tool!=null&&(bool)B.Read("Tool.Busy",tool)))return false;
   var manager=B.Singleton(typeof(FieldActionManager)) as FieldActionManager;
   if(manager==null||!manager.CanJump()||manager.IsInDashAction()||manager.IsInActionWithFieldItem())return false;
   var from=player.transform.position;if(jumpAttempts.Any(p=>FlatDistance(p,from)<.6f))return false;move.ClearMove();move.StopMove();
   var toward=goal-from;toward.y=0;if(toward.sqrMagnitude<.01f)return false;
   var best=double.PositiveInfinity;Vector3 chosen=Vector3.zero,land=from;
   foreach(float angle in new[]{0f,35f,-35f,70f,-70f})foreach(float strength in new[]{1f,.72f,.45f})
   {
    var input=Quaternion.Euler(0,angle,0)*toward.normalized*strength;Vector3 a;
    if(!PlannedLanding(from,input,out a))continue;
    // Jump only over something walking cannot cross, toward a usable continuation.
    if(StaticLocalEdge(Point(from),Point(a),false))continue;
    if(FlatDistance(a,goal)>=FlatDistance(from,goal)-.25f)continue;
    double cost=FlatDistance(a,goal);if(cost>=best)continue;best=cost;chosen=input;land=a;
   }
   if(double.IsInfinity(best))return false;
   jumpAttempts.Add(from);nextJump=now+TimeSpan.FromSeconds(3).Ticks;StartJump(s,now,manager,chosen,land,-1);return true;
  }
  private void StartJump(TerritorySnapshot s,long now,FieldActionManager manager,Vector3 chosen,Vector3 land,int routeIndex)
  {
   CancelVehicle();var agent=NavAgent();if(agent!=null&&agent.isActiveAndEnabled&&agent.isOnNavMesh)agent.ResetPath();
   // Native jumping uses the same character controller as walking.
   if(B.Read("Player.MoveType",move).ToString()!="CharController")B.InvokeOn("Player.ChangeMoveType",move,B.EnumObject("MoveKind","CharController"));
   var quest=B.Singleton(typeof(QuestNavigationManager));if(quest!=null)B.InvokeOn("Quest.Pause",quest);
   jumpStart=player.transform.position;jumpDirection=chosen;jumpLanding=land;jumpAt=now;jumpAirborne=false;jumping=true;plannedJumpIndex=routeIndex;plannedJumpWait=0;
   B.InvokeOn("Player.Face",player,chosen);B.InvokeOn("Player.StartMove",player);manager.PlayJump();lastInput=now;
   LocalStorage.Log("跳跃开始 planned="+(routeIndex>=0)+" from="+jumpStart.ToString("F3")+" landing="+land.ToString("F3")+" direction="+chosen.ToString("F3"));s.Reason="跳跃并持续前进，越过低矮障碍";
  }
  private void ContinueJump(TerritorySnapshot s,long now,TerritoryControl c)
  {
   var from=player.transform.position;double elapsed=(now-jumpAt)/(double)TimeSpan.TicksPerSecond;
   if(!Body.isGrounded)jumpAirborne=true;
   if((jumpAirborne&&Body.isGrounded)||elapsed>1.6||(!jumpAirborne&&elapsed>.45))
   {
    jumping=false;move.ClearMove();move.StopMove();InvalidateLocalArea(jumpStart);localPaths.Forget(localTarget);
    LocalStorage.Log("跳跃结束 airborne="+jumpAirborne+" seconds="+elapsed.ToString("F2")+" actual="+from.ToString("F3")+" expected="+jumpLanding.ToString("F3"));
    int completed=plannedJumpIndex;plannedJumpIndex=-1;
    if(completed>=0&&jumpAirborne&&Body.isGrounded&&FlatDistance(from,jumpLanding)<.85f&&StaticLocalEdge(Point(from),Point(jumpLanding),false))
    {localJumps.Remove(completed);localIndex=completed+1;localMotion.Begin(now,Point(from));s.Reason="已越过障碍，继续预先规划的路线";return;}
    if(!BeginLocalRoute(walkTarget,s,now,"jump_landed_replan"))SkipWalkTarget(walkTarget,s,now,"jump_replan_unavailable");return;
   }
   // Ground step/wall tests must not cancel the horizontal input halfway through the arc.
   B.InvokeOn("Player.Face",player,jumpDirection);B.InvokeOn("Player.StartMove",player);lastInput=now;s.Reason="跳跃中保持前进，等待实际落地";
  }
 }
}
