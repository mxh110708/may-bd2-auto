using UnityEngine;
namespace BD2Territory.Runtime
{
 internal sealed partial class RuntimeEngine
 {
  // All routes use the physical A* planner, including recovery and old saved settings.
  private bool StartRoute(Component target,Vector3 center,TerritorySnapshot s,long now,float radius)
  {
   StopMotion();
   if(!BeginLocalRoute(target,s,now,"astar_default"))SkipWalkTarget(target,s,now,"astar_unavailable");
   return false;
  }
  private void ContinueRoute(TerritorySnapshot s,long now,TerritoryControl c)
  {
   if(jumping){ContinueJump(s,now,c);return;}
   if(travel.Dashing){ContinueEscape(s,now,c);return;}
   if(!localMoving)
   {
    StopEscape();
    if(!BeginLocalRoute(walkTarget,s,now,"astar_resume"))SkipWalkTarget(walkTarget,s,now,"astar_unavailable");
    return;
   }
   ContinueLocal(s,now,c);
  }
  private void ResumeRouteAfterDash(TerritorySnapshot s,long now,TerritoryControl c)
  {
   if(!BeginLocalRoute(walkTarget,s,now,"dash_replan_physical"))SkipWalkTarget(walkTarget,s,now,"dash_replan_unavailable");
  }
 }
}
