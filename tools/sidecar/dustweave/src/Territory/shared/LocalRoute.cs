using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
namespace BD2Territory
{
 public struct RoutePoint
 {
  public double X,Y,Z;public RoutePoint(double x,double y,double z){X=x;Y=y;Z=z;}
  public static double Distance(RoutePoint a,RoutePoint b){double x=a.X-b.X,z=a.Z-b.Z;return Math.Sqrt(x*x+z*z);}
 }
 // Horizontal basis for the navigation grid. Aligning to GroundChunkManager's local
 // axes (typically rotated 45 deg, CELL_SIZE = 0.65 m) places every 1-cell road,
 // bridge lane and DoorController gate directly on grid lines instead of diagonally aliasing them.
 public struct NavGridFrame
 {
  public double OriginX,OriginZ;
  public double AxisXX,AxisXZ;
  public double AxisZX,AxisZZ;
  public double Cell;
  public bool HasBounds;
  public int MinGX,MaxGX,MinGZ,MaxGZ;
  public static NavGridFrame World(double cell=.4)=>new NavGridFrame{AxisXX=1,AxisXZ=0,AxisZX=0,AxisZZ=1,Cell=cell};
  public static NavGridFrame Oriented(double originX,double originZ,double axisXX,double axisXZ,double axisZX,double axisZZ,double cell)
  {
   double lx=Math.Sqrt(axisXX*axisXX+axisXZ*axisXZ),lz=Math.Sqrt(axisZX*axisZX+axisZZ*axisZZ);
   if(lx<1e-6||lz<1e-6||cell<=0)return World(cell>0?cell:.4);
   return new NavGridFrame{OriginX=originX,OriginZ=originZ,AxisXX=axisXX/lx,AxisXZ=axisXZ/lx,AxisZX=axisZX/lz,AxisZZ=axisZZ/lz,Cell=cell};
  }
  public NavGridFrame WithCell(double cell)
  {
   if(!HasBounds||Math.Abs(cell-Cell)<1e-9)return new NavGridFrame{OriginX=OriginX,OriginZ=OriginZ,AxisXX=AxisXX,AxisXZ=AxisXZ,AxisZX=AxisZX,AxisZZ=AxisZZ,Cell=cell,HasBounds=HasBounds,MinGX=MinGX,MaxGX=MaxGX,MinGZ=MinGZ,MaxGZ=MaxGZ};
   double ratio=Cell/cell;
   return new NavGridFrame{OriginX=OriginX,OriginZ=OriginZ,AxisXX=AxisXX,AxisXZ=AxisXZ,AxisZX=AxisZX,AxisZZ=AxisZZ,Cell=cell,HasBounds=true,MinGX=(int)Math.Floor(MinGX*ratio),MaxGX=(int)Math.Ceiling(MaxGX*ratio),MinGZ=(int)Math.Floor(MinGZ*ratio),MaxGZ=(int)Math.Ceiling(MaxGZ*ratio)};
  }
  public RoutePoint ToWorld(int gx,int gz,double y)=>new RoutePoint(Math.Round(OriginX+(gx*AxisXX+gz*AxisZX)*Cell,5),y,Math.Round(OriginZ+(gx*AxisXZ+gz*AxisZZ)*Cell,5));
  public void ToGrid(RoutePoint p,out int gx,out int gz)
  {
   double dx=p.X-OriginX,dz=p.Z-OriginZ;
   gx=(int)Math.Round((dx*AxisXX+dz*AxisXZ)/Cell);
   gz=(int)Math.Round((dx*AxisZX+dz*AxisZZ)/Cell);
  }
  public RoutePoint UnitDirection(int dx,int dz)
  {
   double vx=dx*AxisXX+dz*AxisZX,vz=dx*AxisXZ+dz*AxisZZ,len=Math.Sqrt(vx*vx+vz*vz);
   return len<1e-9?new RoutePoint(0,0,0):new RoutePoint(vx/len,0,vz/len);
  }
 }
 public static class LocalStandPoints
 {
  public static IEnumerable<RoutePoint> Create(RoutePoint center,RoutePoint from,double reach,bool nearSurface=false)
  {
   if(reach<=0||reach>10)yield break;double angle=Math.Atan2(from.Z-center.Z,from.X-center.X);
   foreach(double fraction in nearSurface?new[]{.96,.9,.8,.65,.5,.35}:new[]{.96,.9,.8,.65})for(int i=0;i<32;i++)
   {double a=angle+i*Math.PI/16;yield return new RoutePoint(center.X+Math.Cos(a)*reach*fraction,center.Y,center.Z+Math.Sin(a)*reach*fraction);}
  }
 }
 public enum RouteSearchState { Searching, Found, Exhausted }
 public struct RouteJump
 {
  public RoutePoint Landing;public double InputX,InputZ;
  public RouteJump(RoutePoint landing,double x,double z){Landing=landing;InputX=x;InputZ=z;}
 }
 // Incremental A* over an oriented (e.g. 45-deg chunk-aligned) physical grid with
 // door-cost preferences and frontier-triggered jumps.
 public sealed class LocalRouteSearch
 {
  private sealed class Node { public int X,Z;public bool Anchor;public RoutePoint P;public double Cost;public Node Parent;public RouteJump? Jump; }
  private sealed class Entry {public Node Node;public double Cost,Score;public long Order;}
  private readonly SortedSet<Entry> open=new SortedSet<Entry>(Comparer<Entry>.Create((a,b)=>{int c=a.Score.CompareTo(b.Score);return c!=0?c:a.Order.CompareTo(b.Order);}));
  private struct GridKey : IEquatable<GridKey>
  {
   public int X,Z,H;public GridKey(int x,int z,double y){X=x;Z=z;H=(int)Math.Round(y*20);}
   public bool Equals(GridKey b)=>X==b.X&&Z==b.Z&&H==b.H;
   public override bool Equals(object b)=>b is GridKey&&Equals((GridKey)b);
   public override int GetHashCode(){unchecked{return (X*397^Z)*397^H;}}
  }
  private readonly Dictionary<GridKey,Node> nodes=new Dictionary<GridKey,Node>();private readonly Dictionary<RouteSampleKey,RoutePoint?> samples=new Dictionary<RouteSampleKey,RoutePoint?>();
  private readonly Func<RoutePoint,RoutePoint?> sample;private readonly Func<RoutePoint,RoutePoint,bool> clear;
  private readonly Func<RoutePoint,RoutePoint,double> edgePenalty;
  private readonly Func<RoutePoint,IEnumerable<RouteJump>> jumps;
  private readonly Func<RoutePoint,RoutePoint,IEnumerable<RouteJump>> frontierJumps;
  private readonly Dictionary<RouteSampleKey,Node> jumpNodes=new Dictionary<RouteSampleKey,Node>();
  public Dictionary<int,RouteJump> PathJumps{get;private set;}=new Dictionary<int,RouteJump>();
  private readonly RoutePoint[] anchors;private readonly Dictionary<GridKey,Node> anchorNodes=new Dictionary<GridKey,Node>();
  private readonly NavGridFrame frame;private readonly RoutePoint center;private readonly RoutePoint[] goals;private readonly double step,radius,minX,maxX,minZ,maxZ;private readonly int limit;private long serial;
  public RouteSearchState State{get;private set;}public RoutePoint[] Path{get;private set;}=new RoutePoint[0];public int Expanded{get;private set;}
  public override string ToString()=>"state="+State+" expanded="+Expanded+" open="+open.Count+" samples="+samples.Count+" goals="+goals.Length+" path="+Path.Length;

