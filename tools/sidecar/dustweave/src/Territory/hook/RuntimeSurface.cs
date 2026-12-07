using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using FieldEvent.Life;
using FieldEvent.Life.Chunk;
using UnityEngine;
using B=BD2Territory.Runtime.TerritoryBindings;
namespace BD2Territory.Runtime
{
 internal sealed partial class RuntimeEngine
 {
  private LifeChunkController terrainController;
  private LifePlaceableObject_ColliderGate[] terrainGates=new LifePlaceableObject_ColliderGate[0];
  private DoorController[] terrainDoors=new DoorController[0];
  private readonly HashSet<int> autoDoorLeafIds=new HashSet<int>();
  private readonly List<Bounds> autoDoorZones=new List<Bounds>();
  private readonly List<KeyValuePair<BoxCollider,HashSet<int>>> liveBridgeIgnores=new List<KeyValuePair<BoxCollider,HashSet<int>>>();
  private NavGridFrame? cachedNavFrame;
  private static readonly FieldInfo gateBoxField=typeof(LifePlaceableObject_ColliderGate).GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic).Single(f=>f.FieldType==typeof(BoxCollider));
  private static readonly FieldInfo gateIgnoreListField=typeof(LifePlaceableObject_ColliderGate).GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic).FirstOrDefault(f=>f.FieldType==typeof(List<Collider>));
  private static readonly FieldInfo doorAnimatorField=typeof(DoorController).GetField("_doorAnimator",BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic);
  private void RefreshTerrainInteractives()
  {
   terrainGates=UnityEngine.Object.FindObjectsOfType<LifePlaceableObject_ColliderGate>().Where(B.Active).ToArray();
   terrainDoors=UnityEngine.Object.FindObjectsOfType<DoorController>().Where(B.Active).ToArray();
   autoDoorLeafIds.Clear();autoDoorZones.Clear();
   foreach(var door in terrainDoors)
   {
    if(door==null||!door.isActiveAndEnabled)continue;
    var anim=doorAnimatorField==null?null:doorAnimatorField.GetValue(door) as Animator;
    if(anim==null||!anim.gameObject.activeInHierarchy)continue;
    var triggers=door.GetComponentsInChildren<Collider>(false).Where(c=>c!=null&&c.enabled&&c.isTrigger&&c.gameObject.activeInHierarchy).ToArray();
    if(triggers.Length==0)continue;
    bool anyLeaf=false;
    foreach(var leaf in anim.GetComponentsInChildren<Collider>(false))
    {
     if(leaf==null||!leaf.enabled||leaf.isTrigger||!leaf.gameObject.activeInHierarchy)continue;
     autoDoorLeafIds.Add(leaf.GetInstanceID());anyLeaf=true;
    }
    if(anyLeaf)foreach(var trig in triggers)autoDoorZones.Add(trig.bounds);
   }
   liveBridgeIgnores.Clear();
   foreach(var gate in terrainGates)
   {
    var box=LiveBridge(gate);if(box==null)continue;
    var ignored=new HashSet<int>();
    var list=gateIgnoreListField==null?null:gateIgnoreListField.GetValue(gate) as List<Collider>;
    if(list!=null)
    {
     var boxBounds=box.bounds;
     foreach(var c in list)
     {
      if(c==null||!c.enabled||c.isTrigger||!c.gameObject.activeInHierarchy)continue;
      if(c.GetComponentInParent<GroundChunkManager>()!=null&&c.GetComponentInParent<LifePlaceableObject>()==null)continue;
      // Ignore only colliders that genuinely intersect the gate's placed world volume
      // (filters out stale origin (0,0,0) entries captured during prefab instantiation).
      if(c.bounds.Intersects(boxBounds))ignored.Add(c.GetInstanceID());
     }
    }
    liveBridgeIgnores.Add(new KeyValuePair<BoxCollider,HashSet<int>>(box,ignored));
   }
  }
  private bool IsAutoDoorLeaf(Collider c)=>c!=null&&autoDoorLeafIds.Contains(c.GetInstanceID());
  private bool PointInAutoDoorZone(Vector3 p)
  {
   for(int i=0;i<autoDoorZones.Count;i++)
   {
    var b=autoDoorZones[i];
    if(p.x>=b.min.x-.15f&&p.x<=b.max.x+.15f&&p.z>=b.min.z-.15f&&p.z<=b.max.z+.15f)return true;
   }
   return false;
  }
  private double LocalEdgePenalty(RoutePoint a,RoutePoint b)
  {
   // Mild preference for wide-open paths over swinging doors when lengths tie,
   // while still strongly preferring auto-opening doors (+0.45) over jumping fences (+2.5).
   var mid=new Vector3((float)((a.X+b.X)*.5),(float)((a.Y+b.Y)*.5),(float)((a.Z+b.Z)*.5));
   return PointInAutoDoorZone(mid)?.45:0;
  }
  private bool IgnoredByLiveBridge(Collider c,Vector3 at)
  {
   if(c==null||liveBridgeIgnores.Count==0)return false;
   int id=c.GetInstanceID();
   for(int i=0;i<liveBridgeIgnores.Count;i++)
   {
    var pair=liveBridgeIgnores[i];
    if(pair.Value.Contains(id)&&BridgeContains(pair.Key,at))return true;
   }
   return false;
  }
  private NavGridFrame? TerritoryNavFrame()
  {
   if(cachedNavFrame.HasValue)return cachedNavFrame;
   var gm=terrainController==null?null:terrainController.GetChunkManager();
   if(gm==null)return null;
   var o=gm.WorldCellToWorldPosition(0,0);
   var vx=gm.WorldCellToWorldPosition(1,0)-o;vx.y=0;
   var vz=gm.WorldCellToWorldPosition(0,1)-o;vz.y=0;
   if(vx.sqrMagnitude<1e-6f||vz.sqrMagnitude<1e-6f)return null;
   double step=vx.magnitude*.5; // 0.325 m half-cell aligns every 1-cell road, bridge and door to exact grid lines.
   var frame=NavGridFrame.Oriented(o.x,o.z,vx.x,vx.z,vz.x,vz.z,step);
   int minX=int.MaxValue,maxX=int.MinValue,minY=int.MaxValue,maxY=int.MinValue;
   for(int cx=-20;cx<=80;cx++)
    for(int cy=-20;cy<=80;cy++)
    {
     var cell=gm.GetCellAtWorldCell(cx,cy);
     if(!cell.isValid)continue;
     var chunk=gm.FindChunkById(cell.chunkId);
     if(chunk==null)continue;
     if(cx<minX)minX=cx;if(cx>maxX)maxX=cx;
     if(cy<minY)minY=cy;if(cy>maxY)maxY=cy;
    }
   if(minX<=maxX&&minY<=maxY)
   {
    frame.HasBounds=true;
    frame.MinGX=minX*2-2;frame.MaxGX=maxX*2+2;
    frame.MinGZ=minY*2-2;frame.MaxGZ=maxY*2+2;
   }
   cachedNavFrame=frame;
   return cachedNavFrame;
  }
  private string TerrainKind(Vector3 p)
  {
   var gm=terrainController==null?null:terrainController.GetChunkManager();if(gm==null)return "Unknown";
   var xy=terrainController.WorldPositionToWorldCell(p);var cell=gm.GetCellAtWorldCell(xy.x,xy.y);
   var chunk=cell.isValid?gm.FindChunkById(cell.chunkId):null;
   return chunk==null?"Unknown":chunk.GetCellType(cell.localX,cell.localY).ToString();
  }
  private BoxCollider LiveBridge(LifePlaceableObject_ColliderGate gate)
  {
   if(gate==null||!gate.isActiveAndEnabled)return null;
   var lpo=gate.GetComponent<LifePlaceableObject>();
   // A water decoration alone is not a bridge. Require the game's native crossing
   // gate on an existing placed object, never a temporary placement preview.
   if(lpo==null||!lpo.HasWaterCell()||B.Read("Farm.Db",lpo)==null||(bool)B.Read("Layout.Temporary",lpo))return null;
   var box=gateBoxField.GetValue(gate) as BoxCollider;
   return box!=null&&box.enabled&&box.isTrigger&&box.gameObject.activeInHierarchy?box:null;
  }
  private bool BridgeContains(BoxCollider box,Vector3 p)
  {
   var q=box.transform.InverseTransformPoint(p)-box.center;var scale=box.transform.lossyScale;
   float rx=BodyRadius/Math.Max(.001f,Math.Abs(scale.x)),rz=BodyRadius/Math.Max(.001f,Math.Abs(scale.z));
   return Math.Abs(q.x)+rx<=box.size.x*.5f+.00001f&&Math.Abs(q.z)+rz<=box.size.z*.5f+.00001f&&Math.Abs(q.y)<=box.size.y*.5f+.1f;
  }
  private bool BridgeCovers(Vector3 a,Vector3 b)
  {foreach(var gate in terrainGates){var box=LiveBridge(gate);if(box!=null&&BridgeContains(box,a)&&BridgeContains(box,b))return true;}return false;}
  private bool SurfaceAllowed(Vector3 p,out bool bridge)
  {
   bridge=false;string kind=TerrainKind(p);if(kind=="Ground")return true;
   if(kind!="Water")return false;bridge=BridgeCovers(p,p);return bridge;
  }
  private bool SurfaceAllowed(Vector3 p){bool bridge;return SurfaceAllowed(p,out bridge);}
  private bool SurfaceSegmentAllowed(Vector3 a,Vector3 b)
  {
   var gm=terrainController==null?null:terrainController.GetChunkManager();if(gm==null)return false;
   // Native conversion includes the map rotation and centring offset. Use its cell
   // origin so rotated river maps receive exactly the same cell boundaries.
   var zero=gm.transform.InverseTransformPoint(gm.WorldCellToWorldPosition(0,0));
   var ca=gm.transform.InverseTransformPoint(a)-zero;var cb=gm.transform.InverseTransformPoint(b)-zero;
   var cuts=SurfaceSegments.Cuts(ca.x/GroundChunk.CELL_SIZE,ca.z/GroundChunk.CELL_SIZE,cb.x/GroundChunk.CELL_SIZE,cb.z/GroundChunk.CELL_SIZE,FlatDistance(a,b));
   for(int i=1;i<cuts.Length;i++)
   {
    var start=Vector3.Lerp(a,b,(float)cuts[i-1]);var end=Vector3.Lerp(a,b,(float)cuts[i]);
    string kind=TerrainKind(Vector3.Lerp(a,b,(float)((cuts[i-1]+cuts[i])*.5)));
    if(kind=="Ground")continue;
    if(kind!="Water"||!BridgeCovers(start,end))return false;
   }
   return true;
  }
  private bool SurfacePathAllowed(Vector3[] path)
  {if(path==null||path.Length==0)return false;if(!SurfaceAllowed(path[0]))return false;for(int i=1;i<path.Length;i++)if(!SurfaceSegmentAllowed(path[i-1],path[i]))return false;return SurfaceAllowed(path[path.Length-1]);}
  private bool BridgeGround(Collider collider)
  {
   // The native crossing gate can ignore the large floor collider together with
   // river-bank walls. That does not remove authored bridge support, but never
   // accepts arbitrary ignored decorations as a floor.
   if(collider==null||!collider.enabled||collider.isTrigger||!collider.gameObject.activeInHierarchy)return false;
   if(collider.GetComponentInParent<GroundChunkManager>()!=null&&collider.GetComponentInParent<LifePlaceableObject>()==null)return true;
   var lpo=collider.GetComponentInParent<LifePlaceableObject>();
   return lpo!=null&&terrainGates.Any(g=>g!=null&&g.GetComponent<LifePlaceableObject>()==lpo&&LiveBridge(g)!=null);
  }
  private RoutePoint[] BridgeRouteGuides()
  {
   var points=new List<RoutePoint>();
   foreach(var gate in terrainGates)
   {
    var box=LiveBridge(gate);if(box==null)continue;
    float sx=Math.Max(.001f,Math.Abs(box.transform.lossyScale.x)),sz=Math.Max(.001f,Math.Abs(box.transform.lossyScale.z));
    bool alongZ=box.size.z*sz>=box.size.x*sx;
    float scale=alongZ?sz:sx,crossScale=alongZ?sx:sz;
    float half=(alongZ?box.size.z:box.size.x)*.5f+.55f/scale;
    int count=Math.Max(2,(int)Math.Ceiling(half*2*scale/.3f));
    for(int i=0;i<=count;i++)
    {
     var local=box.center;local.y-=box.size.y*.5f;
     float offset=-half+half*2*i/count;
     if(alongZ)local.z+=offset;else local.x+=offset;
     points.Add(Point(box.transform.TransformPoint(local)));
    }
    // Add lateral exit fan points on both banks so bridges whose straight exit meets a decoration can turn cleanly.
    foreach(float sign in new[]{-1f,1f})foreach(float side in new[]{-.5f,.5f})
    {
     var local=box.center;local.y-=box.size.y*.5f;
     float endOff=sign*((alongZ?box.size.z:box.size.x)*.5f+.4f/scale);
     float sideOff=side/crossScale;
     if(alongZ){local.z+=endOff;local.x+=sideOff;}else{local.x+=endOff;local.z+=sideOff;}
     points.Add(Point(box.transform.TransformPoint(local)));
    }
   }
   foreach(var door in terrainDoors)
   {
    if(door==null||!door.isActiveAndEnabled)continue;
    var anim=doorAnimatorField==null?null:doorAnimatorField.GetValue(door) as Animator;
    if(anim==null||!anim.gameObject.activeInHierarchy)continue;
    var trig=door.GetComponentsInChildren<Collider>(false).FirstOrDefault(c=>c!=null&&c.enabled&&c.isTrigger&&c.gameObject.activeInHierarchy);
    if(trig==null)continue;
    var ctr=trig.bounds.center;ctr.y=trig.bounds.min.y+.1f;
    var fwd=door.transform.forward;fwd.y=0;if(fwd.sqrMagnitude<.01f)fwd=Vector3.forward;fwd.Normalize();
    var rgt=door.transform.right;rgt.y=0;if(rgt.sqrMagnitude<.01f)rgt=Vector3.right;rgt.Normalize();
    points.Add(Point(ctr));
    points.Add(Point(ctr+fwd*.45f));points.Add(Point(ctr-fwd*.45f));
    points.Add(Point(ctr+rgt*.45f));points.Add(Point(ctr-rgt*.45f));
   }
   return points.ToArray();
  }
  private string SurfaceContext()
  {
   var gm=terrainController==null?null:terrainController.GetChunkManager();
   return (gm==null?"missing":gm.GetInstanceID().ToString())+"/"+string.Join(";",terrainGates.OrderBy(g=>g==null?0:g.GetInstanceID()).Select(g=>{var b=LiveBridge(g);return b==null?"missing":b.GetInstanceID()+"/"+b.transform.position.ToString("F4")+"/"+b.transform.eulerAngles.ToString("F3")+"/"+b.transform.lossyScale.ToString("F4")+"/"+b.center.ToString("F4")+"/"+b.size.ToString("F4");}).ToArray());
  }
 }
}
