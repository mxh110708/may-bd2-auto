using System;
using System.Linq;
using System.Reflection;
using UnityEngine;
namespace BD2Territory.Runtime
{
 internal sealed partial class RuntimeEngine
 {
  private static readonly FieldInfo controllerField=typeof(MoveController).GetFields(BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic).Single(f=>f.FieldType==typeof(CharacterController));
  internal static CharacterController MovementBody(PlayerMoveController movement)=>movement==null?null:controllerField.GetValue(movement) as CharacterController;
  private CharacterController Body=>MovementBody(move);
  private static readonly FieldInfo normalStepField=typeof(PlayerMoveController).GetField(TerritoryClient.NormalStepFieldName,BindingFlags.Instance|BindingFlags.Public|BindingFlags.NonPublic);
  private int stepBodyId;private float normalStep;
  private float StepHeight
  {
   get{var body=Body;if(body==null)return 0;if(stepBodyId!=body.GetInstanceID()){stepBodyId=body.GetInstanceID();normalStep=0;}
    // PlayerMoveController temporarily sets stepOffset=0 after a side collision. Do not
    // fossilize that transient recovery frame as a map-wide ban on all steps.
    normalStep=Math.Max(body.stepOffset,Convert.ToSingle(normalStepField.GetValue(move)));return Math.Max(0,normalStep*Math.Abs(body.transform.lossyScale.y));}
  }
  private float RootLift
  {
   get{var body=Body;if(body==null)return .18f;float half=Math.Max(BodyRadius,body.height*Math.Abs(body.transform.lossyScale.y)*.5f);return half+Skin-(body.transform.position-player.transform.position).y-body.transform.TransformVector(body.center).y;}
  }
  private void BodyCapsule(Vector3 root,out Vector3 low,out Vector3 high,out float radius)
  {
   var body=Body;radius=BodyRadius;
   var center=body==null?root+Vector3.up*.4f:root+(body.transform.TransformPoint(body.center)-player.transform.position);
   float half=body==null?.4f:Math.Max(radius,body.height*Math.Abs(body.transform.lossyScale.y)*.5f);
   low=center-Vector3.up*(half-radius);high=center+Vector3.up*(half-radius);
  }
  private float BodyRadius
  {get{var body=Body;return body==null?.24f:Math.Max(.01f,body.radius*Math.Max(Math.Abs(body.transform.lossyScale.x),Math.Abs(body.transform.lossyScale.z)));}}
  // PhysX inflates CharacterController horizontally by skinWidth (0.24 + 0.08 = 0.32 m in BD2).
  // Retain 2 cm of skin contact compliance so 1-cell (0.65 m) corridors and doors stay passable
  // while stopping the planner from grazing fences/bushes at 0.25-0.29 m and climbing onto them.
  private float ContactRadius=>BodyRadius+Math.Max(0f,Skin-.02f);
  private float SlopeLimit=>Body==null?45:Body.slopeLimit;
  private float Skin=>Body==null?0:Math.Max(0,Body.skinWidth*Math.Abs(Body.transform.lossyScale.y));
  // Use the same collision pair/layer rules for floor rays and body sweeps.
  // Auto-opening DoorController leaves and live ColliderGate-ignored colliders inside
  // the gate are excluded from solid obstacle checks so doors and bridges stay traversable.
  private bool MovementCollider(Collider collider)=>MovementCollider(collider,true,null);
  private bool MovementCollider(Collider collider,bool allowAutoDoor,Vector3? atPoint)
  {
   if(collider==null||!collider.enabled||!collider.gameObject.activeInHierarchy||collider.isTrigger||collider.transform.IsChildOf(player.transform))return false;
   if(allowAutoDoor&&IsAutoDoorLeaf(collider))return false;
   if(atPoint.HasValue&&IgnoredByLiveBridge(collider,atPoint.Value))return false;
   var own=Body;int layer=own==null?player.gameObject.layer:own.gameObject.layer;
   return !Physics.GetIgnoreLayerCollision(layer,collider.gameObject.layer)&&(own==null||!Physics.GetIgnoreCollision(own,collider));
  }
  // True triangle/box-accurate clearance: lifts ONLY the capsule bottom slightly off the
  // floor surface instead of testing the entire collider's world AABB max.y. This prevents
  // composite MeshColliders (Lumberyard, Quarry, houses) from falsely blocking flat rims.
  private void ClearanceCapsule(Vector3 root,float bottomOffsetAboveFloor,out Vector3 low,out Vector3 high,out float radius)
  {
   BodyCapsule(root,out low,out high,out radius);
   float floor=root.y-RootLift;
   float wantedBottom=floor+bottomOffsetAboveFloor;
   float currentBottom=low.y-radius;
   if(wantedBottom>currentBottom)
   {
    float lift=wantedBottom-currentBottom;
    low.y+=lift;
    if(high.y<low.y)high.y=low.y;
   }
  }
  private bool StandClear(Vector3 p)
  {
   Vector3 low,high;float radius;
   // BodyCapsule bottom is already at floor + Skin (0.08 m in BD2). Ensure at least 2 cm off the floor.
   // Standing at an interaction point (ore/tree/farm) uses the true core BodyRadius (0.235 m)
   // because PhysX's skinWidth permits close contact inside narrow gathering sectors.
   ClearanceCapsule(p,Math.Max(.02f,Skin),out low,out high,out radius);
   return !Physics.OverlapCapsule(low,high,Math.Max(.01f,radius-.005f),~0,QueryTriggerInteraction.Ignore).Any(c=>MovementCollider(c,true,p));
  }
  private bool TraversalClear(Vector3 p)
  {
   // First test standing clearance without stepping using core radius for gathering objects
   // and inflated ContactRadius (0.30 m) above StepHeight for fences/bushes/walls.
   Vector3 low,high;float radius;
   ClearanceCapsule(p,Math.Max(.02f,Skin),out low,out high,out radius);
   float coreRadius=Math.Max(.01f,radius-.005f);
   var contacts=Physics.OverlapCapsule(low,high,coreRadius,~0,QueryTriggerInteraction.Ignore).Where(c=>MovementCollider(c,true,p)).ToArray();
   if(contacts.Any(c=>c is CharacterController||c.GetComponentInParent<LifeGatheringObject>()!=null))return false;
   // Exact native step clearance with PhysX horizontal skin inflation (ContactRadius):
   // flat 0.28 m curbs clear cleanly, while 0.40-0.55 m fences and 0.70 m bushes stay
   // blocked within 0.30 m so the CharacterController does not graze and perch onto them.
   ClearanceCapsule(p,StepHeight+.02f,out low,out high,out radius);
   return !Physics.OverlapCapsule(low,high,ContactRadius,~0,QueryTriggerInteraction.Ignore).Any(c=>MovementCollider(c,true,p)&&!(c is CharacterController)&&c.GetComponentInParent<LifeGatheringObject>()==null);
  }
  private bool IsJumpableLowObstacleAt(Vector3 point,float baseFloorY)
  {
   // Must genuinely have a solid low obstacle blocking walking (above StepHeight)
   // AND clearing below the conservative 30fps jump peak (~0.78 m). Empty water/void
   // or tall 2m+ houses/20m WallLayer river walls return false in 1-2 quick queries.
   Vector3 low,high;float radius;
   var probeRoot=new Vector3(point.x,baseFloorY+RootLift,point.z);
   float checkRadius=Math.Max(.05f,ContactRadius-.02f);
   ClearanceCapsule(probeRoot,StepHeight+.02f,out low,out high,out radius);
   var lowHits=Physics.OverlapCapsule(low,high,checkRadius,~0,QueryTriggerInteraction.Ignore);
   bool hasLowBlocker=false;
   for(int i=0;i<lowHits.Length;i++)
   {
    var c=lowHits[i];
    if(!MovementCollider(c,true,probeRoot))continue;
    if(c is CharacterController||c.GetComponentInParent<LifeGatheringObject>()!=null)return false;
    hasLowBlocker=true;break;
   }
   if(!hasLowBlocker)return false;
   ClearanceCapsule(probeRoot,.78f,out low,out high,out radius);
   return !Physics.OverlapCapsule(low,high,checkRadius,~0,QueryTriggerInteraction.Ignore).Any(c=>MovementCollider(c,true,probeRoot));
  }
  private bool GroundPoint(Vector3 desired,out Vector3 point,bool clearance=true)
  {
   float maxRise=(float)TraversalRules.MaxWalkRise(StepHeight,Skin);
   float maxDrop=(float)TraversalRules.MaxWalkDrop(StepHeight,Skin);
   return GroundPointBounded(desired,out point,clearance,maxRise,maxDrop);
  }
  private bool GroundPointBounded(Vector3 desired,out Vector3 point,bool clearance,float maxRise,float maxDrop)
  {
   point=desired;bool bridge;if(!SurfaceAllowed(desired,out bridge))return false;
   float floor=desired.y-RootLift;
   float rayTop=floor+maxRise+.08f;
   float rayDist=maxRise+maxDrop+.16f;
   bool found=false;float bestY=float.NegativeInfinity;
   foreach(var hit in Physics.RaycastAll(new Vector3(desired.x,rayTop,desired.z),Vector3.down,rayDist,~0,QueryTriggerInteraction.Ignore))
   {
    if(!ValidSupportHit(hit,desired,bridge,floor,maxRise,maxDrop))continue;
    if(hit.point.y>bestY){bestY=hit.point.y;found=true;}
   }
   // Only pay for a foot-hemisphere SphereCast when the center ray missed or landed
   // with an overlapping curb/rim (e.g. Lumberyard 008_1 edge). Flat open tiles skip it.
   bool rayStandOk=found&&StandClear(new Vector3(desired.x,bestY+RootLift,desired.z));
   if(!rayStandOk)
   {
    float footRadius=Math.Max(.05f,BodyRadius*.85f);
    float sphereTop=floor+maxRise+footRadius+.06f;
    bool foundSphere=false;float bestSphereY=float.NegativeInfinity;
    foreach(var hit in Physics.SphereCastAll(new Vector3(desired.x,sphereTop,desired.z),footRadius,Vector3.down,maxRise+maxDrop+footRadius+.12f,~0,QueryTriggerInteraction.Ignore))
    {
     // Foot-hemisphere support applies only to flat horizontal ledges/curbs (normal.y >= 0.90),
     // never sloped shoulders of bushes or rocks.
     if(hit.normal.y<.9f||!ValidSupportHit(hit,desired,bridge,floor,maxRise,maxDrop))continue;
     if(hit.point.y>bestSphereY){bestSphereY=hit.point.y;foundSphere=true;}
    }
    if(foundSphere&&(!found||bestSphereY>bestY))
    {
     var sphereRoot=new Vector3(desired.x,bestSphereY+RootLift,desired.z);
     // Accept a sphere-lifted ledge only when the full capsule actually stands clear on top of it,
     // preventing double-stepping onto the side of a taller prop via TraversalClear.
     if(StandClear(sphereRoot)){bestY=bestSphereY;found=true;rayStandOk=true;}
    }
   }
   if(!found)return false;
   point=new Vector3(desired.x,bestY+RootLift,desired.z);
   return !clearance||rayStandOk||StandClear(point);
  }
  private bool GroundPointFromAir(Vector3 airPoint,float searchTopY,out Vector3 point)
  {
   point=airPoint;bool bridge;if(!SurfaceAllowed(airPoint,out bridge))return false;
   float minFloor=airPoint.y-RootLift-.12f;
   float top=Math.Max(searchTopY,airPoint.y)+.12f;
   float dist=Math.Max(.25f,top-minFloor+.1f);
   bool found=false;float bestY=float.NegativeInfinity;
   foreach(var hit in Physics.RaycastAll(new Vector3(airPoint.x,top,airPoint.z),Vector3.down,dist,~0,QueryTriggerInteraction.Ignore))
   {
    var c=hit.collider;
    if(!(MovementCollider(c,true,airPoint)||bridge&&BridgeGround(c))||!TraversalRules.WalkableNormal(hit.normal.y,SlopeLimit))continue;
    if(c is CharacterController||c.GetComponentInParent<LifeGatheringObject>()!=null)continue;
    if(hit.point.y>searchTopY+.02f||hit.point.y<minFloor)continue;
    if(hit.point.y>bestY){bestY=hit.point.y;found=true;}
   }
   if(!found)return false;
   point=new Vector3(airPoint.x,bestY+RootLift,airPoint.z);
   return StandClear(point);
  }
  private bool ValidSupportHit(RaycastHit hit,Vector3 desired,bool bridge,float floor,float maxRise,float maxDrop)
  {
   var collider=hit.collider;
   if(!(MovementCollider(collider,true,desired)||bridge&&BridgeGround(collider)))return false;
   if(!TraversalRules.WalkableNormal(hit.normal.y,SlopeLimit))return false;
   if(collider is CharacterController||collider.GetComponentInParent<LifeGatheringObject>()!=null)return false;
   float dy=hit.point.y-floor;
   return dy<=maxRise&&-dy<=maxDrop;
  }
  private Collider Obstacle(Vector3 from,Vector3 to)
  {
   var delta=to-from;delta.y=0;if(delta.sqrMagnitude<.0001f)return null;
   var mid=(from+to)*.5f;
   float fromFloor=from.y-RootLift,toFloor=to.y-RootLift;
   float hiRoot=Math.Max(from.y,to.y);
   Vector3 low,high;float radius;
   ClearanceCapsule(new Vector3(from.x,hiRoot,from.z),Math.Max(.02f,Skin),out low,out high,out radius);
   float coreRadius=Math.Max(.01f,radius-.005f);
   var hits=Physics.CapsuleCastAll(low,high,ContactRadius,delta.normalized,delta.magnitude,~0,QueryTriggerInteraction.Ignore)
    .Where(h=>MovementCollider(h.collider,true,mid)&&!TraversalRules.WalkableNormal(h.normal.y,SlopeLimit))
    .OrderBy(h=>h.distance).ToArray();
   if(hits.Length==0)return null;
   // Any hit against a tree, ore, or CharacterController is never step-able,
   // verified at coreRadius so the player can still walk right into narrow gathering sectors.
   if(hits.Any(h=>h.collider is CharacterController||h.collider.GetComponentInParent<LifeGatheringObject>()!=null))
   {
    var coreHit=Physics.CapsuleCastAll(low,high,coreRadius,delta.normalized,delta.magnitude,~0,QueryTriggerInteraction.Ignore)
     .Where(h=>MovementCollider(h.collider,true,mid)&&(h.collider is CharacterController||h.collider.GetComponentInParent<LifeGatheringObject>()!=null))
     .OrderBy(h=>h.distance).FirstOrDefault();
    if(coreHit.collider!=null)return coreHit.collider;
   }
   // Re-test non-gathering obstacles with the capsule bottom lifted above step-able curbs
   // when ascending/flat (minFloor + StepHeight + 0.02 m), or above the trailing ledge lip
   // when stepping down off an elevated prop (fromFloor + 0.15 m; landing clearance at `to`
   // is verified separately by TraversalClear).
   float stepBottomAboveHiFloor=toFloor<fromFloor-.08f
    ?Math.Max(Math.Max(.02f,Skin),.15f)
    :Math.Max(Math.Max(.02f,Skin),Math.Min(fromFloor,toFloor)+StepHeight+.02f-(hiRoot-RootLift));
   ClearanceCapsule(new Vector3(from.x,hiRoot,from.z),stepBottomAboveHiFloor,out low,out high,out radius);
   var upperHits=Physics.CapsuleCastAll(low,high,ContactRadius,delta.normalized,delta.magnitude,~0,QueryTriggerInteraction.Ignore)
    .Where(h=>MovementCollider(h.collider,true,mid)&&!(h.collider is CharacterController)&&h.collider.GetComponentInParent<LifeGatheringObject>()==null&&!TraversalRules.WalkableNormal(h.normal.y,SlopeLimit)&&!(toFloor<fromFloor-.08f&&h.distance>0&&Vector3.Dot(h.normal,delta.normalized)>.1f))
    .OrderBy(h=>h.distance).ToArray();
   if(upperHits.Length==0)return null;
   // If the player starts or lands inside the 0.24-0.30 m soft PhysX skin zone of a prop/wall
   // (h.distance == 0), allow moving strictly outward into clear space when the core 0.235 m
   // capsule clears the sweep and the destination `to` no longer touches that collider at ContactRadius.
   if(upperHits.All(h=>h.distance<=.001f))
   {
    var coreUpper=Physics.CapsuleCastAll(low,high,coreRadius,delta.normalized,delta.magnitude,~0,QueryTriggerInteraction.Ignore)
     .Where(h=>MovementCollider(h.collider,true,mid)&&!(h.collider is CharacterController)&&h.collider.GetComponentInParent<LifeGatheringObject>()==null&&!TraversalRules.WalkableNormal(h.normal.y,SlopeLimit)&&!(toFloor<fromFloor-.08f&&h.distance>0&&Vector3.Dot(h.normal,delta.normalized)>.1f))
     .OrderBy(h=>h.distance).FirstOrDefault();
    if(coreUpper.collider==null)
    {
     Vector3 toLow,toHigh;float toRad;
     ClearanceCapsule(new Vector3(to.x,hiRoot,to.z),stepBottomAboveHiFloor,out toLow,out toHigh,out toRad);
     var toOverlap=Physics.OverlapCapsule(toLow,toHigh,ContactRadius,~0,QueryTriggerInteraction.Ignore);
     if(!upperHits.Any(h=>toOverlap.Contains(h.collider)))return null;
    }
   }
   return upperHits[0].collider;
  }
 }
}
