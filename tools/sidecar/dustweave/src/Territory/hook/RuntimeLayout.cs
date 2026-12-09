using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization.Json;
using FieldEvent.Life;
using FieldEvent.Life.Chunk;
using Proto.Design.common;
using Proto.Net;
using UnityEngine;
using B=BD2Territory.Runtime.TerritoryBindings;
namespace BD2Territory.Runtime
{
 internal sealed partial class RuntimeEngine
 {
  private static readonly FieldInfo lpoRotationField=typeof(LifePlaceableObject).GetField("_rotationType",BindingFlags.Instance|BindingFlags.NonPublic);
  private static readonly FieldInfo lpoGridWidthField=typeof(LifePlaceableObject).GetField("_gridWidth",BindingFlags.Instance|BindingFlags.NonPublic);
  private static readonly FieldInfo lpoGridHeightField=typeof(LifePlaceableObject).GetField("_gridHeight",BindingFlags.Instance|BindingFlags.NonPublic);
  private static readonly FieldInfo chunkIdField=typeof(GroundChunk).GetField("_chunkId",BindingFlags.Instance|BindingFlags.NonPublic);
  private static readonly FieldInfo chunkLockedField=typeof(GroundChunk).GetField("_isLocked",BindingFlags.Instance|BindingFlags.NonPublic);
  private static readonly PropertyInfo lifeObjectGroupUnlockProp=typeof(LifeObjectGroupTable).GetProperty("UnlockContentValue")??typeof(LifeObjectGroupTable).GetProperty("UnlockContentLevel");
  private static int ObjectGroupUnlockValue(LifeObjectGroupTable g){if(lifeObjectGroupUnlockProp==null)throw new MissingMemberException("LifeObjectGroupTable","UnlockContentValue");return Convert.ToInt32(lifeObjectGroupUnlockProp.GetValue(g,null));}
  private static readonly int groundCellTypeValue=ResolveCellTypeValue("Ground",1);
  private static readonly int waterCellTypeValue=ResolveCellTypeValue("Water",2);
  private readonly Dictionary<int,LayoutFootprint> footprintCache=new Dictionary<int,LayoutFootprint>();
  private readonly Queue<int> layoutProbeQueue=new Queue<int>();
  private int layoutProbeTotal,layoutProbeDone,layoutProbeActiveId,layoutBeforeCount;
  private bool layoutProbePending,layoutProbeReturned;
  private GameObject layoutProbeResult;
  private long lastLayoutWorld,layoutAt,layoutBeforeOwned,layoutPreviewStartedAt,layoutLastWaitStatusAt;private LayoutWorld layoutWorld;private LayoutRequest layoutJob;private LayoutStatus layoutStatus=new LayoutStatus();
  private LayoutQuote layoutQuote;private LayoutCraftItem[] layoutCraftQueue=new LayoutCraftItem[0];private string preparedSignature="",layoutJournal="";private int layoutStep,layoutIndex;private bool layoutOwnPreview,layoutLoaded,layoutAsyncPreview,layoutCraftWasPrepared;
  private AvatarLifeHousingEditUI housing;private AvatarLifeHousingEditUI_EditUI editor;
  private static int ResolveCellTypeValue(string name,int fallback)
  {
   try
   {
    var ret=typeof(GroundChunk).GetMethod("GetCellType",new[]{typeof(int),typeof(int)})?.ReturnType;
    if(ret!=null&&ret.IsEnum)return Convert.ToInt32(Enum.Parse(ret,name));
   }
   catch{}
   return fallback;
  }
  private void ResetLayoutSceneState()
  {
   ClearProbeState();
   housing=null;editor=null;
   layoutOwnPreview=false;layoutLoaded=false;layoutAsyncPreview=false;layoutPreviewStartedAt=0;layoutLastWaitStatusAt=0;
   if(layoutStep!=3)layoutStep=0;
  }
  private static long CraftingTotalOwned(IEnumerable<ItemDBInfo> materials,int objectId)=>materials==null?0:materials.Where(v=>v.Id==objectId).Sum(v=>(long)v.Count);
  private List<ItemDBInfo> CraftIngredients(LifeCraftingObjectTable t,int count)
  {
   if(count<=0)throw new InvalidOperationException("制作数量无效");
   if(t.RequireItemId.Count==0||t.RequireItemId.Count!=t.RequireItemType.Count||t.RequireItemCount.Count<t.RequireItemId.Count||t.RequireItemType.Any(tp=>tp!=66))throw new InvalidOperationException("家具制作配方不受支持");
   var selected=new List<ItemDBInfo>();
   for(int i=0;i<t.RequireItemId.Count;i++)
   {
    int itemId=t.RequireItemId[i];int needed=checked(t.RequireItemCount[i]*count);
    if(needed<=0)continue;
    var ids=new List<int>{itemId};
    var part=(List<ItemDBInfo>)B.Invoke("Cooking.SelectItems",ids,needed);
    if(part==null||part.Any(v=>v.Id!=itemId||v.Count<=0||v.KeepFlag!=0||v.IsDisableSlot)||part.Sum(v=>(long)v.Count)!=needed)throw new InvalidOperationException("制作原料不足或存在锁定物品，无法继续制作");
    selected.AddRange(part);
   }
   return selected;
  }
  private static T ReadLayoutFile<T>(string path) where T:class
  {if(BD2.LocalIpc.RuntimeFiles.Handles(path)){var bytes=BD2.LocalIpc.RuntimeFiles.Read(path);if(bytes==null)return null;if(bytes.Length>2000000)throw new InvalidDataException("Layout request exceeds 2 MB");using(var memory=new MemoryStream(bytes))return (T)new DataContractJsonSerializer(typeof(T)).ReadObject(memory);}if(!File.Exists(path))return null;using(var f=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete)){if(f.Length>2000000)throw new InvalidOperationException("布局文件超过 2 MB");return (T)new DataContractJsonSerializer(typeof(T)).ReadObject(f);}}
  private GroundChunkManager LayoutGround()=>UnityEngine.Object.FindObjectsOfType<GroundChunkManager>().FirstOrDefault(B.Active);
  private LifeChunkController LayoutController()=>UnityEngine.Object.FindObjectsOfType<LifeChunkController>().FirstOrDefault(B.Active);
  private static LayoutFootprint ExtractFootprint(int objectId,LifePlaceableObject lpo)
  {
   if(lpo==null)return null;
   int rotKind=LayoutRotationKind.FourWay;
   try
   {
    var rotVal=lpoRotationField==null?null:lpoRotationField.GetValue(lpo);
    string name=rotVal==null?"":rotVal.ToString();
    if(name=="NoRotation")rotKind=LayoutRotationKind.NoRotation;
    else if(name=="Flip")rotKind=LayoutRotationKind.Flip;
    else if(name=="FourWayEach")rotKind=LayoutRotationKind.FourWayEach;
    else if(name=="FourWay")rotKind=LayoutRotationKind.FourWay;
    else if(!lpo.IsRotationAllowed(90))rotKind=LayoutRotationKind.NoRotation;
    else if(!lpo.IsRotationAllowed(180))rotKind=LayoutRotationKind.Flip;
   }
   catch
   {
    rotKind=!lpo.IsRotationAllowed(90)?LayoutRotationKind.NoRotation:!lpo.IsRotationAllowed(180)?LayoutRotationKind.Flip:LayoutRotationKind.FourWay;
   }
   int width=lpoGridWidthField==null?1:Convert.ToInt32(lpoGridWidthField.GetValue(lpo));
   int height=lpoGridHeightField==null?1:Convert.ToInt32(lpoGridHeightField.GetValue(lpo));
   var anchor=lpo.GetAnchorPosition();
   if(anchor.x<0||anchor.y<0)anchor=new Vector2Int(0,0);
   var cells=new List<LayoutCellOffset>();
   for(int y=0;y<height;y++)for(int x=0;x<width;x++)
   {
    var cd=lpo.GetCellData(x,y);
    if(!cd.isOccupied)continue;
    cells.Add(new LayoutCellOffset{X=x-anchor.x,Y=y-anchor.y,Water=(int)cd.cellType==waterCellTypeValue});
   }
   if(cells.Count==0)cells.Add(new LayoutCellOffset{X=0,Y=0,Water=lpo.HasWaterCell()});
   return new LayoutFootprint{ObjectId=objectId,RotationKind=rotKind,Cells=cells.ToArray()};
  }
  private void HarvestSceneFootprints()
  {
   foreach(var lpo in UnityEngine.Object.FindObjectsOfType<LifePlaceableObject>())
   {
    if(!B.Active(lpo)||(bool)B.Read("Layout.Temporary",lpo))continue;
    var db=B.Read("Farm.Db",lpo) as LifeWorldObjectDBInfo;
    if(db==null||db.ObjectId<=0||footprintCache.ContainsKey(db.ObjectId))continue;
    var fp=ExtractFootprint(db.ObjectId,lpo);
    if(fp!=null&&fp.Valid)footprintCache[db.ObjectId]=fp;
   }
  }
  private string ReadChunkTerrain(int worldId,int chunkId,GroundChunk chunk)
  {
   if(chunk==null)return "";
   var chars=new char[100];
   for(int y=0;y<10;y++)for(int x=0;x<10;x++)
   {
    int kind=(int)chunk.GetCellType(x,y);
    chars[y*10+x]=kind==waterCellTypeValue?'W':kind==groundCellTypeValue?'G':'N';
   }
   return new string(chars);
  }
  private string ResolvePrefabPath(int objectId)
  {
   var g=(LifeObjectGroupTable)B.Invoke("Tables.Object",objectId);
   if(g==null)return "";
   if(g.ObjectType==3)
   {
    var b=(LifeBuildingObjectTable)B.Invoke("Tables.Building",g.Id);
    return b==null||string.IsNullOrEmpty(b.PrefabName)?"":(string)B.Invoke("Layout.PrefabPath",Define_LifeObjectType.LifeBuildingObject,b.PrefabName);
   }
   if(g.ObjectType==4)
   {
    var d=(LifeDecoObjectTable)B.Invoke("Tables.Deco",g.Id);
    return d==null||string.IsNullOrEmpty(d.PrefabName)?"":(string)B.Invoke("Layout.PrefabPath",Define_LifeObjectType.LifeDecoObject,d.PrefabName);
   }
   if(g.ObjectType==1)
   {
    var c=(LifeCraftingObjectTable)B.Invoke("Tables.Crafting",g.Id);
    return c==null||string.IsNullOrEmpty(c.PrefabName)?"":(string)B.Invoke("Layout.PrefabPath",Define_LifeObjectType.LifeCraftingObject,c.PrefabName);
   }
   return "";
  }
  private LayoutWorldType[] ReadWorldTypes()
  {
   var list=new List<LayoutWorldType>();
   var ids=B.Invoke("Tables.WorldIds") as IEnumerable<int>;
   if(ids!=null)
   {
    foreach(var wid in ids)
    {
     var wt=B.Invoke("Tables.World",wid) as LifeWorldTable;
     if(wt==null)continue;
     string name=wt.NameTextId>0?(string)B.Invoke("Text.Name",wt.NameTextId):"";
     list.Add(new LayoutWorldType{Id=wt.Id,Name=name??""});
    }
   }
   return list.OrderBy(v=>v.Id).ToArray();
  }
  private LayoutWorld CaptureLayoutWorld(long now)
  {
   var user=(UserDBInfo)B.Read("Account.User",null);var life=(LifeUserDBInfo)B.Read("Inventory.User",null);var gm=LayoutGround();
   if(user==null||user.OwnerIndex<=0||life==null||gm==null)throw new InvalidOperationException("等待领地账号与地图载入。");
   HarvestSceneFootprints();
   var w=new LayoutWorld{Account=user.OwnerIndex.ToString(),WorldId=life.LifeWorldId,ProcessId=pid,CapturedUtcTicks=DateTime.UtcNow.Ticks,MapYaw=(int)Math.Round(gm.transform.eulerAngles.y),WorldTypes=ReadWorldTypes()};
   var unlockedIds=new HashSet<int>(life.ChunkId);
   var chunkMap=new Dictionary<int,LayoutChunk>();
   foreach(var chunk in gm.GetComponentsInChildren<GroundChunk>(true))
   {
    if(chunk==null)continue;
    int cid=chunkIdField==null?-1:Convert.ToInt32(chunkIdField.GetValue(chunk));
    if(cid<0)continue;
    var xy=gm.GetChunkGridPosition(chunk);
    if(xy.x<0||xy.y<0)continue;
    bool locked=chunkLockedField!=null&&(bool)chunkLockedField.GetValue(chunk);
    chunkMap[cid]=new LayoutChunk{Id=cid,X=xy.x,Y=xy.y,Unlocked=unlockedIds.Contains(cid)&&!locked,Terrain=ReadChunkTerrain(life.LifeWorldId,cid,chunk)};
   }
   foreach(var id in life.ChunkId)
   {
    if(chunkMap.ContainsKey(id))continue;
    var c=gm.FindChunkById(id);if(c==null)continue;
    var xy=gm.GetChunkGridPosition(c);
    chunkMap[id]=new LayoutChunk{Id=id,X=xy.x,Y=xy.y,Unlocked=true,Terrain=ReadChunkTerrain(life.LifeWorldId,id,c)};
   }
   w.Chunks=chunkMap.Values.OrderBy(v=>v.Id).ToArray();
   var cache=B.Read("Inventory.World",null) as IEnumerable<LifeWorldObjectPlaceDBInfo>;if(cache==null)throw new InvalidOperationException("等待服务器布局缓存。");
   var materials=B.Read("Inventory.Materials",null) as IEnumerable<ItemDBInfo>;
   var materialList=materials==null?new List<ItemDBInfo>():materials.ToList();
   var defaults=(LifeDefaultTable)B.Read("Tables.Default",null);
   w.CraftingSlotsUsed=materialList.Count;
   w.CraftingSlotLimit=defaults==null||defaults.DefaultCraftingInvenSlotCount<=0?100:defaults.DefaultCraftingInvenSlotCount;
   var groups=((IEnumerable<LifeObjectGroupTable>)B.Invoke("Tables.Objects")).ToArray();var items=new List<LayoutItem>();
   var buildingById=new Dictionary<int,LifeBuildingObjectTable>();
   foreach(var g in groups.Where(v=>v.IsUserEditable!=0&&(v.ObjectType==1||v.ObjectType==3||v.ObjectType==4)))
   {
    var item=new LayoutItem{Id=g.Id,Name=(string)B.Invoke("Text.Name",g.NameTextId),ObjectType=g.ObjectType,Layer=g.LayerLevel,OverlapLayers=g.AntiOverlapLayerLevel.ToArray(),MinCount=g.MinCount,MaxCount=g.MaxCount,LayerLimit=g.ObjectType==4?Convert.ToInt32(B.Invoke("Layout.LayerLimit",g.LayerLevel)):0,Unlocked=(bool)B.Invoke("Layout.Unlocked",g.UnlockContentType,ObjectGroupUnlockValue(g))};
    if(footprintCache.TryGetValue(g.Id,out var fp)&&fp.Valid){item.RotationKind=fp.RotationKind;item.Cells=fp.Cells;}
    if(g.ObjectType==1)
    {
     long totalOwned=CraftingTotalOwned(materialList,g.Id);
     long owned=Math.Max(0,totalOwned-cache.Sum(c=>c.Object.Count(v=>v.ObjectId==g.Id)));
     item.TotalOwned=totalOwned;
     item.Costs=new[]{new LayoutCost{Type=65,Id=g.Id,Name=item.Name+"（库存家具）",Count=1,Owned=owned}};
     var craftTable=(LifeCraftingObjectTable)B.Invoke("Tables.Crafting",g.Id);
     if(craftTable!=null)
     {
      int[] ctypes=craftTable.RequireItemType.ToArray(),cids=craftTable.RequireItemId.ToArray(),ccounts=craftTable.RequireItemCount.ToArray();
      if(cids.Length>0&&cids.Length==ctypes.Length&&ccounts.Length>=cids.Length&&!ctypes.Any(t=>t!=66))
      {
       item.CraftCosts=cids.Select((id,i)=>{var table=(LifeItemTable)B.Invoke("Tables.ItemById",id);return new LayoutCost{Type=ctypes[i],Id=id,Name=table==null?"材料 "+id:(string)B.Invoke("Text.Name",table.NameTextId),Count=ccounts[i],Owned=Convert.ToInt64(B.Invoke("Inventory.Count",id))};}).ToArray();
      }
     }
     items.Add(item);continue;
    }
    int[] types,ids,counts;
    if(g.ObjectType==3){var b=(LifeBuildingObjectTable)B.Invoke("Tables.Building",g.Id);if(b==null)continue;buildingById[g.Id]=b;item.Function=b.FunctionType;types=b.RequireItemType.ToArray();ids=b.RequireItemId.ToArray();counts=b.RequireItemCount.ToArray();}
    else {var b=(LifeDecoObjectTable)B.Invoke("Tables.Deco",g.Id);if(b==null)continue;types=b.RequireItemType.ToArray();ids=b.RequireItemId.ToArray();counts=b.RequireItemCount.ToArray();}
    if(ids.Length!=types.Length||counts.Length<ids.Length||types.Any(t=>t!=64&&t!=66))continue;
    // The native decoration placement request consumes only FirstOrDefault; refuse multi-cost decorations.
    if(g.ObjectType==4&&ids.Length>1)continue;
    item.Costs=ids.Select((id,i)=>{var table=(LifeItemTable)B.Invoke("Tables.ItemById",id);return new LayoutCost{Type=types[i],Id=id,Name=types[i]==64?"领地币":table==null?"材料 "+id:(string)B.Invoke("Text.Name",table.NameTextId),Count=counts[i],Owned=types[i]==64?Convert.ToInt64(B.Invoke("Inventory.Currency",B.EnumObject("CurrencyKind","LocalMileage"))):Convert.ToInt64(B.Invoke("Inventory.Count",id))};}).ToArray();items.Add(item);
   }
   w.Catalog=items.ToArray();
   var entries=new List<LayoutEntry>();
   var protectedList=new List<LayoutProtected>();
   foreach(var c in cache)foreach(var o in c.Object)
   {
    var entry=new LayoutEntry{ChunkId=c.ChunkId,ObjectId=o.ObjectId,X=o.X,Y=o.Y,Rotate=o.Rotate};
    entries.Add(entry);
    if(o.InnerObject!=null&&o.InnerObject.Count>0)
    {protectedList.Add(new LayoutProtected{Key=entry.Key,Reason="农田内有生长中作物，不可自动拆除"});continue;}
    if(buildingById.TryGetValue(o.ObjectId,out var b))
    {
     if(b.FunctionType==101||b.FunctionType==102){protectedList.Add(new LayoutProtected{Key=entry.Key,Reason="房屋含工人或居民配置，不可自动拆除"});continue;}
     bool overflow=false;
     for(int i=0;i<b.RequireItemType.Count&&i<b.RequireItemId.Count&&i<b.RequireItemCount.Count;i++)
     {
      if(b.RequireItemType[i]==64)continue;
      var table=(LifeItemTable)B.Invoke("Tables.ItemById",b.RequireItemId[i]);
      if(table!=null&&table.StackCount>0&&Convert.ToInt64(B.Invoke("Inventory.Count",b.RequireItemId[i]))>table.StackCount-b.RequireItemCount[i]){overflow=true;break;}
     }
     if(overflow)protectedList.Add(new LayoutProtected{Key=entry.Key,Reason="拆除返还材料将超过背包堆叠上限"});
    }
   }
   w.Objects=entries.ToArray();
   w.Protected=protectedList.ToArray();
   return w;
  }
  private void WriteLayoutStatus(string state,string message)
  {layoutStatus.State=state;layoutStatus.Message=message;if(layoutJob!=null&&layoutJob.Token==layoutStatus.Token)layoutStatus.Done=layoutJob.Operation=="preview"?layoutProbeDone:layoutIndex;layoutStatus.CapturedUtcTicks=DateTime.UtcNow.Ticks;LocalStorage.WriteJsonAtomically(Path.Combine(LocalStorage.DataRoot,"layout-status.json"),layoutStatus);}
  private bool LayoutBusy()=>layoutOwnPreview||layoutStep==3||layoutProbePending;
  private LayoutStep CurrentLayoutStep()=>layoutQuote!=null&&layoutQuote.Steps!=null&&layoutIndex>=0&&layoutIndex<layoutQuote.Steps.Length?layoutQuote.Steps[layoutIndex]:null;
  private void ClearProbeState()
  {
   if(layoutProbeResult!=null){UnityEngine.Object.Destroy(layoutProbeResult);layoutProbeResult=null;}
   layoutProbeQueue.Clear();layoutProbePending=false;layoutProbeReturned=false;layoutProbeActiveId=0;layoutProbeTotal=0;layoutProbeDone=0;
  }
  private void CancelLayoutPreview(long now)
  {
   if(!layoutOwnPreview)return;
   if(housing==null||!B.Active(housing)){housing=UnityEngine.Object.FindObjectsOfType<AvatarLifeHousingEditUI>().FirstOrDefault(B.Active);editor=housing==null?null:B.Read("Layout.Edit",housing) as AvatarLifeHousingEditUI_EditUI;}
   else if(editor==null)editor=B.Read("Layout.Edit",housing) as AvatarLifeHousingEditUI_EditUI;
   if(housing==null||editor==null){layoutOwnPreview=false;layoutLoaded=false;layoutAsyncPreview=false;return;}
   var lpo=B.Read("Layout.Selected",editor) as LifePlaceableObject;
   if(lpo!=null)
   {
    var step=CurrentLayoutStep();var db=B.Read("Farm.Db",lpo) as LifeWorldObjectDBInfo;
    bool isTemp=(bool)B.Read("Layout.Temporary",lpo);
    if(step!=null&&db!=null&&db.ObjectId==step.ObjectId&&isTemp==(step.Source==null))editor.OnClickCancel(false,true);
    layoutOwnPreview=false;layoutLoaded=false;layoutAsyncPreview=false;
    return;
   }
   if(!layoutAsyncPreview||layoutLoaded||now-layoutPreviewStartedAt>=TimeSpan.FromSeconds(5).Ticks)
   {
    layoutOwnPreview=false;layoutLoaded=false;layoutAsyncPreview=false;
   }
  }
  private LifePlaceableObject FindLiveObject(LayoutEntry source)
  {
   return UnityEngine.Object.FindObjectsOfType<LifePlaceableObject>().FirstOrDefault(v=>
   {
    var db=B.Read("Farm.Db",v) as LifeWorldObjectDBInfo;
    return B.Active(v)&&!(bool)B.Read("Layout.Temporary",v)&&db!=null&&db.ObjectId==source.ObjectId&&db.X==source.X&&db.Y==source.Y&&db.Rotate==source.Rotate&&Convert.ToInt32(B.Read("Farm.Chunk",v))==source.ChunkId;
   });
  }
  private bool LayoutTick(TerritorySnapshot s,TerritoryControl c,long now)
  {
   bool active=c.Valid(DateTime.UtcNow.Ticks,pid)&&!string.IsNullOrEmpty(c.LayoutToken);
   try
   {
    if(s.Ready&&BD2.LocalIpc.Build.Group!="daily"&&!c.SaffronDaily)
    {
     long layoutInterval=TimeSpan.FromSeconds(active?2:3).Ticks;
     bool layoutWanted=active||housing!=null||layoutWorld==null||(DateTime.UtcNow.Ticks-BD2.LocalIpc.RuntimeFiles.LastRemoteAccessTicks<TimeSpan.FromSeconds(6).Ticks);
     if(layoutWanted&&now-lastLayoutWorld>layoutInterval)
     {layoutWorld=CaptureLayoutWorld(now);lastLayoutWorld=now;LocalStorage.WriteJsonAtomically(Path.Combine(LocalStorage.DataRoot,"layout-world.json"),layoutWorld);}
    }
    if(!active)
    {
     if(layoutJob!=null&&layoutStatus.State!="complete"&&layoutStatus.State!="ready"&&layoutStatus.State!="error")
      WriteLayoutStatus("paused",layoutJob.Operation=="craft"?"已暂停；已提交的制作等待确认，请核对最新库存。":"已暂停；已提交的摆放等待确认，重新预检可接续已完成部分。");
     ClearProbeState();
     if(layoutStep!=3){CancelLayoutPreview(now);layoutStep=0;}
     else if(!network.Waiting){layoutStep=0;CancelLayoutPreview(now);}
     return false;
    }
    StopMotion();s.Enabled=true;
    if(!s.Ready||layoutWorld==null){s.Reason="等待进入领地";return true;}
    if(layoutJob==null||layoutJob.Token!=c.LayoutToken)
    {
     if(layoutOwnPreview&&layoutStep!=3){try{CancelLayoutPreview(now);}catch{layoutOwnPreview=false;layoutLoaded=false;layoutAsyncPreview=false;}}
     string waitReason=layoutOwnPreview?"等待清理上次设施预览"
      :layoutProbePending?"等待上次模型读取结束"
      :network.Waiting?"等待上次服务器回执完成"
      :farmStage>0||progress!=null&&progress.PendingToken.Length>0?"等待农田操作结算完成"
      :tool!=null&&((bool)B.Read("Tool.Busy",tool)||ToolLoading())?"等待角色工具动作完成"
      :"";
     if(waitReason.Length>0)
     {
      s.Reason=waitReason;
      if(layoutStatus.Token!=c.LayoutToken||layoutStatus.Message!=waitReason||now-layoutLastWaitStatusAt>=TimeSpan.FromSeconds(1).Ticks)
      {
       layoutLastWaitStatusAt=now;
       layoutStatus=new LayoutStatus{Token=c.LayoutToken,State="running",Done=0,Total=1,Message=waitReason};
       WriteLayoutStatus("running",waitReason);
      }
      return true;
     }
     var job=ReadLayoutFile<LayoutRequest>(Path.Combine(LocalStorage.DataRoot,"layout-request.json"));
     if(job==null||job.Token!=c.LayoutToken){s.Reason="等待布局指令";return true;}
     ClearProbeState();
     layoutJob=job;layoutIndex=0;layoutStep=0;layoutAt=now;layoutCraftQueue=new LayoutCraftItem[0];layoutCraftWasPrepared=false;layoutStatus=new LayoutStatus{Token=job.Token};
     layoutWorld=CaptureLayoutWorld(now);
     var planting=LoadProgress(Path.Combine(LocalStorage.DataRoot,"progress-"+layoutWorld.Account+".json"),layoutWorld.Account,out bool plantingRecovered);
     if(plantingRecovered)network.RecoveryNeeded=true;
     if(!string.IsNullOrEmpty(planting.PendingToken))throw new InvalidOperationException("当前账号仍有播种回执待核对，请先启动种植完成核对后再调整布局。");
     if(job.Account!=layoutWorld.Account)throw new InvalidOperationException("账号发生变化，请重新预检。");
     if(job.Operation!="preview"&&job.Operation!="apply"&&job.Operation!="craft")throw new InvalidOperationException("未知布局操作。");
     layoutJournal=Path.Combine(LocalStorage.DataRoot,"layout-pending-"+layoutWorld.Account+"-"+layoutWorld.WorldId+".json");
     var pending=ReadLayoutFile<LayoutIntent>(layoutJournal);
     if(pending!=null)
     {
      bool ok=pending.Account==layoutWorld.Account&&pending.WorldId==layoutWorld.WorldId&&(
       pending.Kind=="craft"?(pending.ObjectId>0&&pending.Count>0&&layoutWorld.Catalog.Any(v=>v.Id==pending.ObjectId&&v.TotalOwned>=pending.BeforeOwned+pending.Count)):
       pending.Kind=="unplace"?(pending.Source!=null&&!layoutWorld.Objects.Any(v=>v.Key==pending.Source.Key)):
       (pending.Entry!=null&&layoutWorld.Objects.Any(v=>v.Key==pending.Entry.Key)));
      if(!ok)throw new InvalidOperationException(pending.Kind=="craft"
       ?"上次制作结果未知，请重新进入领地让服务器同步后再查看库存；不会重复消耗材料。"
       :"上次摆放结果未知，请重新进入领地让服务器同步后再预检；不会重复付款。");
      File.Delete(layoutJournal);
     }
     LayoutPlanner.Validate(job.Document);
     network.ClearError();
     if(job.Operation=="preview")
     {
      var catalogIds=new HashSet<int>(layoutWorld.Catalog.Select(v=>v.Id));
      var needed=new HashSet<int>();
      foreach(var o in job.Document.Objects)if(catalogIds.Contains(o.ObjectId)&&!footprintCache.ContainsKey(o.ObjectId))needed.Add(o.ObjectId);
      foreach(var o in layoutWorld.Objects)if(catalogIds.Contains(o.ObjectId)&&!footprintCache.ContainsKey(o.ObjectId))needed.Add(o.ObjectId);
      foreach(var id in needed.OrderBy(v=>v))layoutProbeQueue.Enqueue(id);
      layoutProbeTotal=layoutProbeQueue.Count;layoutProbeDone=0;
      layoutStatus.Total=Math.Max(1,layoutProbeTotal);
      WriteLayoutStatus("running",layoutProbeTotal==0?"正在按游戏地形与占地模型校验布局":"正在读取设施占地模型 0 / "+layoutProbeTotal);
      return true;
     }
     if(job.Operation=="craft")
     {
      layoutQuote=LayoutPlanner.Quote(layoutWorld,job.Document,job.ClearMode);
      layoutStatus.Quote=layoutQuote;
      if(string.IsNullOrEmpty(job.QuoteSignature)||job.QuoteSignature!=layoutQuote.Signature)throw new InvalidOperationException("库存或布局已变化，请重新查看费用清单后再制作。");
      layoutCraftQueue=layoutQuote.CraftPlan==null?new LayoutCraftItem[0]:layoutQuote.CraftPlan.Where(v=>v.Craftable>0).ToArray();
      if(layoutCraftQueue.Length==0)throw new InvalidOperationException("当前没有可自动补齐的库存家具，请检查制作原料或背包格位。");
      layoutCraftWasPrepared=!string.IsNullOrEmpty(preparedSignature)&&preparedSignature==layoutQuote.Signature;
      preparedSignature="";
      layoutStatus.Total=layoutCraftQueue.Length;
      WriteLayoutStatus("running","准备补齐 "+layoutCraftQueue.Length+" 种缺口库存家具（共 "+layoutCraftQueue.Sum(v=>v.Craftable)+" 件）");
      return true;
     }
     layoutQuote=LayoutPlanner.Quote(layoutWorld,job.Document,job.ClearMode);layoutStatus.Quote=layoutQuote;layoutStatus.Total=layoutQuote.Steps.Length;
     if(!layoutQuote.FootprintsComplete||layoutQuote.Issues.Length>0)throw new InvalidOperationException("当前布局未通过占地预检，请重新预检。");
     if(string.IsNullOrEmpty(preparedSignature)||preparedSignature!=job.QuoteSignature||preparedSignature!=layoutQuote.Signature)throw new InvalidOperationException("布局或费用已变化，请重新预检。");
     if(layoutQuote.Costs.Any(v=>v.Missing>0))throw new InvalidOperationException("建材或领地币不足，请先补齐。");
     var backup=new LayoutDocument{Name="导入前布局",WorldId=layoutWorld.WorldId,Objects=layoutWorld.Objects.Where(v=>layoutWorld.Catalog.Any(i=>i.Id==v.ObjectId)).ToArray()};
     LocalStorage.WriteJsonAtomically(Path.Combine(LocalStorage.DataRoot,"layout-backup-"+job.Token+".json"),backup);preparedSignature="";
     WriteLayoutStatus("running","准备按无冲突顺序执行导入");
    }
    if(layoutStatus.State=="error"||layoutStatus.State=="ready"||layoutStatus.State=="complete"||layoutStatus.State=="paused"){s.Reason=layoutStatus.Message;return true;}
    var liveUser=(UserDBInfo)B.Read("Account.User",null);var liveLife=(LifeUserDBInfo)B.Read("Inventory.User",null);
    if(liveUser==null||liveUser.OwnerIndex.ToString()!=layoutJob.Account||liveLife?.LifeWorldId!=layoutJob.Document.WorldId)throw new InvalidOperationException("账号或领地已切换，已暂停布局操作。");
     // Fast deduplicated virtual-board preflight (no UI flicker, one prefab probe per distinct ObjectId).
    if(layoutJob.Operation=="preview")
    {
     int budget=8;
     while(budget-->0)
     {
      if(layoutProbePending)
      {
       if(!layoutProbeReturned)
       {
        if(now-layoutAt>TimeSpan.FromSeconds(20).Ticks)throw new InvalidOperationException("读取设施占地模型超时，请重试预检。");
        s.Reason="读取设施模型 "+(layoutProbeDone+1)+" / "+layoutProbeTotal;return true;
       }
       var go=layoutProbeResult;layoutProbeResult=null;layoutProbePending=false;layoutProbeReturned=false;
       try
       {
        var probedLpo=go==null?null:go.GetComponent<LifePlaceableObject>();
        var fp=ExtractFootprint(layoutProbeActiveId,probedLpo);
        if(fp==null||!fp.Valid)throw new InvalidOperationException("设施缺少占地模型数据："+layoutProbeActiveId);
        footprintCache[layoutProbeActiveId]=fp;
       }
       finally{if(go!=null)UnityEngine.Object.Destroy(go);}
       layoutProbeDone++;layoutAt=now;
       if(layoutProbeDone%6==0||layoutProbeQueue.Count==0)WriteLayoutStatus("running","正在读取设施占地模型 "+layoutProbeDone+" / "+layoutProbeTotal);
      }
      if(layoutProbeQueue.Count==0)break;
      var ctrl=LayoutController();if(ctrl==null)throw new InvalidOperationException("领地场景控制器尚未就绪。");
      layoutProbeActiveId=layoutProbeQueue.Dequeue();
      string prefabPath=ResolvePrefabPath(layoutProbeActiveId);
      if(string.IsNullOrEmpty(prefabPath))throw new InvalidOperationException("未找到设施模型路径："+layoutProbeActiveId);
      layoutProbePending=true;layoutProbeReturned=false;layoutProbeResult=null;layoutAt=now;
      s.Reason="读取设施模型 "+(layoutProbeDone+1)+" / "+layoutProbeTotal;
      var _=ctrl.GetBuildObjectPrefab(prefabPath,delegate(GameObject loaded){layoutProbeResult=loaded;layoutProbeReturned=true;});
      if(!layoutProbeReturned)return true;
     }
     if(layoutProbePending||layoutProbeQueue.Count>0)return true;
     // All distinct footprints are cached; simulate entire layout against real terrain & occupancy.
     layoutWorld=CaptureLayoutWorld(now);lastLayoutWorld=now;
     LocalStorage.WriteJsonAtomically(Path.Combine(LocalStorage.DataRoot,"layout-world.json"),layoutWorld);
     layoutQuote=LayoutPlanner.Quote(layoutWorld,layoutJob.Document,layoutJob.ClearMode);
     layoutStatus.Quote=layoutQuote;
     layoutStatus.Footprints=footprintCache.Values.OrderBy(v=>v.ObjectId).ToArray();
     layoutProbeTotal=Math.Max(1,layoutProbeTotal);layoutProbeDone=layoutProbeTotal;layoutStatus.Total=layoutProbeTotal;
     if(layoutQuote.Issues.Length>0)
     {
      preparedSignature="";
      string summary=layoutQuote.BlockedByExisting>0&&layoutJob.ClearMode==LayoutClearMode.KeepOthers
       ?"预检发现 "+layoutQuote.Issues.Length+" 处冲突（其中 "+layoutQuote.BlockedByExisting+" 处被现有设施占用，可切换多余设施处理方式或手动挪开）。"
       :"预检发现 "+layoutQuote.Issues.Length+" 处摆放冲突，请在预览图或问题列表中查看具体位置。";
      WriteLayoutStatus("error",summary);s.Reason=layoutStatus.Message;return true;
     }
     preparedSignature=layoutQuote.Signature;
     string readyMsg=layoutQuote.Costs.Any(v=>v.Missing>0)
      ?(layoutQuote.CraftableTotal>0?"占地预检通过；可先点击「一键补齐库存家具」，再购买并导入。":"占地预检通过；请先补齐费用清单中的缺口。")
      :layoutQuote.Steps.Length==0?"当前领地已符合目标布局，无需任何调整。"
      :layoutQuote.TemporaryMoves>0?"预检通过（含 "+layoutQuote.TemporaryMoves+" 次自动临时腾挪），可按清单执行导入。"
      :"预检通过，可按清单购买并导入。";
     WriteLayoutStatus("ready",readyMsg);s.Reason=layoutStatus.Message;return true;
    }
    // One-click replenish missing inventory furniture (Operation == "craft").
    if(layoutJob.Operation=="craft")
    {
     var activeCraft=layoutIndex>=0&&layoutIndex<layoutCraftQueue.Length?layoutCraftQueue[layoutIndex]:null;
     if(network.Error.Length>0)
     {
      string expectedKey=activeCraft==null?"":"craft:"+activeCraft.ObjectId;
      if(layoutStep==3&&network.LayoutRejectedKey==expectedKey&&File.Exists(layoutJournal))File.Delete(layoutJournal);
      throw new InvalidOperationException(network.Error+"；如制作被拒绝，请重新进入领地同步后再试。");
     }
     if(activeCraft==null)
     {
      layoutStep=0;
      var liveHousing=UnityEngine.Object.FindObjectsOfType<AvatarLifeHousingEditUI>().FirstOrDefault(B.Active);
      if(liveHousing!=null)liveHousing.RefreshBuildList();
      layoutWorld=CaptureLayoutWorld(now);lastLayoutWorld=now;
      LocalStorage.WriteJsonAtomically(Path.Combine(LocalStorage.DataRoot,"layout-world.json"),layoutWorld);
      var freshQuote=LayoutPlanner.Quote(layoutWorld,layoutJob.Document,layoutJob.ClearMode);
      layoutQuote=freshQuote;layoutStatus.Quote=freshQuote;
      layoutStatus.Footprints=footprintCache.Values.OrderBy(v=>v.ObjectId).ToArray();
      bool keepReady=layoutCraftWasPrepared&&freshQuote.FootprintsComplete&&freshQuote.Issues.Length==0;
      if(keepReady)preparedSignature=freshQuote.Signature;
      string doneMsg=keepReady
       ?(!freshQuote.Costs.Any(v=>v.Missing>0)?"缺口库存家具已补齐，预检仍然有效，可直接购买并导入。":"已制作可补齐的库存家具；费用清单仍有其他缺口。")
       :(freshQuote.CraftMissingTotal==0?"缺口库存家具已补齐，已更新最新库存与费用；请点击预检后再导入。":"已制作可补齐的库存家具；仍有剩余缺口，请查看费用清单。");
      WriteLayoutStatus(keepReady?"ready":"complete",doneMsg);
      s.Reason=layoutStatus.Message;return true;
     }
     s.Target="制作 "+activeCraft.Name+" × "+activeCraft.Craftable;
     s.Reason="制作家具 "+(layoutIndex+1)+" / "+layoutCraftQueue.Length;
     if(layoutStep==3)
     {
      if(network.Waiting){if(now-layoutAt>TimeSpan.FromSeconds(30).Ticks)throw new InvalidOperationException("制作回执超时；已保留记录，不能重复提交。");return true;}
      var liveMaterials=B.Read("Inventory.Materials",null) as IEnumerable<ItemDBInfo>;
      if(CraftingTotalOwned(liveMaterials,activeCraft.ObjectId)<layoutBeforeOwned+activeCraft.Craftable)
      {
       if(now-layoutAt>TimeSpan.FromSeconds(30).Ticks)throw new InvalidOperationException("未回读到制作后的家具库存；请重新进入领地同步后再试。");
       return true;
      }
      if(File.Exists(layoutJournal))File.Delete(layoutJournal);
      layoutIndex++;layoutStep=0;layoutAt=now;
      layoutWorld=CaptureLayoutWorld(now);lastLayoutWorld=now;
      LocalStorage.WriteJsonAtomically(Path.Combine(LocalStorage.DataRoot,"layout-world.json"),layoutWorld);
      layoutStatus.Quote=LayoutPlanner.Quote(layoutWorld,layoutJob.Document,layoutJob.ClearMode);
      WriteLayoutStatus("running","已制作 "+layoutIndex+" / "+layoutCraftQueue.Length+" · "+activeCraft.Name+" × "+activeCraft.Craftable);
      return true;
     }
     var craftUpgrade=surfaces.FirstOrDefault(v=>B.Active(v)&&(v is AvatarLifeLevelUpPopupUI||v is AvatarLifeNewItemPopupUI));
     if(craftUpgrade!=null){ConfirmTerritoryPopup(craftUpgrade,s,now);return true;}
     if(popupProgress.WaitForSettle(now)){s.Reason="等待建造升级／解锁提示完成";return true;}
     if(network.NativeBusy||network.Waiting){s.Reason="等待上个动作和服务器回执完成";return true;}
     if(now-layoutAt<TimeSpan.FromMilliseconds(Math.Max(300,c.IntervalMs)).Ticks)return true;
     var craftGroup=(LifeObjectGroupTable)B.Invoke("Tables.Object",activeCraft.ObjectId);
     var craftTable=(LifeCraftingObjectTable)B.Invoke("Tables.Crafting",activeCraft.ObjectId);
     if(craftGroup==null||craftGroup.ObjectType!=1||craftTable==null)throw new InvalidOperationException("未找到家具制作配方："+activeCraft.Name);
     if(!(bool)B.Invoke("Layout.Unlocked",craftGroup.UnlockContentType,ObjectGroupUnlockValue(craftGroup)))throw new InvalidOperationException(activeCraft.Name+" 尚未解锁。");
     var curMaterials=B.Read("Inventory.Materials",null) as IEnumerable<ItemDBInfo>;
     var curList=curMaterials==null?new List<ItemDBInfo>():curMaterials.ToList();
     long currentOwned=CraftingTotalOwned(curList,activeCraft.ObjectId);
     var defaults=(LifeDefaultTable)B.Read("Tables.Default",null);
     int slotLimit=defaults==null||defaults.DefaultCraftingInvenSlotCount<=0?100:defaults.DefaultCraftingInvenSlotCount;
     if(currentOwned==0&&curList.Count>=slotLimit)throw new InvalidOperationException("制作背包格位已满，已停止自动制作。");
     if(craftGroup.MaxCount>0&&currentOwned+activeCraft.Craftable>craftGroup.MaxCount)throw new InvalidOperationException(activeCraft.Name+" 将超过游戏持有上限，已停止自动制作。");
     var useItems=CraftIngredients(craftTable,activeCraft.Craftable);
     layoutBeforeOwned=currentOwned;
     LocalStorage.WriteJsonAtomically(layoutJournal,new LayoutIntent{Account=layoutJob.Account,WorldId=layoutJob.Document.WorldId,Kind="craft",ObjectId=activeCraft.ObjectId,Count=activeCraft.Craftable,BeforeOwned=currentOwned,Token=layoutJob.Token});
     layoutStep=3;layoutAt=now;
     B.Invoke("Layout.Craft",activeCraft.ObjectId,activeCraft.Craftable,useItems,(Action)(()=>{}));
     LocalStorage.Log("布局制作 "+layoutJob.Token+" id="+activeCraft.ObjectId+" count="+activeCraft.Craftable);
     WriteLayoutStatus("running","正在制作 "+activeCraft.Name+" × "+activeCraft.Craftable+" · "+(layoutIndex+1)+" / "+layoutCraftQueue.Length);
     return true;
    }
    // Execution phase (Operation == "apply").
    var currentStep=CurrentLayoutStep();
    if(network.Error.Length>0)
    {
     string expectedKey=currentStep==null?"":currentStep.Kind=="unplace"?(currentStep.Source==null?"":currentStep.Source.Key):(currentStep.Target==null?"":currentStep.Target.Key);
     if(layoutStep==3&&network.LayoutRejectedKey==expectedKey&&File.Exists(layoutJournal))File.Delete(layoutJournal);
     throw new InvalidOperationException(network.Error+"；如操作被拒绝，请重新进入领地同步后再预检。");
    }
    if(layoutIndex>=layoutQuote.Steps.Length)
    {
     CancelLayoutPreview(now);layoutStep=0;
     WriteLayoutStatus("complete","布局导入完成，全部操作已在服务器缓存中回读确认。");
     s.Reason=layoutStatus.Message;return true;
    }
    var item=layoutWorld.Catalog.Single(v=>v.Id==currentStep.ObjectId);
    var focusEntry=currentStep.Target??currentStep.Source;
    string verb=currentStep.Kind=="unplace"?"收纳":currentStep.Kind=="park"?"临时腾挪":currentStep.Kind=="move"?"移动":"新建";
    s.Target=verb+" "+item.Name+" · 区域 "+focusEntry.ChunkId+"（"+focusEntry.X+","+focusEntry.Y+"）";
    s.Reason="布局 "+(layoutIndex+1)+" / "+layoutQuote.Steps.Length;
    housing=UnityEngine.Object.FindObjectsOfType<AvatarLifeHousingEditUI>().FirstOrDefault(B.Active);
    if(layoutStep==3)
    {
     if(network.Waiting){if(now-layoutAt>TimeSpan.FromSeconds(30).Ticks)throw new InvalidOperationException("操作回执超时；已保留记录，不能重复提交。");return true;}
     var world=CaptureLayoutWorld(now);
     bool confirmed=currentStep.Kind=="unplace"
      ?world.Objects.Count(v=>v.Key==currentStep.Source.Key)<layoutBeforeCount
      :world.Objects.Any(v=>v.Key==currentStep.Target.Key);
     if(!confirmed){if(now-layoutAt>TimeSpan.FromSeconds(30).Ticks)throw new InvalidOperationException("未回读到目标结果；请重新进入领地同步后再预检。");return true;}
     if(File.Exists(layoutJournal))File.Delete(layoutJournal);
     layoutIndex++;layoutStep=0;layoutAt=now;
     WriteLayoutStatus("running","已完成 "+layoutIndex+" / "+layoutQuote.Steps.Length+" 步");return true;
    }
    var upgrade=surfaces.FirstOrDefault(v=>B.Active(v)&&(v is AvatarLifeLevelUpPopupUI||v is AvatarLifeNewItemPopupUI));
    if(upgrade!=null){ConfirmTerritoryPopup(upgrade,s,now);return true;}
    if(popupProgress.WaitForSettle(now)){s.Reason="等待建造升级／解锁提示完成";return true;}
    if(surfaces.Any(v=>B.Active(v)&&(bool)B.Read("Ui.Visible",v)&&!(bool)B.Invoke("Ui.IsHud",v)&&!(v is AvatarLifeHousingEditUI))){s.Reason="布局暂停，等待关闭其他游戏弹窗";return true;}
    if(housing==null)
    {
     if(now-layoutAt>TimeSpan.FromSeconds(20).Ticks)throw new InvalidOperationException("建造界面未打开，请关闭弹窗后重新预检。");
     if(layoutStep==-1)return true;
     var hud=surfaces.OfType<AvatarLifeGameFieldDefaultUI>().FirstOrDefault(B.Active);if(hud==null)return true;
     var button=(AvatarLifeGameFieldDefaultUI.DefaultButton)B.Read("Layout.HousingButton",hud);
     if(button.button==null||!B.Active(button.button)||!button.button.interactable)throw new InvalidOperationException("当前不可打开领地建造。");
     hud.OnClickUI(button.button.gameObject);layoutStep=-1;return true;
    }
    editor=B.Read("Layout.Edit",housing) as AvatarLifeHousingEditUI_EditUI;if(editor==null)throw new InvalidOperationException("领地建造编辑器尚未就绪。");
    var gm=LayoutGround();if(gm==null)throw new InvalidOperationException("领地区域尚未载入。");
    var controller=B.Read("Layout.Controller",editor) as LifeChunkController;if(controller==null)throw new InvalidOperationException("领地建造控制器缺失。");
    if(currentStep.Kind=="unplace")
    {
     if(now-layoutAt<TimeSpan.FromMilliseconds(Math.Max(350,c.IntervalMs)).Ticks)return true;
     if(B.Read("Layout.Selected",editor) is LifePlaceableObject)throw new InvalidOperationException("请先取消游戏中手动选中的设施，再重新预检。");
     var liveWorld=CaptureLayoutWorld(now);
     if(liveWorld.Protected!=null&&liveWorld.Protected.Any(p=>p.Key==currentStep.Source.Key))throw new InvalidOperationException(item.Name+" 处于受保护状态，已停止自动收纳。");
     if(item.MinCount>0&&liveWorld.Objects.Count(v=>v.ObjectId==item.Id)<=item.MinCount)throw new InvalidOperationException(item.Name+" 已达游戏最低数量下限，已停止自动收纳。");
     var targetLpo=FindLiveObject(currentStep.Source);
     if(targetLpo==null)throw new InvalidOperationException("未找到需要收纳的现有设施，请重新预检。");
     layoutBeforeCount=liveWorld.Objects.Count(v=>v.Key==currentStep.Source.Key);
     LocalStorage.WriteJsonAtomically(layoutJournal,new LayoutIntent{Account=layoutJob.Account,WorldId=layoutJob.Document.WorldId,Kind="unplace",Source=currentStep.Source,Token=layoutJob.Token});
     layoutStep=3;layoutAt=now;
     B.InvokeOn("Layout.Unplace",controller,targetLpo,new Action(()=>{if(housing!=null)housing.RefreshBuildList();}));
     LocalStorage.Log("布局收纳 "+layoutJob.Token+" "+currentStep.Source.Key);
     WriteLayoutStatus("running","已提交收纳，等待服务器回执");return true;
    }
    var target=currentStep.Target;var source=currentStep.Source;
    if(layoutStep<=0)
    {
     if(B.Read("Layout.Selected",editor) is LifePlaceableObject)throw new InvalidOperationException("请先取消游戏中手动选中的设施，再重新预检。");
     if(source==null)
     {
      housing.PlaceItemNearPosition(target.ObjectId,gm.GetCellWorldPosition(target.ChunkId,target.X,target.Y),0);
      layoutOwnPreview=true;layoutLoaded=false;layoutAsyncPreview=true;layoutPreviewStartedAt=now;layoutAt=now;layoutStep=1;
     }
     else
     {
      var existing=FindLiveObject(source);
      if(existing==null)throw new InvalidOperationException("未找到需要移动的已有设施，请重新进入领地后预检。");
      B.InvokeOn("Layout.Select",housing,existing);
      var selected=B.Read("Layout.Selected",editor) as LifePlaceableObject;
      if(selected!=existing)throw new InvalidOperationException("未能选中需要移动的已有设施，请取消游戏中当前编辑状态后重试。");
      layoutOwnPreview=true;layoutLoaded=true;layoutAsyncPreview=false;layoutPreviewStartedAt=now;layoutAt=now;layoutStep=1;
     }
     return true;
    }
    var lpo=B.Read("Layout.Selected",editor) as LifePlaceableObject;
    if(lpo==null){if(now-layoutAt>TimeSpan.FromSeconds(20).Ticks)throw new InvalidOperationException("设施预览载入超时，已停止。");return true;}
    var lpoDb=B.Read("Farm.Db",lpo) as LifeWorldObjectDBInfo;
    bool lpoTemp=(bool)B.Read("Layout.Temporary",lpo);
    if(lpoTemp!=(source==null)||lpoDb==null||lpoDb.ObjectId!=target.ObjectId||(source!=null&&(lpoDb.X!=source.X||lpoDb.Y!=source.Y||lpoDb.Rotate!=source.Rotate||Convert.ToInt32(B.Read("Farm.Chunk",lpo))!=source.ChunkId)))
     throw new InvalidOperationException("设施预览与任务不一致，请取消手动编辑后重试。");
    layoutLoaded=true;int rotation=lpo.RotationIndexToRotation(target.Rotate);
    if(target.Rotate<1||target.Rotate>4||!lpo.IsRotationAllowed(rotation)||lpo.RotationToRotationIndex(rotation)!=target.Rotate)throw new InvalidOperationException("设施不支持布局中的朝向："+target.Rotate);
    if(!gm.CanPlaceObject(target.ChunkId,target.X,target.Y,lpo,rotation))throw new InvalidOperationException(s.Target+" 无法摆放：请检查占地、水面、边界和已解锁区域。");
    var cell=new CellInfo(target.ChunkId,target.X,target.Y);lpo.transform.position=gm.GetCellWorldPosition(target.ChunkId,target.X,target.Y,lpo,rotation);lpo.ApplyVisualRotation(rotation);lpo.UpdatePlacementPreview(gm,cell,rotation);
    if(now-layoutAt<TimeSpan.FromMilliseconds(Math.Max(350,c.IntervalMs)).Ticks)return true;
    var group=(LifeObjectGroupTable)B.Invoke("Tables.Object",target.ObjectId);
    if(source==null&&(!(bool)B.Invoke("Layout.Unlocked",group.UnlockContentType,ObjectGroupUnlockValue(group))||!(bool)B.Invoke("Layout.CanBuild",group)))throw new InvalidOperationException("游戏当前不允许建造 "+item.Name+"；请检查库存、等级和容量。");
    var old=lpo.GetPlacementData();
    LocalStorage.WriteJsonAtomically(layoutJournal,new LayoutIntent{Account=layoutJob.Account,WorldId=layoutJob.Document.WorldId,Kind=currentStep.Kind,Source=source,Entry=target,Token=layoutJob.Token});
    layoutStep=3;layoutAt=now;layoutOwnPreview=false;layoutLoaded=false;layoutAsyncPreview=false;lpo.HidePlacementPreview();gm.HideWaterCellOverlay();controller.DetachGridGuide();editor.SetActive(false);
    // Same native confirmation as the check button, without its automatic 'place another' callback.
    B.InvokeOn("Layout.Confirm",controller,lpo,old,cell,rotation,new Action(()=>{if(housing!=null)housing.RefreshBuildList();}),false);
    LocalStorage.Log("布局提交 "+layoutJob.Token+" "+currentStep.Kind+" "+target.Key);
    WriteLayoutStatus("running",currentStep.Kind=="park"?"已提交临时腾挪，等待服务器回执":"已提交，等待服务器摆放回执");return true;
   }
   catch(Exception ex)
   {
    if(!active){LocalStorage.Log("layout read "+ex.GetBaseException().Message);return false;}
    ClearProbeState();
    if(layoutStep!=3)
    {
     try{CancelLayoutPreview(now);}catch{layoutOwnPreview=false;layoutLoaded=false;layoutAsyncPreview=false;}
     layoutStep=0;
    }
    WriteLayoutStatus("error",ex.GetBaseException().Message);s.Reason=layoutStatus.Message;return true;
   }
  }
 }
}
