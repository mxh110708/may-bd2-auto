using System;
using System.Collections.Generic;
using System.Linq;

namespace BD2Daily.Live {
 // Geometry shared by the native pilot and offline experiments. No game writes,
 // monster classification, talent decisions or global map exclusions live here.
 public struct FieldPoint {
  public double X,Y,Z;
  public FieldPoint(double x,double y,double z){X=x;Y=y;Z=z;}
  public static FieldPoint operator +(FieldPoint a,FieldPoint b){return new FieldPoint(a.X+b.X,a.Y+b.Y,a.Z+b.Z);}
  public static FieldPoint operator -(FieldPoint a,FieldPoint b){return new FieldPoint(a.X-b.X,a.Y-b.Y,a.Z-b.Z);}
  public static FieldPoint operator *(FieldPoint a,double b){return new FieldPoint(a.X*b,a.Y*b,a.Z*b);}
  public double Squared {get{return X*X+Y*Y+Z*Z;}}
  public static double Dot(FieldPoint a,FieldPoint b){return a.X*b.X+a.Y*b.Y+a.Z*b.Z;}
  public static double Distance(FieldPoint a,FieldPoint b){return Math.Sqrt((a-b).Squared);}
  public bool Finite {get{return !double.IsNaN(X)&&!double.IsNaN(Y)&&!double.IsNaN(Z)&&!double.IsInfinity(X)&&!double.IsInfinity(Y)&&!double.IsInfinity(Z);}}
 }
 public sealed class FieldExclusion {
  public int Id;
  public FieldPoint Center;
  public double Radius;
  // Optional yaw-oriented gate rectangle. Radius is the character clearance;
  // circular monster exclusions retain the original three-dimensional rule.
  public double HalfWidth,HalfDepth,Angle;
  public bool Box {get{return HalfWidth>0&&HalfDepth>0;}}
 }
 public sealed class FieldAvoidancePlan {
  public FieldPoint[] Points=new FieldPoint[0];
  // Only these destinations require a separate native navigation command.
  // Points also contains polygon corners, which the native agent follows itself.
  public FieldPoint[] Waypoints=new FieldPoint[0];
  public string Reason="";
  public int Queries;
  public double Length;
  // A checked native route already clears every exclusion. Its polygon
  // corners describe geometry, not separate destinations for SetMoveNav.
  public bool Direct;
  public bool Found {get{return Points.Length>0;}}
 }
 public sealed class FieldMovingObstacle {
  public FieldPoint Position,Velocity;
  public double Radius,HalfHeight;
 }
 public static class FieldAvoidancePlanner {
  static double Clamp(double x,double a,double b){return Math.Max(a,Math.Min(b,x));}
  static bool Finite(double x){return !double.IsNaN(x)&&!double.IsInfinity(x);}
  static bool Valid(FieldExclusion h){return h!=null&&h.Center.Finite&&Finite(h.Radius)&&h.Radius>0
   &&Finite(h.HalfWidth)&&Finite(h.HalfDepth)&&Finite(h.Angle)
   &&(h.HalfWidth==0&&h.HalfDepth==0||h.Box);}
  static FieldPoint Local(FieldExclusion h,FieldPoint p){var d=p-h.Center;double c=Math.Cos(h.Angle),s=Math.Sin(h.Angle);return new FieldPoint(d.X*c+d.Z*s,d.Y,-d.X*s+d.Z*c);}
  static FieldPoint World(FieldExclusion h,double x,double z){double c=Math.Cos(h.Angle),s=Math.Sin(h.Angle);return h.Center+new FieldPoint(x*c-z*s,0,x*s+z*c);}
  public static bool Contains(FieldExclusion h,FieldPoint p){
   if(!h.Box)return FieldPoint.Distance(p,h.Center)<h.Radius-1e-6;
   var q=Local(h,p);return Math.Abs(q.X)<h.HalfWidth+h.Radius-1e-6&&Math.Abs(q.Z)<h.HalfDepth+h.Radius-1e-6;
  }
  static bool Slab(double p,double delta,double half,ref double from,ref double to){
   if(Math.Abs(delta)<1e-12)return Math.Abs(p)<half;
   double a=(-half-p)/delta,b=(half-p)/delta;from=Math.Max(from,Math.Min(a,b));to=Math.Min(to,Math.Max(a,b));return from<to;
  }
  static bool BoxClear(FieldPoint[] path,FieldExclusion h,bool escape){
   double x=h.HalfWidth+h.Radius,z=h.HalfDepth+h.Radius;
   for(int i=1;i<path.Length;i++){
    var a=Local(h,path[i-1]);var b=Local(h,path[i]);var d=b-a;double from=0,to=1;
    if(!Slab(a.X,d.X,x-1e-6,ref from,ref to)||!Slab(a.Z,d.Z,z-1e-6,ref from,ref to))continue;
    double sx=Math.Abs(a.X)-x,sz=Math.Abs(a.Z)-z;
    // A convex box permits escape along a nearest face, never through its
    // centre to the far side. Check every native corner, not just endpoints.
    bool outward=(sx>=sz-1e-8&&(a.X==0?Math.Abs(d.X):Math.Sign(a.X)*d.X)>1e-8)
     ||(sz>=sx-1e-8&&(a.Z==0?Math.Abs(d.Z):Math.Sign(a.Z)*d.Z)>1e-8);
    if(escape&&Contains(h,path[i-1])&&outward&&Math.Max(Math.Abs(b.X)-x,Math.Abs(b.Z)-z)>Math.Max(sx,sz)+1e-8)continue;
    return false;
   }
   return !Contains(h,path[path.Length-1]);
  }
  public static double SegmentDistance(FieldPoint a,FieldPoint b,FieldPoint point){
   var d=b-a;double n=d.Squared;return FieldPoint.Distance(point,a+d*(n<=1e-12?0:Clamp(FieldPoint.Dot(point-a,d)/n,0,1)));
  }
  public static bool Clear(FieldPoint[] path,IEnumerable<FieldExclusion> exclusions,bool escape=true){
   if(path==null||path.Length==0||path.Any(p=>!p.Finite))return false;
   foreach(var hazard in exclusions){
    if(!Valid(hazard))return false;
    if(hazard.Box){if(!BoxClear(path,hazard,escape))return false;continue;}
    double start=FieldPoint.Distance(path[0],hazard.Center);
    for(int i=1;i<path.Length;i++){
     if(SegmentDistance(path[i-1],path[i],hazard.Center)>=hazard.Radius-1e-6)continue;
     // Replanning may begin inside a moving monster's margin. Permit only an
     // outward escape, never a crossing through it or an inward first step.
     double next=FieldPoint.Distance(path[i],hazard.Center);
     if(escape&&start<hazard.Radius&&next>start+1e-6&&FieldPoint.Dot(path[i-1]-hazard.Center,path[i]-path[i-1])>=-1e-8){start=next;continue;}
     return false;
    }
    if(FieldPoint.Distance(path[path.Length-1],hazard.Center)<hazard.Radius-1e-6)return false;
   }
   return true;
  }
  public static double Length(FieldPoint[] points){double value=0;for(int i=1;i<points.Length;i++)value+=FieldPoint.Distance(points[i-1],points[i]);return value;}
  // Nearby coordinates on opposite sides of a wall are not arrival. Query
  // only inside the small arrival radius, and measure the remaining corridor.
  public static bool Reached(FieldPoint from,FieldPoint to,double tolerance,Func<FieldPoint,FieldPoint,FieldPoint[]> route){
   if(!from.Finite||!to.Finite||FieldPoint.Distance(from,to)>tolerance)return false;
   var path=route(from,to);if(path==null||path.Length==0||path.Any(p=>!p.Finite))return false;
   return FieldPoint.Distance(from,path[0])+Length(path)+FieldPoint.Distance(path[path.Length-1],to)<=tolerance;
  }
  public static bool MotionClear(FieldPoint[] path,double speed,FieldMovingObstacle[] obstacles,double horizon){
   if(path==null||path.Length==0||speed<=0||double.IsNaN(speed)||double.IsInfinity(speed)||path.Any(p=>!p.Finite))return false;
   double elapsed=0;var point=path[0];
   for(int i=1;i<path.Length&&elapsed<horizon;i++){
    double length=FieldPoint.Distance(point,path[i]);if(length<1e-8){point=path[i];continue;}
    double duration=Math.Min(length/speed,horizon-elapsed);var velocity=(path[i]-point)*(speed/length);
    foreach(var o in obstacles)if(Crossing(point,velocity,o.Position+o.Velocity*elapsed,o.Velocity,o.Radius,o.HalfHeight,duration))return false;
    point=point+velocity*duration;elapsed+=duration;
   }
   foreach(var o in obstacles)if(Crossing(point,new FieldPoint(),o.Position+o.Velocity*elapsed,o.Velocity,o.Radius,o.HalfHeight,Math.Max(0,horizon-elapsed)))return false;
   return true;
  }
  public static FieldAvoidancePlan Plan(FieldPoint start,FieldPoint goal,FieldExclusion[] hazards,
    Func<FieldPoint,FieldPoint,FieldPoint[]> nativePath,Func<FieldPoint,FieldPoint?> project,int maxQueries=256,Func<bool> outOfTime=null){
   if(!start.Finite||!goal.Finite||hazards==null||maxQueries<1||hazards.Any(h=>!Valid(h))||hazards.Any(h=>Contains(h,goal)))
    return LocalPlan(start,goal,hazards,nativePath,project,maxQueries,outOfTime);
   int queries=0;var cache=new Dictionary<KeyValuePair<FieldPoint,FieldPoint>,FieldPoint[]>();
   Func<FieldPoint,FieldPoint,FieldPoint[]> route=(a,b)=>{
    var key=new KeyValuePair<FieldPoint,FieldPoint>(a,b);FieldPoint[] path;
    if(cache.TryGetValue(key,out path))return path;
    if(queries>=maxQueries||queries>0&&outOfTime!=null&&outOfTime())return null;
    path=nativePath(a,b);queries++;cache[key]=path;return path;
   };
   var direct=route(start,goal);
   if(direct!=null&&direct.Length>1&&direct.All(p=>p.Finite)&&FieldPoint.Distance(direct[0],start)<=.3&&FieldPoint.Distance(direct[direct.Length-1],goal)<=.3&&!Clear(direct,hazards)){
    // Try nearby obstructions and safe corridor gaps first, reserving half the
    // query budget for the original wider candidate set if local stands fail.
    // Both passes share native results and the same absolute deadline.
    var local=LocalPlan(start,goal,hazards,route,project,Math.Max(1,maxQueries/2),outOfTime);
    if(local.Found){local.Queries=queries;return local;}
   }
   // Cache hits do not consume the shared native-query allowance again.
   var answer=LocalPlan(start,goal,hazards,route,project,maxQueries+cache.Count,outOfTime,true);answer.Queries=queries;
   if(!answer.Found&&queries>=maxQueries&&answer.Reason!="planning_deadline")answer.Reason="query_budget";
   return answer;
  }
  static List<FieldPoint> SafeAnchors(FieldPoint[] path,FieldExclusion[] hazards,Func<FieldPoint,FieldPoint?> project,Func<bool> outOfTime){
   var spans=new List<KeyValuePair<double,double>>();double offset=0;
   var blocking=hazards.Where(h=>!Clear(path,new[]{h})).ToArray();
   if(blocking.Length<2)return new List<FieldPoint>();
   for(int i=1;i<path.Length;i++){
    var a=path[i-1];var d=path[i]-a;double length=Math.Sqrt(d.Squared);if(length<1e-8)continue;
    foreach(var h in blocking){
     if(outOfTime!=null&&outOfTime())return new List<FieldPoint>();
     double from=0,to=1;
     if(h.Box){
      var local=Local(h,a);var end=Local(h,path[i]);var delta=end-local;
      if(!Slab(local.X,delta.X,h.HalfWidth+h.Radius+.25,ref from,ref to)||!Slab(local.Z,delta.Z,h.HalfDepth+h.Radius+.25,ref from,ref to))continue;
     }else{
      var relative=a-h.Center;double dot=FieldPoint.Dot(relative,d),radius=h.Radius+.25;
      double discriminant=dot*dot-d.Squared*(relative.Squared-radius*radius);if(discriminant<0)continue;
      double root=Math.Sqrt(discriminant);from=Math.Max(0,(-dot-root)/d.Squared);to=Math.Min(1,(-dot+root)/d.Squared);if(from>=to)continue;
     }
     spans.Add(new KeyValuePair<double,double>(offset+from*length,offset+to*length));
    }
    offset+=length;
   }
   var anchors=new List<FieldPoint>();double previous=-1;
   foreach(var span in spans.OrderBy(s=>s.Key)){
    if(outOfTime!=null&&outOfTime())return new List<FieldPoint>();
    if(previous>=0&&span.Key-previous>=1){
     double distance=(span.Key+previous)/2;
     for(int i=1;i<path.Length;i++){
      double length=FieldPoint.Distance(path[i-1],path[i]);if(distance>length){distance-=length;continue;}
      var raw=path[i-1]+(path[i]-path[i-1])*(length>1e-8?distance/length:0);var point=project(raw);
      if(point.HasValue&&point.Value.Finite&&FieldPoint.Distance(raw,point.Value)<=.3&&!hazards.Any(h=>Contains(h,point.Value)))anchors.Add(point.Value);
      break;
     }
    }
    previous=Math.Max(previous,span.Value);
   }
   return anchors;
  }
  static FieldAvoidancePlan LocalPlan(FieldPoint start,FieldPoint goal,FieldExclusion[] hazards,
    Func<FieldPoint,FieldPoint,FieldPoint[]> nativePath,Func<FieldPoint,FieldPoint?> project,int maxQueries,Func<bool> outOfTime,bool allCandidates=false){
   var answer=new FieldAvoidancePlan();
   if(!start.Finite||!goal.Finite||hazards==null||maxQueries<1){answer.Reason="invalid_input";return answer;}
   if(hazards.Any(h=>!Valid(h))){answer.Reason="invalid_hazard";return answer;}
   foreach(var h in hazards)if(Contains(h,goal)){answer.Reason="goal_in_contact_zone";return answer;}
   var direct=nativePath(start,goal);answer.Queries++;
   if(direct==null||direct.Length==0||FieldPoint.Distance(direct[0],start)>.3||FieldPoint.Distance(direct[direct.Length-1],goal)>.3){answer.Reason="native_path_unavailable";return answer;}
   if(Clear(direct,hazards)){answer.Points=direct;answer.Waypoints=new[]{start,goal};answer.Length=Length(direct);answer.Direct=true;return answer;}
   Func<bool> expired=()=>outOfTime!=null&&outOfTime();
   if(expired()){answer.Reason="planning_deadline";return answer;}
   var nodes=new List<FieldPoint>{start,goal};const int sides=16;
   // These optional stands lie between separated blocked spans on the actual
   // native corridor. They enable a segmented route without forcing it through
   // an arbitrary midpoint or removing a valid longer detour.
   if(!allCandidates)nodes.AddRange(SafeAnchors(direct,hazards,project,outOfTime));
   var expanded=new HashSet<int>();var pending=new HashSet<int>();
   // Keep collision checks global, but only create detour stands for obstacles
   // that actually obstruct a native leg. Unrelated gates must not multiply
   // the search graph for a single nearby patrol.
   Func<FieldPoint[],bool> clear=path=>{
    bool safe=true;
    for(int i=0;i<hazards.Length;i++)if(!Clear(path,new[]{hazards[i]})){
     safe=false;if(!expanded.Contains(i))pending.Add(i);
    }
    return safe;
   };
   clear(direct);
   if(allCandidates)for(int i=0;i<hazards.Length;i++)pending.Add(i);
   // Node indices survive expansion. Cache directed native legs across all
   // rounds under one query/time budget, including unsuccessful queries.
   var native=new Dictionary<long,FieldPoint[]>();native[1]=direct;
   var estimate=Enumerable.Repeat(double.NaN,nodes.Count).ToList();estimate[0]=Length(direct);estimate[1]=0;
   Func<int,int,FieldPoint[]> edge=(a,b)=>{
    long key=((long)a<<32)|(uint)b;FieldPoint[] value;if(native.TryGetValue(key,out value))return value;
    if(answer.Queries>=maxQueries||expired())return null;
    value=nativePath(nodes[a],nodes[b]);answer.Queries++;native[key]=value;return value;
   };
   Func<int,double> heuristic=n=>{
    if(!double.IsNaN(estimate[n]))return estimate[n];
    var path=edge(n,1);return estimate[n]=path!=null&&path.Length>1?Length(path):FieldPoint.Distance(nodes[n],goal);
   };
   while(pending.Count>0){
   // Ring chords clear the true contact margin. Candidate projection may bend
   // them around the actual terrain; every resulting native edge is rechecked.
   // Overlapping margins may require a joint detour: add those neighbours too,
   // rather than assuming disjoint model centres imply independent passages.
   while(pending.Count>0){
    int index=pending.Min();pending.Remove(index);if(!expanded.Add(index))continue;
    var h=hazards[index];
    double radius=(h.Radius+.12)/Math.Cos(Math.PI/sides);
    for(int i=0;i<sides;i++){
     if(expired()){answer.Reason="planning_deadline";return answer;}
     double a=2*Math.PI*i/sides;FieldPoint desired;
     if(h.Box){
      // Two rings of corners/edge midpoints follow the actual doorway shape.
      double margin=h.Radius+(i<8?.12:.45);int side=i%8;
      double bx=side==0||side==4?0:side<4?1:-1,bz=side==2||side==6?0:side<2||side>6?1:-1;
      desired=World(h,bx*(h.HalfWidth+margin),bz*(h.HalfDepth+margin));
     }else desired=new FieldPoint(h.Center.X+Math.Cos(a)*radius,h.Center.Y,h.Center.Z+Math.Sin(a)*radius);
     var p=project(desired);
     if(!p.HasValue||!p.Value.Finite||nodes.Any(n=>FieldPoint.Distance(n,p.Value)<.08))continue;
     bool occupied=false;
     for(int j=0;j<hazards.Length;j++)if(Contains(hazards[j],p.Value)){
      occupied=true;if(!expanded.Contains(j))pending.Add(j);
     }
     if(occupied)continue;
     nodes.Add(p.Value);estimate.Add(double.NaN);
    }
   }
   var cost=Enumerable.Repeat(double.PositiveInfinity,nodes.Count).ToArray();cost[0]=0;
   // Straight-line distance is a poor heuristic on maps with walls and long
   // corridors: it spends the whole budget exploring harmless ring points.
   // Reuse native paths as the obstacle-free lower bound, and cache each edge.
   var visited=new bool[nodes.Count];var parent=Enumerable.Repeat(-1,nodes.Count).ToArray();var legs=new FieldPoint[nodes.Count][];
   Func<FieldAvoidancePlan> complete=()=>{
    var chain=new List<int>();for(int n=1;n!=0;n=parent[n]){if(n<0){answer.Reason="invalid_parent";return answer;}chain.Add(n);}chain.Reverse();
    var result=new List<FieldPoint>{start};foreach(int n in chain)result.AddRange(legs[n].Skip(1));
    // A safe stand is only useful if the joined route is safe as well. Native
    // projections can slightly shift leg endpoints; check the joins too.
    if(!Clear(result.ToArray(),hazards)){answer.Reason="local_detour_unavailable";return answer;}
    answer.Points=result.ToArray();answer.Waypoints=new[]{start}.Concat(chain.Select(n=>nodes[n])).ToArray();answer.Length=cost[1];return answer;
   };
   bool exhausted=false;
   for(int expand=0;expand<nodes.Count;expand++){
    if(expired()){answer.Reason="planning_deadline";return answer;}
    int current=-1;double score=double.PositiveInfinity;
    for(int i=0;i<nodes.Count;i++)if(!visited[i]&&!double.IsPositiveInfinity(cost[i])&&cost[i]+heuristic(i)<score){current=i;score=cost[i]+heuristic(i);}
    if(current<0)break;
    if(current==1||exhausted&&parent[1]>=0)return complete();
    visited[current]=true;
    foreach(int next in Enumerable.Range(1,nodes.Count-1).Where(i=>!visited[i])
      // This is query ordering only. A blocked chord can still have a safe
      // native corridor around a wall, so it is never pruned on this estimate.
      .OrderBy(i=>i==1?0:Clear(new[]{nodes[current],nodes[i]},hazards)?1:2)
      .ThenBy(i=>FieldPoint.Distance(nodes[current],nodes[i])+FieldPoint.Distance(nodes[i],goal))){
     if(expired()){answer.Reason="planning_deadline";return answer;}
     if(cost[current]+FieldPoint.Distance(nodes[current],nodes[next])>=cost[next]-1e-8)continue;
     if(answer.Queries>=maxQueries&&!native.ContainsKey(((long)current<<32)|(uint)next)){exhausted=true;continue;}
     var path=edge(current,next);
     if(path==null||path.Length<2||FieldPoint.Distance(path[0],nodes[current])>.3||FieldPoint.Distance(path[path.Length-1],nodes[next])>.3)continue;
     if(!clear(path)){if(pending.Count>0)break;continue;}
     double distance=cost[current]+Length(path);if(distance>=cost[next]-1e-8)continue;
     cost[next]=distance;parent[next]=current;legs[next]=path;
     // Movement needs a verified feasible route. Do not exhaust the remaining
     // query budget proving that an already safe route is globally shortest.
     if(next==1)return complete();
     // Test the rest of this promising native corridor before enumerating every
     // unrelated ring. The cached leg also supplies the next A* estimate.
     var finish=edge(next,1);
     if(finish!=null&&finish.Length>1&&FieldPoint.Distance(finish[0],nodes[next])<=.3&&FieldPoint.Distance(finish[finish.Length-1],goal)<=.3&&clear(finish)){
      cost[1]=distance+Length(finish);parent[1]=next;legs[1]=finish;return complete();
     }
     // Expand a newly discovered obstruction before spending the rest of the
     // budget searching a graph that cannot yet go around it.
     if(pending.Count>0)break;
    }
    if(pending.Count>0)break;
    if(exhausted&&parent[1]<0)break;
   }
   if(expired()){answer.Reason="planning_deadline";return answer;}
   if(exhausted||answer.Queries>=maxQueries){answer.Reason="query_budget";return answer;}
   // A later leg can reveal a second obstacle absent from the original route.
   // Expand that local section and reuse all already queried segments.
   }
   answer.Reason="local_detour_unavailable";return answer;
  }
  // Predict one crossing, not the union of the moving object's whole track.
  // Different floors never conflict. Negative time and non-finite data reject.
  public static bool Crossing(FieldPoint player,FieldPoint playerVelocity,FieldPoint obstacle,FieldPoint obstacleVelocity,double radius,double halfHeight,double horizon){
   if(!player.Finite||!playerVelocity.Finite||!obstacle.Finite||!obstacleVelocity.Finite||radius<=0||halfHeight<=0||horizon<0||double.IsNaN(horizon)||double.IsInfinity(horizon))return false;
   var relative=player-obstacle;var velocity=playerVelocity-obstacleVelocity;
   if(double.IsNaN(radius)||double.IsInfinity(radius)||double.IsNaN(halfHeight)||double.IsInfinity(halfHeight))return false;
   double from=0,to=horizon;
   if(Math.Abs(velocity.Y)<1e-12){if(Math.Abs(relative.Y)>=halfHeight)return false;}
   else {double a=(-halfHeight-relative.Y)/velocity.Y,b=(halfHeight-relative.Y)/velocity.Y;from=Math.Max(from,Math.Min(a,b));to=Math.Min(to,Math.Max(a,b));if(to<from)return false;}
   double planar=velocity.X*velocity.X+velocity.Z*velocity.Z;
   double t=planar<1e-12?from:Clamp(-(relative.X*velocity.X+relative.Z*velocity.Z)/planar,from,to);
   var near=relative+velocity*t;
   return Math.Abs(near.Y)<=halfHeight&&near.X*near.X+near.Z*near.Z<radius*radius;
  }
 }
}