  public LocalRouteSearch(RoutePoint start,RoutePoint[] destinations,Func<RoutePoint,RoutePoint?> samplePoint,Func<RoutePoint,RoutePoint,bool> edgeClear,double cell=.4,double margin=8,int maxNodes=18000,bool worldAligned=false,RoutePoint[] guides=null,Func<RoutePoint,IEnumerable<RouteJump>> jumpLinks=null,NavGridFrame? gridFrame=null,Func<RoutePoint,RoutePoint,double> extraEdgeCost=null,Func<RoutePoint,RoutePoint,IEnumerable<RouteJump>> directionalJumps=null)
  {
   if(cell<=0||margin<0||maxNodes<1)throw new ArgumentException("Invalid local route bounds");
   anchors=guides??new RoutePoint[0];jumps=jumpLinks;edgePenalty=extraEdgeCost;frontierJumps=directionalJumps;
   frame=gridFrame.HasValue?gridFrame.Value.WithCell(cell):(worldAligned?NavGridFrame.World(cell):new NavGridFrame{OriginX=start.X,OriginZ=start.Z,AxisXX=1,AxisXZ=0,AxisZX=0,AxisZZ=1,Cell=cell});
   goals=destinations;sample=samplePoint;clear=edgeClear;step=cell;limit=maxNodes;
   if(goals.Length==0){State=RouteSearchState.Exhausted;return;}
   center=new RoutePoint(goals.Average(p=>p.X),start.Y,goals.Average(p=>p.Z));radius=goals.Max(p=>RoutePoint.Distance(p,center));
   minX=Math.Min(start.X,goals.Min(p=>p.X))-margin;maxX=Math.Max(start.X,goals.Max(p=>p.X))+margin;
   minZ=Math.Min(start.Z,goals.Min(p=>p.Z))-margin;maxZ=Math.Max(start.Z,goals.Max(p=>p.Z))+margin;
   int sx,sz;frame.ToGrid(start,out sx,out sz);
   // Start node is marked Anchor so its nearest grid cell (dx=0,dz=0) is also expanded on step 1.
   var first=new Node{X=sx,Z=sz,Anchor=true,P=start};nodes[new GridKey(sx,sz,start.Y)]=first;Push(first);
  }
  private double Estimate(RoutePoint p)=>Math.Max(0,RoutePoint.Distance(p,center)-radius);
  private void Push(Node n){open.Add(new Entry{Node=n,Cost=n.Cost,Score=n.Cost+Estimate(n.P)*1.15,Order=serial++});}
  private void EnqueueJump(Node n,RouteJump jump)
  {
   var p=jump.Landing;double distance=RoutePoint.Distance(n.P,p);
   if(distance<.55||p.X<minX||p.X>maxX||p.Z<minZ||p.Z>maxZ)continueJump();
   else
   {
    var key=new RouteSampleKey(p);double cost=n.Cost+distance+4.5;
    if(jumpNodes.TryGetValue(key,out var next)&&next.Cost<=cost)return;
    int gx,gz;frame.ToGrid(p,out gx,out gz);
    if(next==null){next=new Node{Anchor=true,X=gx,Z=gz};jumpNodes[key]=next;}
    next.P=p;next.Cost=cost;next.Parent=n;next.Jump=jump;Push(next);
   }
  }
  private static void continueJump(){}
  public RouteSearchState Step(int budget,double milliseconds=6)
  {
   if(State!=RouteSearchState.Searching)return State;var clock=Stopwatch.StartNew();int used=0;
   while(open.Count>0&&used<budget&&(used==0||clock.Elapsed.TotalMilliseconds<milliseconds))
   {
    var entry=open.Min;open.Remove(entry);var n=entry.Node;if(entry.Cost!=n.Cost)continue;used++;Expanded++;
    foreach(var goal in goals)if(RoutePoint.Distance(n.P,goal)<=step*2.1&&clear(n.P,goal))
    {var path=new List<Node>();for(var back=n;back!=null;back=back.Parent)path.Add(back);path.Reverse();Path=path.Select(v=>v.P).Concat(new[]{goal}).ToArray();
     for(int i=1;i<path.Count;i++)if(path[i].Jump.HasValue)PathJumps[i]=path[i].Jump.Value;State=RouteSearchState.Found;return State;}
    if(Expanded>=limit){State=RouteSearchState.Exhausted;return State;}
    if(jumps!=null)foreach(var jump in jumps(n.P))EnqueueJump(n,jump);
    // Native bridge centre lines and door approaches are sparse extra vertices, still
    // validated with the same ground / water / capsule rules as grid edges.
    for(int i=0;i<anchors.Length;i++)
    {
     var guide=anchors[i];double distance=RoutePoint.Distance(n.P,guide);
     if(distance<.0001||distance>step*2.1||guide.X<minX||guide.X>maxX||guide.Z<minZ||guide.Z>maxZ)continue;
     var sampleKey=new RouteSampleKey(new RoutePoint(guide.X,n.P.Y,guide.Z));
     if(!samples.TryGetValue(sampleKey,out var floor)){floor=sample(sampleKey.Point);samples[sampleKey]=floor;}
     if(!floor.HasValue)continue;var point=floor.Value;double cost=n.Cost+distance+(edgePenalty==null?0:edgePenalty(n.P,point));
     var guideKey=new GridKey(i,0,point.Y);
     if(anchorNodes.TryGetValue(guideKey,out var next)&&next.Cost<=cost)continue;
     if(!clear(n.P,point))continue;
     int gx,gz;frame.ToGrid(point,out gx,out gz);
     if(next==null){next=new Node{Anchor=true,X=gx,Z=gz};anchorNodes[guideKey]=next;}
     next.P=point;next.Cost=cost;next.Parent=n;Push(next);
    }
    for(int dx=-1;dx<=1;dx++)for(int dz=-1;dz<=1;dz++)
    {
     if(dx==0&&dz==0&&!n.Anchor)continue;int x=n.X+dx,z=n.Z+dz;
     if(frame.HasBounds&&(x<frame.MinGX||x>frame.MaxGX||z<frame.MinGZ||z>frame.MaxGZ))continue;
     var p=frame.ToWorld(x,z,n.P.Y);
     if(p.X<minX||p.X>maxX||p.Z<minZ||p.Z>maxZ)continue;
     var sampleKey=new RouteSampleKey(p);if(!samples.TryGetValue(sampleKey,out var ground)){ground=sample(p);samples[sampleKey]=ground;}
     if(!ground.HasValue)
     {
      if(frontierJumps!=null&&(dx!=0||dz!=0)&&(!frame.HasBounds||dx==0||dz==0))foreach(var jump in frontierJumps(n.P,frame.UnitDirection(dx,dz)))EnqueueJump(n,jump);
      continue;
     }
     p=ground.Value;double cost=n.Cost+RoutePoint.Distance(n.P,p)+(edgePenalty==null?0:edgePenalty(n.P,p));
     var key=new GridKey(x,z,p.Y);if(nodes.TryGetValue(key,out var next)&&next.Cost<=cost)continue;
     if(!clear(n.P,p))
     {
      if(frontierJumps!=null&&(dx!=0||dz!=0)&&(!frame.HasBounds||dx==0||dz==0))foreach(var jump in frontierJumps(n.P,frame.UnitDirection(dx,dz)))EnqueueJump(n,jump);
      continue;
     }
     if(next==null){next=new Node{X=x,Z=z};nodes[key]=next;}
     next.P=p;next.Cost=cost;next.Parent=n;Push(next);
    }
   }
   if(open.Count==0)State=RouteSearchState.Exhausted;return State;
  }
 }
 public static class RoutePathSmoother
 {
  // Greedy line-of-sight string-pulling on walking segments between jumps.
  // Never bypasses a jump takeoff/landing vertex and never accepts an unverified edge.
  public static RoutePoint[] Smooth(RoutePoint[] path,Dictionary<int,RouteJump> jumps,Func<RoutePoint,RoutePoint,bool> edgeClear,out Dictionary<int,RouteJump> remappedJumps,double maxShortcut=4.0)
  {
   remappedJumps=new Dictionary<int,RouteJump>();
   if(path==null||path.Length<=2)
   {
    if(jumps!=null)foreach(var kv in jumps)remappedJumps[kv.Key]=kv.Value;
    return path??new RoutePoint[0];
   }
   var jumpSet=new HashSet<int>();
   if(jumps!=null)foreach(var k in jumps.Keys)jumpSet.Add(k);
   var result=new List<RoutePoint>{path[0]};
   int i=0;
   while(i<path.Length-1)
   {
    if(jumps!=null&&jumps.TryGetValue(i+1,out var jump))
    {
     result.Add(path[i+1]);
     remappedJumps[result.Count-1]=jump;
     i++;continue;
    }
    // Never shortcut past a jump takeoff point (j where j+1 is a jump).
    int maxJ=i+1;
    while(maxJ<path.Length-1&&!jumpSet.Contains(maxJ+1))maxJ++;
    int chosen=i+1;
    for(int j=Math.Min(maxJ,i+12);j>i+1;j--)
    {
     // Only string-pull across flat-level segments; keep exact grid step vertices on
     // curbs, stairs and drop-offs so 1 cm steering offsets never clip cliff edges.
     bool flat=Math.Abs(path[i].Y-path[j].Y)<=.12;
     for(int k=i+1;flat&&k<j;k++)if(Math.Abs(path[k].Y-path[i].Y)>.12)flat=false;
     if(flat&&RoutePoint.Distance(path[i],path[j])<=maxShortcut&&edgeClear(path[i],path[j]))
     {chosen=j;break;}
    }
    result.Add(path[chosen]);
    i=chosen;
   }
   return result.ToArray();
  }
 }
 public sealed class LocalRecoveryBudget
 {
  public int Plans{get;private set;}private long started;
  public override string ToString()=>"plans="+Plans+" startedUtcTicks="+started;
  public void Reset(){Plans=0;started=0;}
  public bool Expired(long now)=>Plans>0&&now-started>=TimeSpan.FromSeconds(90).Ticks;
  public bool Plan(long now){if(Plans>=6||Expired(now))return false;if(Plans==0)started=now;Plans++;return true;}
 }
}
