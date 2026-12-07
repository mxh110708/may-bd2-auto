using System;
using System.Collections.Generic;
using System.Linq;
using BD2Territory;
namespace BD2Daily.Live
{
 // A route waypoint is never the interaction anchor for the next replan.
 public sealed class SquareApproach
 {
  public RoutePoint Anchor { get; private set; }
  public RoutePoint Stand { get; private set; }
  public SquareApproach(RoutePoint anchor){Anchor=Stand=anchor;}
  public void SelectStand(RoutePoint stand){Stand=stand;}
  public static RoutePoint[] InteractionPoints(RoutePoint center,RoutePoint from,double reach,Func<RoutePoint,RoutePoint?> project,Func<RoutePoint,bool> inRange,bool preferClose=false)
  {
   if(double.IsNaN(reach)||double.IsInfinity(reach)||reach<=0)return new RoutePoint[0];
   var found=new List<RoutePoint>();double start=Math.Atan2(from.Z-center.Z,from.X-center.X);
   // Keep all approach directions. Taking the nearest 24 points from concentric
   // circles can omit the only side reachable around a wall or shop counter.
   for(int i=0;i<32;i++)
   {
    double angle=start+i*Math.PI/16;
    foreach(double fraction in (preferClose?new[]{.25,.35,.5,.65,.8,.94}:new[]{.94,.75,.5,.25}))
    {
     var p=project(new RoutePoint(center.X+Math.Cos(angle)*reach*fraction,center.Y,center.Z+Math.Sin(angle)*reach*fraction));
     if(!p.HasValue||!inRange(p.Value))continue;
     found.Add(p.Value);break;
    }
   }
   return found.OrderBy(p=>RoutePoint.Distance(from,p)).ToArray();
  }
  // Never advance past an A*-verified waypoint when the direct edge from the
  // player's current position to the following waypoint is blocked.
  public static int AdvanceWaypoint(RoutePoint[] path,int index,RoutePoint from,Func<RoutePoint,RoutePoint,bool> edgeClear)
  {
   while(index<path.Length&&RoutePoint.Distance(from,path[index])<.11&&(RoutePoint.Distance(from,path[index])<.05||Math.Abs(from.Y-path[index].Y)<=.25))
   {
    if(index<path.Length-1&&RoutePoint.Distance(from,path[index])>=.02&&!edgeClear(from,path[index+1]))break;
    index++;
   }
   return index;
  }
  // String-pull only across flat-level segments so steering preserves exact
  // grid step vertices over curbs, stairs and drop-offs.
  public static int ShortcutWaypoint(RoutePoint[] path,int index,RoutePoint from,Func<RoutePoint,RoutePoint,bool> edgeClear)
  {
   for(int j=Math.Min(path.Length-1,index+5);j>index;j--)
   {
    if(RoutePoint.Distance(from,path[j])>1.8)continue;
    bool flat=Math.Abs(from.Y-path[j].Y)<=.12;
    for(int k=index;flat&&k<j;k++)if(Math.Abs(path[k].Y-from.Y)>.12)flat=false;
    if(flat&&edgeClear(from,path[j]))return j;
   }
   return index;
  }
 }
}
