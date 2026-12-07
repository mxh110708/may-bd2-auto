#nullable disable
using System;
using System.Collections.Generic;
using System.Linq;
namespace BD2Territory
{
 public static class LayoutSimulator
 {
  public sealed class WorldCell
  {
   public int WorldX;public int WorldY;public bool Water;
  }
  private sealed class Piece
  {
   public int Id;public int ObjectId;public LayoutItem Item;public LayoutEntry Entry;public bool IsTarget;public bool Protected;public string ProtectedReason="";
   public List<WorldCell> Cells=new List<WorldCell>();
  }
  private sealed class MoveOrder
  {
   public Piece Piece;public LayoutEntry Current;public LayoutEntry Target;public List<WorldCell> TargetCells;public bool Done;
  }
  public static bool IsRotationAllowed(int rotationKind,int rotate)
  {
   if(rotate<1||rotate>4)return false;
   if(rotationKind==LayoutRotationKind.NoRotation)return rotate==1;
   if(rotationKind==LayoutRotationKind.Flip)return rotate==1||rotate==2;
   if(rotationKind==LayoutRotationKind.FourWay||rotationKind==LayoutRotationKind.FourWayEach)return rotate>=1&&rotate<=4;
   return rotate>=1&&rotate<=4;
  }
  public static int RotationIndexToDegrees(int rotationKind,int rotate)
  {
   if(rotationKind==LayoutRotationKind.NoRotation)return 0;
   if(rotationKind==LayoutRotationKind.Flip)return rotate==2?90:0;
   return (rotate-1)*90;
  }
  public static LayoutCellOffset[] TransformCells(LayoutItem item,int rotate)
  {
   if(item==null||!item.HasFootprint)return new[]{new LayoutCellOffset{X=0,Y=0,Water=false}};
   var result=new LayoutCellOffset[item.Cells.Length];
   bool flip=item.RotationKind==LayoutRotationKind.Flip&&rotate==2;
   int deg=RotationIndexToDegrees(item.RotationKind,rotate);
   for(int i=0;i<item.Cells.Length;i++)
   {
    int dx=item.Cells[i].X,dy=item.Cells[i].Y;
    int rx,ry;
    if(flip){rx=-dy;ry=-dx;}
    else if(deg==90){rx=dy;ry=-dx;}
    else if(deg==180){rx=-dx;ry=-dy;}
    else if(deg==270){rx=-dy;ry=dx;}
    else {rx=dx;ry=dy;}
    result[i]=new LayoutCellOffset{X=rx,Y=ry,Water=item.Cells[i].Water};
   }
   return result;
  }
  public static int FloorDiv(int a,int b)
  {
   int q=a/b;int r=a%b;if(r!=0&&(r<0)!=(b<0))q--;return q;
  }
  public static char TerrainAt(LayoutChunk chunk,int localX,int localY)
  {
   if(chunk==null||localX<0||localX>=10||localY<0||localY>=10)return 'N';
   if(string.IsNullOrEmpty(chunk.Terrain)||chunk.Terrain.Length<100)return 'G';
   return chunk.Terrain[localY*10+localX];
  }
  public static bool LayersConflict(LayoutItem a,LayoutItem b)
  {
   if(a==null||b==null)return true;
   if(a.Layer==b.Layer)return true;
   if(a.OverlapLayers!=null&&a.OverlapLayers.Contains(b.Layer))return true;
   if(b.OverlapLayers!=null&&b.OverlapLayers.Contains(a.Layer))return true;
   return false;
  }
  private static string CellKey(int wx,int wy)=>wx+":"+wy;
  private static int Distance(Dictionary<int,LayoutChunk> chunks,LayoutEntry a,LayoutEntry b)
  {
   int ax=a.X,ay=a.Y,bx=b.X,by=b.Y;
   if(chunks.TryGetValue(a.ChunkId,out var ca)){ax+=ca.X*10;ay+=ca.Y*10;}
   if(chunks.TryGetValue(b.ChunkId,out var cb)){bx+=cb.X*10;by+=cb.Y*10;}
   return Math.Abs(ax-bx)+Math.Abs(ay-by);
  }
  private static string GridKey(int gx,int gy)=>gx+":"+gy;
  private static bool ResolvePlacementCells(
   Dictionary<int,LayoutChunk> chunkById,
   Dictionary<string,LayoutChunk> chunkByGrid,
   LayoutItem item,
   LayoutEntry entry,
   out List<WorldCell> cells,
   out string failCode,
   out int failChunkId,
   out int failX,
   out int failY)
  {
   cells=new List<WorldCell>();
   failCode="";failChunkId=entry.ChunkId;failX=entry.X;failY=entry.Y;
   bool hasFootprint=item!=null&&item.HasFootprint;
   if(hasFootprint&&!IsRotationAllowed(item.RotationKind,entry.Rotate))
   {failCode="rotation";return false;}
   if(!chunkById.TryGetValue(entry.ChunkId,out var anchorChunk))
   {failCode="bounds";return false;}
   if(!anchorChunk.Unlocked)
   {failCode="chunk_locked";return false;}
   int baseX=anchorChunk.X*10+entry.X,baseY=anchorChunk.Y*10+entry.Y;
   var offsets=TransformCells(item,entry.Rotate);
   for(int i=0;i<offsets.Length;i++)
   {
    int wx=baseX+offsets[i].X,wy=baseY+offsets[i].Y;
    int cgx=FloorDiv(wx,10),cgy=FloorDiv(wy,10);
    int lx=wx-cgx*10,ly=wy-cgy*10;
    if(!chunkByGrid.TryGetValue(GridKey(cgx,cgy),out var targetChunk))
    {failCode="bounds";failChunkId=entry.ChunkId;failX=entry.X;failY=entry.Y;return false;}
    if(!targetChunk.Unlocked)
    {failCode="chunk_locked";failChunkId=targetChunk.Id;failX=lx;failY=ly;return false;}
    if(hasFootprint)
    {
     char t=TerrainAt(targetChunk,lx,ly);
     char need=offsets[i].Water?'W':'G';
     if(t!=need)
     {failCode="terrain";failChunkId=targetChunk.Id;failX=lx;failY=ly;return false;}
    }
    cells.Add(new WorldCell{WorldX=wx,WorldY=wy,Water=offsets[i].Water});
   }
   return true;
  }
  private static void AddToBoard(Dictionary<string,List<Piece>> board,Piece piece)
  {
   for(int i=0;i<piece.Cells.Count;i++)
   {
    string key=CellKey(piece.Cells[i].WorldX,piece.Cells[i].WorldY);
    if(!board.TryGetValue(key,out var list))board[key]=list=new List<Piece>();
    list.Add(piece);
   }
  }
  private static void RemoveFromBoard(Dictionary<string,List<Piece>> board,Piece piece)
  {
   for(int i=0;i<piece.Cells.Count;i++)
   {
    string key=CellKey(piece.Cells[i].WorldX,piece.Cells[i].WorldY);
    if(board.TryGetValue(key,out var list)){list.Remove(piece);if(list.Count==0)board.Remove(key);}
   }
  }
  private static Piece FindConflict(Dictionary<string,List<Piece>> board,LayoutItem item,List<WorldCell> cells,int ignorePieceId,out int conflictWx,out int conflictWy)
  {
   conflictWx=0;conflictWy=0;
   for(int i=0;i<cells.Count;i++)
   {
    string key=CellKey(cells[i].WorldX,cells[i].WorldY);
    if(!board.TryGetValue(key,out var list))continue;
    for(int j=0;j<list.Count;j++)
    {
     var other=list[j];
     if(other.Id==ignorePieceId)continue;
     if(LayersConflict(item,other.Item)){conflictWx=cells[i].WorldX;conflictWy=cells[i].WorldY;return other;}
    }
   }
   return null;
  }
  private static bool CanPlaceOnBoard(Dictionary<string,List<Piece>> board,LayoutItem item,List<WorldCell> cells,int ignorePieceId)
  {
   int wx,wy;return FindConflict(board,item,cells,ignorePieceId,out wx,out wy)==null;
  }
  private static void WorldToChunkCell(Dictionary<string,LayoutChunk> chunkByGrid,int wx,int wy,LayoutEntry fallback,out int chunkId,out int lx,out int ly)
  {
   int cgx=FloorDiv(wx,10),cgy=FloorDiv(wy,10);
   lx=wx-cgx*10;ly=wy-cgy*10;
   if(chunkByGrid.TryGetValue(GridKey(cgx,cgy),out var c)){chunkId=c.Id;return;}
   chunkId=fallback.ChunkId;lx=fallback.X;ly=fallback.Y;
  }
  private static LayoutEntry FindTemporarySpot(
   LayoutChunk[] unlockedChunks,
   Dictionary<int,LayoutChunk> chunkById,
   Dictionary<string,LayoutChunk> chunkByGrid,
   Dictionary<string,List<Piece>> board,
   HashSet<string> reservedTargetCells,
   Piece moving,
   out List<WorldCell> chosenCells)
  {
   chosenCells=null;
   int[] rotations=moving.Item.RotationKind==LayoutRotationKind.NoRotation?new[]{1}:moving.Item.RotationKind==LayoutRotationKind.Flip?new[]{1,2}:new[]{1,2,3,4};
   LayoutEntry fallbackCandidate=null;List<WorldCell> fallbackCells=null;
   for(int c=0;c<unlockedChunks.Length;c++)
   {
    var chunk=unlockedChunks[c];
    for(int y=0;y<10;y++)for(int x=0;x<10;x++)
    {
     for(int r=0;r<rotations.Length;r++)
     {
      int rot=rotations[r];
      if(chunk.Id==moving.Entry.ChunkId&&x==moving.Entry.X&&y==moving.Entry.Y&&rot==moving.Entry.Rotate)continue;
      var probe=new LayoutEntry{ObjectId=moving.ObjectId,ChunkId=chunk.Id,X=x,Y=y,Rotate=rot};
      List<WorldCell> cells;string code;int fc,fx,fy;
      if(!ResolvePlacementCells(chunkById,chunkByGrid,moving.Item,probe,out cells,out code,out fc,out fx,out fy))continue;
      if(!CanPlaceOnBoard(board,moving.Item,cells,moving.Id))continue;
      bool touchesReserved=false;
      for(int i=0;i<cells.Count;i++)if(reservedTargetCells.Contains(CellKey(cells[i].WorldX,cells[i].WorldY))){touchesReserved=true;break;}
      if(!touchesReserved){chosenCells=cells;return probe;}
      if(fallbackCandidate==null){fallbackCandidate=probe;fallbackCells=cells;}
     }
    }
   }
   chosenCells=fallbackCells;
   return fallbackCandidate;
  }
  public static LayoutQuote Plan(LayoutWorld w,LayoutDocument d,int clearMode)
  {
   var catalog=w.Catalog.ToDictionary(v=>v.Id);
   var chunkById=w.Chunks.ToDictionary(v=>v.Id);
   var chunkByGrid=new Dictionary<string,LayoutChunk>();
   foreach(var c in w.Chunks)chunkByGrid[GridKey(c.X,c.Y)]=c;
   var protectedMap=new Dictionary<string,string>(StringComparer.Ordinal);
   if(w.Protected!=null)foreach(var p in w.Protected)if(p!=null&&!string.IsNullOrEmpty(p.Key))protectedMap[p.Key]=string.IsNullOrEmpty(p.Reason)?"受保护设施":p.Reason;
   // 1. Match existing objects -> exact retained, then smart move reuse (prefer protected, same-cell rotate, closest).
   var existingPool=w.Objects.Select((o,idx)=>new{Entry=o,Index=idx,Protected=protectedMap.ContainsKey(o.Key)}).ToList();
   var usedExisting=new bool[existingPool.Count];
   var exactMatchedTarget=new bool[d.Objects.Length];
   var existingByKey=new Dictionary<string,Queue<int>>(StringComparer.Ordinal);
   for(int i=0;i<existingPool.Count;i++)
   {
    var k=existingPool[i].Entry.Key;
    if(!existingByKey.TryGetValue(k,out var q))existingByKey[k]=q=new Queue<int>();
    q.Enqueue(i);
   }
   var retainedEntries=new List<LayoutEntry>();
   var retainedExistingIndices=new List<int>();
   for(int i=0;i<d.Objects.Length;i++)
   {
    if(existingByKey.TryGetValue(d.Objects[i].Key,out var q)&&q.Count>0)
    {
     int idx=q.Dequeue();usedExisting[idx]=true;exactMatchedTarget[i]=true;
     retainedEntries.Add(d.Objects[i]);retainedExistingIndices.Add(idx);
    }
   }
   var missingList=new List<LayoutEntry>();
   for(int i=0;i<d.Objects.Length;i++)if(!exactMatchedTarget[i])missingList.Add(d.Objects[i]);
   var availableByObject=new Dictionary<int,List<int>>();
   for(int i=0;i<existingPool.Count;i++)
   {
    if(usedExisting[i])continue;
    int oid=existingPool[i].Entry.ObjectId;
    if(!availableByObject.TryGetValue(oid,out var list))availableByObject[oid]=list=new List<int>();
    list.Add(i);
   }
   var missing=missingList.ToArray();
   var sources=new LayoutEntry[missing.Length];
   var sourceExistingIndex=new int[missing.Length];
   for(int i=0;i<sourceExistingIndex.Length;i++)sourceExistingIndex[i]=-1;
   for(int i=0;i<missing.Length;i++)
   {
    var target=missing[i];
    if(!availableByObject.TryGetValue(target.ObjectId,out var candidates)||candidates.Count==0)continue;
    int bestPos=-1,bestScore=int.MaxValue;
    for(int c=0;c<candidates.Count;c++)
    {
     int idx=candidates[c];var cand=existingPool[idx];
     int dist=Distance(chunkById,cand.Entry,target);
     int score=(cand.Protected?0:1000000)+(cand.Entry.PositionKey==target.PositionKey?0:100000)+dist*100;
     if(score<bestScore){bestScore=score;bestPos=c;}
    }
    if(bestPos>=0)
    {
     int chosenIdx=candidates[bestPos];
     candidates.RemoveAt(bestPos);
     usedExisting[chosenIdx]=true;
     sources[i]=existingPool[chosenIdx].Entry;
     sourceExistingIndex[i]=chosenIdx;
    }
   }
   // Extra objects are existing world objects neither retained nor reused for move.
   var extraIndices=new List<int>();
   for(int i=0;i<existingPool.Count;i++)if(!usedExisting[i])extraIndices.Add(i);
   // Check footprint completeness across all objects involved in target + existing world objects.
   bool footprintsComplete=true;
   foreach(var e in d.Objects)if(!catalog[e.ObjectId].HasFootprint){footprintsComplete=false;break;}
   if(footprintsComplete)foreach(var idx in extraIndices)
   {
    int oid=existingPool[idx].Entry.ObjectId;
    if(catalog.TryGetValue(oid,out var it)&&!it.HasFootprint){footprintsComplete=false;break;}
   }
   int nextPieceId=1;
   var issues=new List<LayoutIssue>();
   var removalSet=new HashSet<int>();
   var placedCountsByObject=new Dictionary<int,int>();
   foreach(var o in w.Objects)
   {
    int c;placedCountsByObject.TryGetValue(o.ObjectId,out c);placedCountsByObject[o.ObjectId]=c+1;
   }
   bool CanSafelyUnplace(int poolIdx,out string blockReason)
   {
    blockReason="";
    var entry=existingPool[poolIdx].Entry;
    if(!catalog.TryGetValue(entry.ObjectId,out var item)){blockReason="系统固定设施，无法自动收纳";return false;}
    if(protectedMap.TryGetValue(entry.Key,out var pReason)){blockReason=pReason;return false;}
    if(item.Function==101||item.Function==102){blockReason="含工人或居民配置，禁止自动拆除";return false;}
    if(item.MinCount>0)
    {
     int remain;placedCountsByObject.TryGetValue(entry.ObjectId,out remain);
     if(remain<=item.MinCount){blockReason="受游戏最低数量下限（"+item.MinCount+"）保护，无法拆除";return false;}
    }
    return true;
   }
   // Pre-build pieces for extras (non-target existing objects).
   var extraPieces=new Dictionary<int,Piece>();
   foreach(var idx in extraIndices)
   {
    var entry=existingPool[idx].Entry;
    LayoutItem item;catalog.TryGetValue(entry.ObjectId,out item);
    if(item==null)item=new LayoutItem{Id=entry.ObjectId,Name="设施 "+entry.ObjectId,Layer=3,OverlapLayers=new[]{2},RotationKind=LayoutRotationKind.FourWay,Cells=new[]{new LayoutCellOffset{X=0,Y=0,Water=false}}};
    var p=new Piece{Id=nextPieceId++,ObjectId=entry.ObjectId,Item=item,Entry=entry,IsTarget=false,Protected=protectedMap.ContainsKey(entry.Key),ProtectedReason=protectedMap.TryGetValue(entry.Key,out var pr)?pr:""};
    List<WorldCell> cells;string fcCode;int fcChunk,fcX,fcY;
    if(ResolvePlacementCells(chunkById,chunkByGrid,item,entry,out cells,out fcCode,out fcChunk,out fcX,out fcY))p.Cells=cells;
    else if(chunkById.TryGetValue(entry.ChunkId,out var ch))p.Cells.Add(new WorldCell{WorldX=ch.X*10+entry.X,WorldY=ch.Y*10+entry.Y});
    extraPieces[idx]=p;
   }
   if(clearMode==LayoutClearMode.ClearAllExtra)
   {
    foreach(var idx in extraIndices)
    {
     string reason;
     if(CanSafelyUnplace(idx,out reason)){removalSet.Add(idx);placedCountsByObject[existingPool[idx].Entry.ObjectId]--;}
    }
   }
   // Build virtual final board containing remaining (non-removed) extra objects.
   var extraBoard=new Dictionary<string,List<Piece>>();
   foreach(var idx in extraIndices)if(!removalSet.Contains(idx))AddToBoard(extraBoard,extraPieces[idx]);
   // Validate all target entries (both retained and missing) against terrain, bounds, rotation, target-vs-target overlap, and remaining extra objects.
   var targetBoard=new Dictionary<string,List<Piece>>();
   var targetCellsByIndex=new Dictionary<int,List<WorldCell>>();
   var blockedExtraPieceIndices=new HashSet<int>();
   int blockedByExisting=0,protectedExisting=0;
   var pieceIdxByPieceId=new Dictionary<int,int>();
   foreach(var kv in extraPieces)pieceIdxByPieceId[kv.Value.Id]=kv.Key;
   for(int i=0;i<d.Objects.Length;i++)
   {
    var e=d.Objects[i];var item=catalog[e.ObjectId];
    List<WorldCell> cells;string failCode;int fChunk,fX,fY;
    if(!ResolvePlacementCells(chunkById,chunkByGrid,item,e,out cells,out failCode,out fChunk,out fX,out fY))
    {
     string msg=failCode=="rotation"?item.Name+" 不支持朝向编号 "+e.Rotate+"。"
      :failCode=="chunk_locked"?item.Name+" 占地跨入未解锁区域 "+fChunk+"。"
      :failCode=="terrain"?item.Name+" 所在位置地形不匹配（陆地／水域要求不符）。"
      :item.Name+" 占地超出领地边界。";
     issues.Add(new LayoutIssue{Code=failCode,ChunkId=fChunk,X=fX,Y=fY,Entry=e,Message=msg});
     continue;
    }
    int cwx,cwy;
    var targetConflict=FindConflict(targetBoard,item,cells,0,out cwx,out cwy);
    if(targetConflict!=null)
    {
     int cc,cx,cy;WorldToChunkCell(chunkByGrid,cwx,cwy,e,out cc,out cx,out cy);
     issues.Add(new LayoutIssue{Code="target_overlap",ChunkId=cc,X=cx,Y=cy,Entry=e,Blocker=targetConflict.Entry,Message="布局内部冲突："+item.Name+" 与 "+targetConflict.Item.Name+" 重叠。"});
     continue;
    }
    // Check conflict against remaining extra objects (may auto-schedule removal if ClearBlocking).
    var extraConflict=FindConflict(extraBoard,item,cells,0,out cwx,out cwy);
    while(extraConflict!=null)
    {
     int poolIdx=pieceIdxByPieceId[extraConflict.Id];
     if(clearMode==LayoutClearMode.ClearBlocking)
     {
      string protectReason;
      if(CanSafelyUnplace(poolIdx,out protectReason))
      {
       removalSet.Add(poolIdx);
       placedCountsByObject[existingPool[poolIdx].Entry.ObjectId]--;
       RemoveFromBoard(extraBoard,extraConflict);
       extraConflict=FindConflict(extraBoard,item,cells,0,out cwx,out cwy);
       continue;
      }
      int cc,cx,cy;WorldToChunkCell(chunkByGrid,cwx,cwy,e,out cc,out cx,out cy);
      blockedByExisting++;protectedExisting++;
      issues.Add(new LayoutIssue{Code="unplace_protected",ChunkId=cc,X=cx,Y=cy,Entry=e,Blocker=extraConflict.Entry,Message=item.Name+" 被现有 "+extraConflict.Item.Name+" 占用（"+protectReason+"）。"});
      break;
     }
     else
     {
      int cc,cx,cy;WorldToChunkCell(chunkByGrid,cwx,cwy,e,out cc,out cx,out cy);
      blockedByExisting++;
      string why;if(!CanSafelyUnplace(poolIdx,out why))protectedExisting++;
      issues.Add(new LayoutIssue{Code="blocked_existing",ChunkId=cc,X=cx,Y=cy,Entry=e,Blocker=extraConflict.Entry,Message=item.Name+" 被现有 "+extraConflict.Item.Name+" 占用。"});
      blockedExtraPieceIndices.Add(poolIdx);
      break;
     }
    }
    var tp=new Piece{Id=nextPieceId++,ObjectId=e.ObjectId,Item=item,Entry=e,IsTarget=true,Cells=cells};
    AddToBoard(targetBoard,tp);
    targetCellsByIndex[i]=cells;
   }
   // Also if ClearBlocking and layer limits or max counts would be exceeded by remaining extras, free extras of that type/layer.
   var purchases=missing.Where((v,i)=>sources[i]==null).ToArray();
   if(clearMode==LayoutClearMode.ClearBlocking)
   {
    foreach(var g in purchases.GroupBy(v=>v.ObjectId))
    {
     var item=catalog[g.Key];if(item.MaxCount<=0)continue;
     int excess=placedCountsByObject.TryGetValue(g.Key,out var cur)?cur+g.Count()-item.MaxCount:0;
     if(excess<=0)continue;
     foreach(var idx in extraIndices)
     {
      if(excess<=0)break;
      if(removalSet.Contains(idx)||existingPool[idx].Entry.ObjectId!=g.Key)continue;
      string reason;if(!CanSafelyUnplace(idx,out reason))continue;
      removalSet.Add(idx);placedCountsByObject[g.Key]--;excess--;
     }
    }
    foreach(var g in purchases.Where(v=>catalog[v.ObjectId].LayerLimit>0).GroupBy(v=>catalog[v.ObjectId].Layer))
    {
     int limit=g.Min(v=>catalog[v.ObjectId].LayerLimit);
     int curLayer=w.Objects.Where((o,idx)=>!removalSet.Contains(idx)&&catalog.ContainsKey(o.ObjectId)&&catalog[o.ObjectId].LayerLimit>0&&catalog[o.ObjectId].Layer==g.Key).Count();
     int excess=curLayer+g.Count()-limit;
     if(excess<=0)continue;
     foreach(var idx in extraIndices)
     {
      if(excess<=0)break;
      if(removalSet.Contains(idx))continue;
      int oid=existingPool[idx].Entry.ObjectId;
      if(!catalog.TryGetValue(oid,out var it)||it.LayerLimit<=0||it.Layer!=g.Key)continue;
      string reason;if(!CanSafelyUnplace(idx,out reason))continue;
      removalSet.Add(idx);placedCountsByObject[oid]--;excess--;
     }
    }
   }
   // Check MaxCount & LayerLimit after planned removals.
   foreach(var g in purchases.GroupBy(v=>v.ObjectId))
   {
    var item=catalog[g.Key];
    int remainingPlaced=placedCountsByObject.TryGetValue(g.Key,out var c)?c:0;
    if(item.MaxCount>0&&remainingPlaced+g.Count()>item.MaxCount)
     throw new InvalidOperationException(item.Name+" 超过建造上限；已优先复用可移动的同类设施。");
   }
   foreach(var g in purchases.Where(v=>catalog[v.ObjectId].LayerLimit>0).GroupBy(v=>catalog[v.ObjectId].Layer))
   {
    int limit=g.Min(v=>catalog[v.ObjectId].LayerLimit);
    int remainingLayer=w.Objects.Where((o,idx)=>!removalSet.Contains(idx)&&catalog.ContainsKey(o.ObjectId)&&catalog[o.ObjectId].LayerLimit>0&&catalog[o.ObjectId].Layer==g.Key).Count();
    if(remainingLayer+g.Count()>limit)throw new InvalidOperationException("装饰层 "+g.Key+" 超过当前领地容量。");
   }
   // Compute purchase costs. Note: for crafting furniture (ObjectType=1), unplaced furniture returns to inventory,
   // so add unplaced count of same ObjectId back to Owned (never over-crediting currencies/materials).
   var unplacedFurnitureBonus=new Dictionary<int,long>();
   foreach(var idx in removalSet)
   {
    var e=existingPool[idx].Entry;
    if(catalog.TryGetValue(e.ObjectId,out var it)&&it.ObjectType==1)
    {long cur;unplacedFurnitureBonus.TryGetValue(e.ObjectId,out cur);unplacedFurnitureBonus[e.ObjectId]=cur+1;}
   }
   var costs=new Dictionary<string,LayoutCost>();
   foreach(var e in purchases)foreach(var cost in catalog[e.ObjectId].Costs)
   {
    if(cost.Count<0||cost.Owned<0)throw new InvalidOperationException("设施价格或库存无效。");
    if(!costs.TryGetValue(cost.Key,out var c))
    {
     long bonus=cost.Type==65&&unplacedFurnitureBonus.TryGetValue(cost.Id,out var b)?b:0;
     costs[cost.Key]=c=new LayoutCost{Type=cost.Type,Id=cost.Id,Name=cost.Name,Owned=cost.Owned+bonus};
    }
    c.Count=checked(c.Count+cost.Count);
   }
   var removals=removalSet.Select(idx=>existingPool[idx].Entry).OrderByDescending(e=>catalog.TryGetValue(e.ObjectId,out var it)?it.Layer:3).ThenBy(e=>e.Key,StringComparer.Ordinal).ToArray();
   // 2. Build conflict-free execution steps when all target placements have no issues.
   var steps=new List<LayoutStep>();
   int temporaryMoves=0;
   if(issues.Count==0)
   {
    // Phase 1: Unplace scheduled removals.
    foreach(var rem in removals)steps.Add(new LayoutStep{Kind="unplace",ObjectId=rem.ObjectId,Source=rem});
    // Build live board AFTER removals, BEFORE moves.
    var liveBoard=new Dictionary<string,List<Piece>>();
    foreach(var idx in extraIndices)if(!removalSet.Contains(idx))AddToBoard(liveBoard,extraPieces[idx]);
    // Add retained objects to liveBoard.
    for(int i=0;i<retainedEntries.Count;i++)
    {
     var e=retainedEntries[i];var item=catalog[e.ObjectId];
     List<WorldCell> cells;string fc;int fch,fx,fy;
     if(!ResolvePlacementCells(chunkById,chunkByGrid,item,e,out cells,out fc,out fch,out fx,out fy))continue;
     AddToBoard(liveBoard,new Piece{Id=nextPieceId++,ObjectId=e.ObjectId,Item=item,Entry=e,IsTarget=true,Cells=cells});
    }
    // Add movable objects at their CURRENT (source) positions and create MoveOrder entries.
    var moves=new List<MoveOrder>();
    var reservedTargetCells=new HashSet<string>(StringComparer.Ordinal);
    for(int i=0;i<d.Objects.Length;i++)if(targetCellsByIndex.TryGetValue(i,out var tc))for(int j=0;j<tc.Count;j++)reservedTargetCells.Add(CellKey(tc[j].WorldX,tc[j].WorldY));
    for(int i=0;i<missing.Length;i++)
    {
     if(sources[i]==null)continue;
     var src=sources[i];var dst=missing[i];var item=catalog[dst.ObjectId];
     List<WorldCell> srcCells;string fc1;int fch1,fx1,fy1;
     if(!ResolvePlacementCells(chunkById,chunkByGrid,item,src,out srcCells,out fc1,out fch1,out fx1,out fy1))
     {
      srcCells=new List<WorldCell>();
      if(chunkById.TryGetValue(src.ChunkId,out var sc))srcCells.Add(new WorldCell{WorldX=sc.X*10+src.X,WorldY=sc.Y*10+src.Y});
     }
     List<WorldCell> dstCells;string fc2;int fch2,fx2,fy2;
     ResolvePlacementCells(chunkById,chunkByGrid,item,dst,out dstCells,out fc2,out fch2,out fx2,out fy2);
     var piece=new Piece{Id=nextPieceId++,ObjectId=dst.ObjectId,Item=item,Entry=src,IsTarget=true,Cells=srcCells};
     AddToBoard(liveBoard,piece);
     moves.Add(new MoveOrder{Piece=piece,Current=src,Target=dst,TargetCells=dstCells,Done=false});
    }
    // Phase 2: Iteratively emit non-conflicting moves; break cycles with temporary parking moves.
    var unlockedChunks=w.Chunks.Where(c=>c.Unlocked).OrderBy(c=>c.Id).ToArray();
    int remainingMoves=moves.Count;
    int parkingBudget=Math.Max(32,moves.Count*2+16);
    while(remainingMoves>0)
    {
     bool progressed=false;
     for(int i=0;i<moves.Count;i++)
     {
      var m=moves[i];if(m.Done)continue;
      if(!CanPlaceOnBoard(liveBoard,m.Piece.Item,m.TargetCells,m.Piece.Id))continue;
      RemoveFromBoard(liveBoard,m.Piece);
      m.Piece.Entry=m.Target;m.Piece.Cells=m.TargetCells;
      AddToBoard(liveBoard,m.Piece);
      steps.Add(new LayoutStep{Kind="move",ObjectId=m.Piece.ObjectId,Source=m.Current,Target=m.Target});
      m.Current=m.Target;m.Done=true;remainingMoves--;progressed=true;
     }
     if(progressed)continue;
     // Cycle / deadlock detected: find a movable piece that blocks another move (or any unfinished move) and park it temporarily.
     if(parkingBudget<=0)
     {
      var stuck=moves.First(m=>!m.Done);
      issues.Add(new LayoutIssue{Code="no_parking",ChunkId=stuck.Target.ChunkId,X=stuck.Target.X,Y=stuck.Target.Y,Entry=stuck.Target,Message="设施移动环路过于密集，未能规划出无冲突中转方案。"});
      break;
     }
     MoveOrder chosen=null;LayoutEntry parkEntry=null;List<WorldCell> parkCells=null;
     // Prefer parking a piece that is blocking someone else and has smaller footprint.
     var blockerIds=new HashSet<int>();
     for(int i=0;i<moves.Count;i++)
     {
      var m=moves[i];if(m.Done)continue;
      int wx,wy;var c=FindConflict(liveBoard,m.Piece.Item,m.TargetCells,m.Piece.Id,out wx,out wy);
      if(c!=null)blockerIds.Add(c.Id);
     }
     var candidates=moves.Where(m=>!m.Done).OrderByDescending(m=>blockerIds.Contains(m.Piece.Id)).ThenBy(m=>m.Piece.Cells.Count).ToList();
     for(int i=0;i<candidates.Count;i++)
     {
      var cand=candidates[i];
      List<WorldCell> foundCells;
      var spot=FindTemporarySpot(unlockedChunks,chunkById,chunkByGrid,liveBoard,reservedTargetCells,cand.Piece,out foundCells);
      if(spot!=null){chosen=cand;parkEntry=spot;parkCells=foundCells;break;}
     }
     if(chosen==null)
     {
      var stuck=candidates[0];
      issues.Add(new LayoutIssue{Code="no_parking",ChunkId=stuck.Target.ChunkId,X=stuck.Target.X,Y=stuck.Target.Y,Entry=stuck.Target,Message=stuck.Piece.Item.Name+" 与其他待移动设施相互挡格，且已解锁区域内没有可用临时中转空位。"});
      break;
     }
     RemoveFromBoard(liveBoard,chosen.Piece);
     var prev=chosen.Current;
     chosen.Piece.Entry=parkEntry;chosen.Piece.Cells=parkCells;chosen.Current=parkEntry;
     AddToBoard(liveBoard,chosen.Piece);
     steps.Add(new LayoutStep{Kind="park",ObjectId=chosen.Piece.ObjectId,Source=prev,Target=parkEntry});
     temporaryMoves++;parkingBudget--;
    }
    // Phase 3: New placements (Layer 1 -> 2 -> 3 for clean visual layering).
    if(issues.Count==0)
    {
     var orderedNew=Enumerable.Range(0,missing.Length).Where(i=>sources[i]==null).OrderBy(i=>catalog[missing[i].ObjectId].Layer).ThenBy(i=>i).ToArray();
     for(int k=0;k<orderedNew.Length;k++)
     {
      var e=missing[orderedNew[k]];
      steps.Add(new LayoutStep{Kind="place",ObjectId=e.ObjectId,Target=e});
     }
    }
   }
   var costArray=costs.Values.OrderBy(v=>v.Key,StringComparer.Ordinal).ToArray();
   var stepArray=issues.Count==0?steps.ToArray():new LayoutStep[0];
   // 3. Plan one-click crafting for missing inventory furniture (ObjectType == 1, Cost Type == 65).
   var craftPlanList=new List<LayoutCraftItem>();
   var craftMatDict=new Dictionary<string,LayoutCost>();
   var remainingMat=new Dictionary<string,long>();
   int remainingSlots=w.CraftingSlotLimit>0?Math.Max(0,w.CraftingSlotLimit-w.CraftingSlotsUsed):int.MaxValue;
   foreach(var cost in costArray)
   {
    if(cost.Type!=65||cost.Missing<=0)continue;
    int missingCount=(int)Math.Min(int.MaxValue,cost.Missing);
    if(!catalog.TryGetValue(cost.Id,out var item)||item.ObjectType!=1)
    {
     craftPlanList.Add(new LayoutCraftItem{ObjectId=cost.Id,Name=cost.Name,Missing=missingCount,Craftable=0,BlockedReason="未找到家具配方"});
     continue;
    }
    var recipe=item.CraftCosts;
    if(recipe==null||recipe.Length==0)
    {
     craftPlanList.Add(new LayoutCraftItem{ObjectId=item.Id,Name=item.Name,Missing=missingCount,Craftable=0,BlockedReason="未读取到制作配方"});
     continue;
    }
    foreach(var rc in recipe)
    {
     if(rc.Count<0||rc.Owned<0)throw new InvalidOperationException("设施价格或库存无效。");
     if(rc.Count==0)continue;
     if(!craftMatDict.TryGetValue(rc.Key,out var agg))
      craftMatDict[rc.Key]=agg=new LayoutCost{Type=rc.Type,Id=rc.Id,Name=rc.Name,Owned=rc.Owned};
     agg.Count=checked(agg.Count+checked(rc.Count*(long)missingCount));
     if(!remainingMat.ContainsKey(rc.Key))remainingMat[rc.Key]=Math.Max(0,rc.Owned);
    }
    if(!item.Unlocked)
    {
     craftPlanList.Add(new LayoutCraftItem{ObjectId=item.Id,Name=item.Name,Missing=missingCount,Craftable=0,BlockedReason="设施尚未解锁"});
     continue;
    }
    long baseOwned=item.Costs!=null?item.Costs.Where(c=>c.Type==65&&c.Id==item.Id).Sum(c=>c.Owned):0;
    long placedCount=w.Objects!=null?w.Objects.Count(o=>o.ObjectId==item.Id):0;
    long totalOwned=Math.Max(item.TotalOwned,baseOwned+placedCount);
    bool needsNewSlot=totalOwned==0;
    if(needsNewSlot&&remainingSlots<=0)
    {
     craftPlanList.Add(new LayoutCraftItem{ObjectId=item.Id,Name=item.Name,Missing=missingCount,Craftable=0,BlockedReason="制作背包格位已满"});
     continue;
    }
    int maxByCap=item.MaxCount>0?(int)Math.Max(0,Math.Min(missingCount,item.MaxCount-totalOwned)):missingCount;
    if(maxByCap<=0)
    {
     craftPlanList.Add(new LayoutCraftItem{ObjectId=item.Id,Name=item.Name,Missing=missingCount,Craftable=0,BlockedReason="已达持有上限"});
     continue;
    }
    int maxByMat=maxByCap;
    foreach(var rc in recipe)
    {
     if(rc.Count<=0)continue;
     long avail=remainingMat.TryGetValue(rc.Key,out var rem)?rem:0;
     int can=(int)Math.Min(maxByMat,avail/rc.Count);
     if(can<maxByMat)maxByMat=can;
    }
    int craftable=Math.Max(0,maxByMat);
    if(craftable>0)
    {
     foreach(var rc in recipe)
     {
      if(rc.Count<=0)continue;
      remainingMat[rc.Key]=Math.Max(0,remainingMat[rc.Key]-rc.Count*(long)craftable);
     }
     if(needsNewSlot&&remainingSlots<int.MaxValue)remainingSlots--;
    }
    string reason="";
    if(craftable<missingCount)
    {
     if(maxByCap<missingCount&&craftable==maxByCap)reason="已达持有上限";
     else reason="制作原料不足";
    }
    craftPlanList.Add(new LayoutCraftItem{ObjectId=item.Id,Name=item.Name,Missing=missingCount,Craftable=craftable,BlockedReason=reason});
   }
   var craftPlan=craftPlanList.ToArray();
   var craftMaterials=craftMatDict.Values.OrderBy(v=>v.Key,StringComparer.Ordinal).ToArray();
   var totalDemandDict=new Dictionary<string,LayoutCost>();
   foreach(var c in costArray)
   {
    if(c.Type!=64&&c.Type!=66)continue;
    totalDemandDict[c.Key]=new LayoutCost{Type=c.Type,Id=c.Id,Name=c.Name,Count=c.Count,Owned=c.Owned};
   }
   foreach(var cm in craftMaterials)
   {
    if(!totalDemandDict.TryGetValue(cm.Key,out var td))
     totalDemandDict[cm.Key]=td=new LayoutCost{Type=cm.Type,Id=cm.Id,Name=cm.Name,Owned=cm.Owned};
    td.Count=checked(td.Count+cm.Count);
   }
   var totalMaterialDemand=totalDemandDict.Values.OrderBy(v=>v.Key,StringComparer.Ordinal).ToArray();
   var quote=new LayoutQuote
   {
    ClearMode=clearMode,
    FootprintsComplete=footprintsComplete,
    Existing=retainedEntries.Count,
    Missing=missing,
    Sources=sources,
    Removals=removals,
    Steps=stepArray,
    Issues=issues.ToArray(),
    TemporaryMoves=temporaryMoves,
    BlockedByExisting=blockedByExisting,
    ProtectedExisting=protectedExisting,
    Costs=costArray,
    CraftPlan=craftPlan,
    CraftMaterials=craftMaterials,
    TotalMaterialDemand=totalMaterialDemand
   };
   quote.Signature=LayoutPlanner.ComputeSignature(w,d,clearMode,costArray,removals,stepArray,craftPlan);
   return quote;
  }

  private sealed class PresetVariant
  {
   public int Rotate;
   public LayoutCellOffset[] Offsets;
  }
  private sealed class PresetPlacement
  {
   public LayoutItem Item;
   public LayoutEntry Entry;
   public long[] CellKeys;
   public int[] CellWx;
   public int[] CellWy;
   public int SoftHits;
   public int OffPrimary;
   public int ChunkSpan;
   public int CenterWx;
   public int CenterWy;
   public bool ExactExisting;
   public int ChunkMaskSingleId;
  }
  private sealed class PresetCandidatePlan
  {
   public List<PresetPlacement> Large=new List<PresetPlacement>();
   public List<LayoutEntry> Farms=new List<LayoutEntry>();
   public int FarmComponents;
   public int LoggingPlaced;
   public int MiningPlaced;
   public int FarmingPlaced;
   public LayoutDocument Document;
   public LayoutQuote Quote;
  }
  private static long PackCell(int wx,int wy)=>(((long)(wx+10000))<<20)|(long)(wy+10000);
  private static void UnpackCell(long key,out int wx,out int wy)
  {
   wx=(int)(key>>20)-10000;
   wy=(int)(key&0xFFFFFL)-10000;
  }
  private static int ResourceCap(LayoutItem item)
  {
   if(item.MaxCount>0)return Math.Min(item.MaxCount,2000);
   return item.Function==3?100:2;
  }
  private static LayoutCellOffset[] BuildCenteredBox(int minX,int maxX,int minY,int maxY)
  {
   var list=new List<LayoutCellOffset>((maxX-minX+1)*(maxY-minY+1));
   for(int y=minY;y<=maxY;y++)for(int x=minX;x<=maxX;x++)list.Add(new LayoutCellOffset{X=x,Y=y,Water=false});
   return list.ToArray();
  }
  private static PresetVariant[] BuildPresetVariants(LayoutItem item,bool compactFallback)
  {
   if(item.HasFootprint)
   {
    int[] rots=item.RotationKind==LayoutRotationKind.NoRotation?new[]{1}:item.RotationKind==LayoutRotationKind.Flip?new[]{1,2}:new[]{1,2,3,4};
    var seen=new HashSet<string>(StringComparer.Ordinal);
    var list=new List<PresetVariant>();
    for(int i=0;i<rots.Length;i++)
    {
     var cells=TransformCells(item,rots[i]);
     string sig=string.Join(";",cells.OrderBy(c=>c.Y).ThenBy(c=>c.X).Select(c=>c.X+":"+c.Y+":"+(c.Water?1:0)));
     if(seen.Add(sig))list.Add(new PresetVariant{Rotate=rots[i],Offsets=cells});
    }
    return list.ToArray();
   }
   if(item.Function==3)
    return new[]{new PresetVariant{Rotate=1,Offsets=new[]{new LayoutCellOffset{X=0,Y=0,Water=false}}}};
   return new[]
   {
    new PresetVariant
    {
     Rotate=1,
     Offsets=compactFallback?BuildCenteredBox(-3,3,-3,3):BuildCenteredBox(-5,4,-5,4)
    }
   };
  }
  private static bool IsSingleGroundFarm(LayoutItem item)
  {
   if(!item.HasFootprint)return true;
   return item.Cells.Length==1&&!item.Cells[0].Water&&item.Cells[0].X==0&&item.Cells[0].Y==0;
  }
  private static bool BoardConflicts(Dictionary<long,List<LayoutItem>> board,LayoutItem item,long[] keys)
  {
   for(int i=0;i<keys.Length;i++)
   {
    List<LayoutItem> list;
    if(!board.TryGetValue(keys[i],out list))continue;
    for(int j=0;j<list.Count;j++)if(LayersConflict(item,list[j]))return true;
   }
   return false;
  }
  private static int CountBoardConflicts(Dictionary<long,List<LayoutItem>> board,LayoutItem item,long[] keys)
  {
   int hits=0;
   for(int i=0;i<keys.Length;i++)
   {
    List<LayoutItem> list;
    if(!board.TryGetValue(keys[i],out list))continue;
    for(int j=0;j<list.Count;j++)if(LayersConflict(item,list[j])){hits++;break;}
   }
   return hits;
  }
  private static void AddItemToBoard(Dictionary<long,List<LayoutItem>> board,LayoutItem item,long[] keys)
  {
   for(int i=0;i<keys.Length;i++)
   {
    List<LayoutItem> list;
    if(!board.TryGetValue(keys[i],out list))board[keys[i]]=list=new List<LayoutItem>();
    list.Add(item);
   }
  }
  private static void RemoveItemFromBoard(Dictionary<long,List<LayoutItem>> board,LayoutItem item,long[] keys)
  {
   for(int i=0;i<keys.Length;i++)
   {
    List<LayoutItem> list;
    if(!board.TryGetValue(keys[i],out list))continue;
    list.Remove(item);
    if(list.Count==0)board.Remove(keys[i]);
   }
  }
  private static PresetPlacement TryBuildCandidate(
   LayoutItem item,
   LayoutChunk anchorChunk,
   int lx,
   int ly,
   PresetVariant variant,
   Dictionary<string,LayoutChunk> chunkByGrid,
   Dictionary<long,List<LayoutItem>> hardBoard,
   Dictionary<long,List<LayoutItem>> softBoard,
   Dictionary<long,List<LayoutItem>> placedBoard,
   HashSet<long> primaryGround,
   HashSet<string> existingExactKeys)
  {
   var offsets=variant.Offsets;
   int len=offsets.Length;
   int baseX=anchorChunk.X*10+lx,baseY=anchorChunk.Y*10+ly;
   var keys=new long[len];
   var cellWx=new int[len];
   var cellWy=new int[len];
   int offPrimary=0,sumX=0,sumY=0,firstChunkId=-1,chunkSpan=0;
   var seenChunks=len>1?new HashSet<int>():null;
   for(int i=0;i<len;i++)
   {
    int wx=baseX+offsets[i].X,wy=baseY+offsets[i].Y;
    int cgx=FloorDiv(wx,10),cgy=FloorDiv(wy,10);
    int clx=wx-cgx*10,cly=wy-cgy*10;
    LayoutChunk targetChunk;
    if(!chunkByGrid.TryGetValue(GridKey(cgx,cgy),out targetChunk)||!targetChunk.Unlocked)return null;
    char t=TerrainAt(targetChunk,clx,cly);
    char need=offsets[i].Water?'W':'G';
    if(t!=need)return null;
    long ck=PackCell(wx,wy);
    keys[i]=ck;cellWx[i]=wx;cellWy[i]=wy;
    sumX+=wx;sumY+=wy;
    if(!offsets[i].Water&&!primaryGround.Contains(ck))offPrimary++;
    if(len==1){firstChunkId=targetChunk.Id;chunkSpan=1;}
    else if(seenChunks.Add(targetChunk.Id)){if(firstChunkId<0)firstChunkId=targetChunk.Id;chunkSpan++;}
   }
   if(BoardConflicts(hardBoard,item,keys))return null;
   if(placedBoard!=null&&BoardConflicts(placedBoard,item,keys))return null;
   var entry=new LayoutEntry{ObjectId=item.Id,ChunkId=anchorChunk.Id,X=lx,Y=ly,Rotate=variant.Rotate};
   return new PresetPlacement
   {
    Item=item,
    Entry=entry,
    CellKeys=keys,
    CellWx=cellWx,
    CellWy=cellWy,
    SoftHits=CountBoardConflicts(softBoard,item,keys),
    OffPrimary=offPrimary,
    ChunkSpan=chunkSpan,
    CenterWx=sumX/len,
    CenterWy=sumY/len,
    ExactExisting=existingExactKeys.Contains(entry.Key),
    ChunkMaskSingleId=chunkSpan==1?firstChunkId:-1
   };
  }
  private static int CountFreeNeighbors(PresetPlacement p,HashSet<long> unlockedGround,Dictionary<long,List<LayoutItem>> hardBoard,Dictionary<long,List<LayoutItem>> placedBoard)
  {
   var own=new HashSet<long>(p.CellKeys);
   var seen=new HashSet<long>();
   int free=0;
   for(int i=0;i<p.CellKeys.Length;i++)
   {
    int wx=p.CellWx[i],wy=p.CellWy[i];
    for(int d=0;d<4;d++)
    {
     int nx=wx+(d==0?1:d==1?-1:0);
     int ny=wy+(d==2?1:d==3?-1:0);
     long nk=PackCell(nx,ny);
     if(own.Contains(nk)||!seen.Add(nk))continue;
     if(!unlockedGround.Contains(nk))continue;
     if(hardBoard.ContainsKey(nk)||placedBoard.ContainsKey(nk))continue;
     free++;
    }
   }
   return free;
  }
  private static HashSet<int> FindCleanFullFarmChunks(
   LayoutChunk[] unlockedChunks,
   LayoutItem farmSample,
   Dictionary<long,List<LayoutItem>> hardBoard,
   Dictionary<long,List<LayoutItem>> softBoard,
   Dictionary<long,List<LayoutItem>> placedBoard)
  {
   var clean=new HashSet<int>();
   if(farmSample==null)return clean;
   var probe=new long[1];
   for(int c=0;c<unlockedChunks.Length;c++)
   {
    var chunk=unlockedChunks[c];
    bool ok=true;
    int bx=chunk.X*10,by=chunk.Y*10;
    for(int y=0;y<10&&ok;y++)for(int x=0;x<10&&ok;x++)
    {
     if(TerrainAt(chunk,x,y)!='G'){ok=false;break;}
     probe[0]=PackCell(bx+x,by+y);
     if(BoardConflicts(hardBoard,farmSample,probe)||BoardConflicts(softBoard,farmSample,probe)||BoardConflicts(placedBoard,farmSample,probe))ok=false;
    }
    if(ok)clean.Add(chunk.Id);
   }
   return clean;
  }
  private static int CountPrimaryFreeForFarm(
   HashSet<long> primaryGround,
   LayoutItem farmSample,
   Dictionary<long,List<LayoutItem>> hardBoard,
   Dictionary<long,List<LayoutItem>> softBoard,
   Dictionary<long,List<LayoutItem>> placedBoard)
  {
   if(farmSample==null)return 0;
   int count=0;
   var probe=new long[1];
   foreach(var ck in primaryGround)
   {
    probe[0]=ck;
    if(BoardConflicts(hardBoard,farmSample,probe)||BoardConflicts(softBoard,farmSample,probe)||BoardConflicts(placedBoard,farmSample,probe))continue;
    count++;
   }
   return count;
  }
  private static PresetPlacement FindBestLargePlacement(
   LayoutItem item,
   PresetVariant[] variants,
   LayoutChunk[] unlockedChunks,
   Dictionary<string,LayoutChunk> chunkByGrid,
   Dictionary<long,List<LayoutItem>> hardBoard,
   Dictionary<long,List<LayoutItem>> softBoard,
   Dictionary<long,List<LayoutItem>> placedBoard,
   HashSet<long> unlockedGround,
   HashSet<long> primaryGround,
   HashSet<string> existingExactKeys,
   LayoutItem farmSample,
   int farmingTarget,
   int refWx,
   int refWy,
   bool tightPack=false)
  {
   var cleanFarmChunks=FindCleanFullFarmChunks(unlockedChunks,farmSample,hardBoard,softBoard,placedBoard);
   int cleanFarmCount=cleanFarmChunks.Count;
   int onlyCleanChunk=cleanFarmCount==1?cleanFarmChunks.First():-1;
   int primaryFreeBefore=farmingTarget>0&&farmSample!=null?CountPrimaryFreeForFarm(primaryGround,farmSample,hardBoard,softBoard,placedBoard):0;
   PresetPlacement best=null;
   long bestScore=long.MaxValue;
   for(int c=0;c<unlockedChunks.Length;c++)
   {
    var chunk=unlockedChunks[c];
    for(int y=0;y<10;y++)for(int x=0;x<10;x++)
    {
     for(int v=0;v<variants.Length;v++)
     {
      var cand=TryBuildCandidate(item,chunk,x,y,variants[v],chunkByGrid,hardBoard,softBoard,placedBoard,primaryGround,existingExactKeys);
      if(cand==null)continue;
      bool breaksOnlyClean=false;
      if(onlyCleanChunk>=0)
      {
       if(cand.ChunkMaskSingleId==onlyCleanChunk)breaksOnlyClean=true;
       else
       {
        for(int i=0;i<cand.CellWx.Length;i++)
        {
         int cgx=FloorDiv(cand.CellWx[i],10),cgy=FloorDiv(cand.CellWy[i],10);
         LayoutChunk tc;
         if(chunkByGrid.TryGetValue(GridKey(cgx,cgy),out tc)&&tc.Id==onlyCleanChunk){breaksOnlyClean=true;break;}
        }
       }
      }
      int onPrimaryCount=cand.CellKeys.Length-cand.OffPrimary;
      bool starvesPrimaryFarms=farmingTarget>0&&primaryFreeBefore>=farmingTarget&&onPrimaryCount>0&&(primaryFreeBefore-onPrimaryCount)<farmingTarget;
      int freeNeighbors=CountFreeNeighbors(cand,unlockedGround,hardBoard,placedBoard);
      int dist=Math.Abs(cand.CenterWx-refWx)+Math.Abs(cand.CenterWy-refWy);
      long offPrimaryPenalty=cand.OffPrimary>0?(100000L+(long)cand.OffPrimary*10L):0L;
      long starvePenalty=starvesPrimaryFarms?150000L:0L;
      long score=tightPack
       ?((long)cand.SoftHits*1000000L
        +offPrimaryPenalty
        +starvePenalty
        +(breaksOnlyClean?30000L:0L)
        +(long)freeNeighbors*400L
        +(long)(cand.ChunkSpan-1)*100L
        +(long)dist*8L
        +(cand.ExactExisting?-150L:0L))
       :((long)cand.SoftHits*1000000L
        +offPrimaryPenalty
        +starvePenalty
        +(breaksOnlyClean?30000L:0L)
        +(long)(cand.ChunkSpan-1)*8000L
        +(long)freeNeighbors*40L
        +(long)dist*12L
        +(cand.ExactExisting?-150L:0L));
      if(score<bestScore)
      {
       bestScore=score;
       best=cand;
      }
     }
    }
   }
   return best;
  }
  private static List<PresetPlacement> BuildCompactCandidates(
   LayoutItem item,
   PresetVariant[] variants,
   LayoutChunk[] unlockedChunks,
   Dictionary<string,LayoutChunk> chunkByGrid,
   Dictionary<long,List<LayoutItem>> hardBoard,
   Dictionary<long,List<LayoutItem>> softBoard,
   HashSet<long> unlockedGround,
   HashSet<long> primaryGround,
   HashSet<string> existingExactKeys,
   int refWx,
   int refWy)
  {
   var emptyPlaced=new Dictionary<long,List<LayoutItem>>();
   var all=new List<PresetPlacement>();
   for(int c=0;c<unlockedChunks.Length;c++)
   {
    var chunk=unlockedChunks[c];
    var perChunk=new List<PresetPlacement>();
    for(int y=0;y<10;y++)for(int x=0;x<10;x++)
    {
     for(int v=0;v<variants.Length;v++)
     {
      var cand=TryBuildCandidate(item,chunk,x,y,variants[v],chunkByGrid,hardBoard,softBoard,emptyPlaced,primaryGround,existingExactKeys);
      if(cand!=null)perChunk.Add(cand);
     }
    }
    if(perChunk.Count==0)continue;
    var chosen=new HashSet<string>(StringComparer.Ordinal);
    void AddPick(PresetPlacement p){if(p!=null&&chosen.Add(p.Entry.Key))all.Add(p);}
    // Keep extreme corner-hugging spots + tightest overall spots inside each chunk so backtracking stays tiny yet complete.
    AddPick(perChunk.OrderBy(p=>p.SoftHits).ThenBy(p=>p.OffPrimary).ThenBy(p=>p.Entry.X+p.Entry.Y).First());
    AddPick(perChunk.OrderBy(p=>p.SoftHits).ThenBy(p=>p.OffPrimary).ThenBy(p=>(9-p.Entry.X)+p.Entry.Y).First());
    AddPick(perChunk.OrderBy(p=>p.SoftHits).ThenBy(p=>p.OffPrimary).ThenBy(p=>p.Entry.X+(9-p.Entry.Y)).First());
    AddPick(perChunk.OrderBy(p=>p.SoftHits).ThenBy(p=>p.OffPrimary).ThenBy(p=>(9-p.Entry.X)+(9-p.Entry.Y)).First());
    foreach(var p in perChunk.OrderBy(p=>p.SoftHits).ThenBy(p=>p.OffPrimary).ThenBy(p=>p.ChunkSpan).ThenBy(p=>CountFreeNeighbors(p,unlockedGround,hardBoard,emptyPlaced)).ThenBy(p=>Math.Abs(p.CenterWx-refWx)+Math.Abs(p.CenterWy-refWy)).Take(4))
     AddPick(p);
   }
   return all.OrderBy(p=>p.SoftHits).ThenBy(p=>p.OffPrimary).ThenBy(p=>p.ChunkSpan).ThenBy(p=>Math.Abs(p.CenterWx-refWx)+Math.Abs(p.CenterWy-refWy)).ToList();
  }
  private static List<PresetPlacement> BacktrackLargeSlots(
   List<LayoutItem> slots,
   Dictionary<int,List<PresetPlacement>> candidatesByObject,
   Dictionary<long,List<LayoutItem>> placedBoard)
  {
   var bestList=new List<PresetPlacement>();
   long bestScore=long.MaxValue;
   var current=new List<PresetPlacement>();
   int nodes=0;
   const int maxNodes=2500;
   void Dfs(int idx,long curPenalty)
   {
    if(nodes>=maxNodes)return;
    nodes++;
    if(current.Count>bestList.Count||(current.Count==bestList.Count&&curPenalty<bestScore))
    {
     bestList=new List<PresetPlacement>(current);
     bestScore=curPenalty;
    }
    if(idx>=slots.Count)return;
    if(current.Count+(slots.Count-idx)<bestList.Count)return;
    var item=slots[idx];
    List<PresetPlacement> cands;
    if(candidatesByObject.TryGetValue(item.Id,out cands))
    {
     int tried=0;
     for(int i=0;i<cands.Count&&nodes<maxNodes;i++)
     {
      var cand=cands[i];
      if(BoardConflicts(placedBoard,item,cand.CellKeys))continue;
      AddItemToBoard(placedBoard,item,cand.CellKeys);
      current.Add(cand);
      long add=(long)cand.SoftHits*1000000L+(long)cand.OffPrimary*100000L+(long)(cand.ChunkSpan-1)*8000L+(cand.ExactExisting?-150L:0L);
      Dfs(idx+1,curPenalty+add);
      current.RemoveAt(current.Count-1);
      RemoveItemFromBoard(placedBoard,item,cand.CellKeys);
      tried++;
      if(bestList.Count==slots.Count&&bestScore<=0)return;
      if(tried>=12)break;
     }
    }
    // Also allow skipping this slot when the board is too tight so remaining slots can still fit.
    if(current.Count+(slots.Count-idx-1)>=bestList.Count)Dfs(idx+1,curPenalty+5000000L);
   }
   Dfs(0,0);
   return bestList;
  }
  private static int PlaceContiguousFarms(
   LayoutItem farmItem,
   int remaining,
   LayoutChunk[] unlockedChunks,
   Dictionary<string,LayoutChunk> chunkByGrid,
   Dictionary<long,List<LayoutItem>> hardBoard,
   Dictionary<long,List<LayoutItem>> softBoard,
   Dictionary<long,List<LayoutItem>> placedBoard,
   HashSet<long> primaryGround,
   HashSet<long> existingFarmCells,
   int clusterWx,
   int clusterWy,
   List<LayoutEntry> output)
  {
   if(remaining<=0)return 0;
   var allFree=new Dictionary<long,LayoutEntry>();
   var softCells=new HashSet<long>();
   var chunkFreeCounts=new Dictionary<int,int>();
   var chunkReuseCounts=new Dictionary<int,int>();
   var chunkHasPrimary=new HashSet<int>();
   var probe=new long[1];
   for(int c=0;c<unlockedChunks.Length;c++)
   {
    var chunk=unlockedChunks[c];
    int bx=chunk.X*10,by=chunk.Y*10;
    int cleanCount=0,reuseCount=0;
    for(int y=0;y<10;y++)for(int x=0;x<10;x++)
    {
     if(TerrainAt(chunk,x,y)!='G')continue;
     long ck=PackCell(bx+x,by+y);
     probe[0]=ck;
     if(BoardConflicts(hardBoard,farmItem,probe)||BoardConflicts(placedBoard,farmItem,probe))continue;
     bool isSoft=BoardConflicts(softBoard,farmItem,probe);
     if(isSoft)softCells.Add(ck);else cleanCount++;
     if(existingFarmCells.Contains(ck))reuseCount++;
     if(primaryGround.Contains(ck))chunkHasPrimary.Add(chunk.Id);
     allFree[ck]=new LayoutEntry{ObjectId=farmItem.Id,ChunkId=chunk.Id,X=x,Y=y,Rotate=1};
    }
    chunkFreeCounts[chunk.Id]=cleanCount;
    chunkReuseCounts[chunk.Id]=reuseCount;
   }
   if(allFree.Count==0)return 0;
   // Fast path: pick a single clean unlocked chunk that holds all requested farms in one neat rectangle.
   LayoutChunk bestCleanChunk=null;
   long bestChunkScore=long.MaxValue;
   for(int c=0;c<unlockedChunks.Length;c++)
   {
    var chunk=unlockedChunks[c];
    int cnt;
    if(!chunkFreeCounts.TryGetValue(chunk.Id,out cnt)||cnt<remaining)continue;
    int cx=chunk.X*10+5,cy=chunk.Y*10+5;
    int dist=Math.Abs(cx-clusterWx)+Math.Abs(cy-clusterWy);
    int reuse;chunkReuseCounts.TryGetValue(chunk.Id,out reuse);
    bool onPrimary=chunkHasPrimary.Contains(chunk.Id);
    long score=(onPrimary?0L:100000L)+(long)dist*20L-(long)reuse*15L;
    if(score<bestChunkScore){bestChunkScore=score;bestCleanChunk=chunk;}
   }
   if(bestCleanChunk!=null)
   {
    int bx=bestCleanChunk.X*10,by=bestCleanChunk.Y*10;
    int placed=0;
    for(int y=0;y<10&&placed<remaining;y++)for(int x=0;x<10&&placed<remaining;x++)
    {
     long ck=PackCell(bx+x,by+y);
     LayoutEntry e;
     if(!allFree.TryGetValue(ck,out e)||softCells.Contains(ck))continue;
     output.Add(e);
     AddItemToBoard(placedBoard,farmItem,new[]{ck});
     placed++;
    }
    return 1;
   }
   // General path: grow compact 4-connected blocks across adjacent unlocked ground cells.
   var picked=new HashSet<long>();
   int componentsUsed=0;
   while(remaining>0)
   {
    // Prefer clean cells whenever clean cells alone cover remaining; keep farms in a single contiguous
    // component whenever possible (preferring primary landmass first, then any clean landmass).
    int anyCleanCount=0;
    foreach(var ck in allFree.Keys)if(!picked.Contains(ck)&&!softCells.Contains(ck))anyCleanCount++;
    bool requireClean=anyCleanCount>=remaining;
    var pool=new HashSet<long>();
    foreach(var ck in allFree.Keys)
    {
     if(picked.Contains(ck))continue;
     if(requireClean&&softCells.Contains(ck))continue;
     pool.Add(ck);
    }
    if(pool.Count==0)
    {
     foreach(var ck in allFree.Keys)if(!picked.Contains(ck))pool.Add(ck);
     if(pool.Count==0)break;
    }
    // Find 4-connected components within pool.
    var visited=new HashSet<long>();
    var components=new List<List<long>>();
    var queue=new Queue<long>();
    foreach(var start in pool)
    {
     if(!visited.Add(start))continue;
     var comp=new List<long>();
     queue.Enqueue(start);
     while(queue.Count>0)
     {
      long cur=queue.Dequeue();
      comp.Add(cur);
      int wx,wy;UnpackCell(cur,out wx,out wy);
      for(int d=0;d<4;d++)
      {
       long nk=PackCell(wx+(d==0?1:d==1?-1:0),wy+(d==2?1:d==3?-1:0));
       if(pool.Contains(nk)&&visited.Add(nk))queue.Enqueue(nk);
      }
     }
     components.Add(comp);
    }
    // Prefer a component that fits all remaining farms (primary landmass first, then closest to cluster);
    // otherwise take the largest component (preferring primary landmass on ties).
    List<long> chosenComp=null;
    bool anyFits=components.Any(c=>c.Count>=remaining);
    long bestCompMetric=long.MaxValue;
    for(int i=0;i<components.Count;i++)
    {
     var comp=components[i];
     if(anyFits&&comp.Count<remaining)continue;
     int minDist=int.MaxValue,reuse=0;bool onPrimary=false;
     for(int j=0;j<comp.Count;j++)
     {
      int wx,wy;UnpackCell(comp[j],out wx,out wy);
      int d=Math.Abs(wx-clusterWx)+Math.Abs(wy-clusterWy);
      if(d<minDist)minDist=d;
      if(existingFarmCells.Contains(comp[j]))reuse++;
      if(primaryGround.Contains(comp[j]))onPrimary=true;
     }
     long metric=anyFits
      ?((onPrimary?0L:100000L)+(long)minDist*100L-(long)reuse*5L-(long)comp.Count)
      :(-(long)comp.Count*10000L+(onPrimary?0L:5000L)+(long)minDist*10L-(long)reuse);
     if(metric<bestCompMetric){bestCompMetric=metric;chosenComp=comp;}
    }
    if(chosenComp==null||chosenComp.Count==0)break;
    componentsUsed++;
    if(chosenComp.Count<=remaining)
    {
     chosenComp.Sort((a,b)=>
     {
      int ax,ay,bx,by;UnpackCell(a,out ax,out ay);UnpackCell(b,out bx,out by);
      int cmp=ay.CompareTo(by);return cmp!=0?cmp:ax.CompareTo(bx);
     });
     for(int i=0;i<chosenComp.Count;i++)
     {
      long ck=chosenComp[i];
      picked.Add(ck);
      output.Add(allFree[ck]);
      AddItemToBoard(placedBoard,farmItem,new[]{ck});
      remaining--;
     }
     continue;
    }
    // Grow a compact rectangle-like subset of size 'remaining' inside chosenComp.
    var compSet=new HashSet<long>(chosenComp);
    var compChunkCounts=new Dictionary<int,int>();
    for(int i=0;i<chosenComp.Count;i++)
    {
     int cid=allFree[chosenComp[i]].ChunkId;
     int cur;compChunkCounts.TryGetValue(cid,out cur);compChunkCounts[cid]=cur+1;
    }
    long seedKey=chosenComp[0];
    long bestSeedScore=long.MaxValue;
    for(int i=0;i<chosenComp.Count;i++)
    {
     long ck=chosenComp[i];
     int wx,wy;UnpackCell(ck,out wx,out wy);
     int cid=allFree[ck].ChunkId;
     int deg=0;
     for(int d=0;d<4;d++)if(compSet.Contains(PackCell(wx+(d==0?1:d==1?-1:0),wy+(d==2?1:d==3?-1:0))))deg++;
     int dist=Math.Abs(wx-clusterWx)+Math.Abs(wy-clusterWy);
     long score=(softCells.Contains(ck)?100000L:0L)-(long)compChunkCounts[cid]*30L-(long)deg*20L+(long)dist*8L-(existingFarmCells.Contains(ck)?40L:0L);
     if(score<bestSeedScore){bestSeedScore=score;seedKey=ck;}
    }
    int seedWx,seedWy;UnpackCell(seedKey,out seedWx,out seedWy);
    int seedChunkId=allFree[seedKey].ChunkId;
    var localPicked=new HashSet<long>();
    var frontier=new HashSet<long>();
    void AcceptCell(long ck)
    {
     localPicked.Add(ck);picked.Add(ck);frontier.Remove(ck);
     output.Add(allFree[ck]);
     AddItemToBoard(placedBoard,farmItem,new[]{ck});
     remaining--;
     int wx,wy;UnpackCell(ck,out wx,out wy);
     for(int d=0;d<4;d++)
     {
      long nk=PackCell(wx+(d==0?1:d==1?-1:0),wy+(d==2?1:d==3?-1:0));
      if(compSet.Contains(nk)&&!localPicked.Contains(nk))frontier.Add(nk);
     }
    }
    AcceptCell(seedKey);
    while(remaining>0&&frontier.Count>0)
    {
     long bestNext=0;long bestNextScore=long.MaxValue;
     foreach(var ck in frontier)
     {
      int wx,wy;UnpackCell(ck,out wx,out wy);
      int adjPicked=0;
      for(int d=0;d<4;d++)if(localPicked.Contains(PackCell(wx+(d==0?1:d==1?-1:0),wy+(d==2?1:d==3?-1:0))))adjPicked++;
      int distSeed=Math.Abs(wx-seedWx)+Math.Abs(wy-seedWy);
      int distCluster=Math.Abs(wx-clusterWx)+Math.Abs(wy-clusterWy);
      bool sameChunk=allFree[ck].ChunkId==seedChunkId;
      long score=(softCells.Contains(ck)?100000L:0L)
       -(long)adjPicked*600L
       -(sameChunk?220L:0L)
       -(existingFarmCells.Contains(ck)?35L:0L)
       +(long)distSeed*12L
       +(long)distCluster*4L;
      if(score<bestNextScore||(score==bestNextScore&&ck<bestNext)){bestNextScore=score;bestNext=ck;}
     }
     AcceptCell(bestNext);
    }
   }
   return componentsUsed;
  }
  public static LayoutPresetResult BuildMinimalResourcePreset(LayoutWorld w,int clearMode=LayoutClearMode.KeepOthers)
  {
   if(w==null||string.IsNullOrEmpty(w.Account))throw new InvalidOperationException("请先连接游戏并进入自己的领地，等待实时区域信息。");
   if(clearMode<LayoutClearMode.KeepOthers||clearMode>LayoutClearMode.ClearAllExtra)clearMode=LayoutClearMode.KeepOthers;
   var unlockedChunks=(w.Chunks??new LayoutChunk[0]).Where(c=>c!=null&&c.Unlocked).OrderBy(c=>c.Id).ToArray();
   if(unlockedChunks.Length==0)throw new InvalidOperationException("当前没有已解锁的领地区域。");
   var catalog=(w.Catalog??new LayoutItem[0]).Where(v=>v!=null).ToDictionary(v=>v.Id);
   var chunkById=(w.Chunks??new LayoutChunk[0]).Where(c=>c!=null).ToDictionary(c=>c.Id);
   var chunkByGrid=new Dictionary<string,LayoutChunk>();
   foreach(var c in w.Chunks)if(c!=null)chunkByGrid[GridKey(c.X,c.Y)]=c;
   var loggingItems=catalog.Values.Where(v=>v.Unlocked&&v.Function==1).OrderBy(v=>v.Id).ToArray();
   var miningItems=catalog.Values.Where(v=>v.Unlocked&&v.Function==2).OrderBy(v=>v.Id).ToArray();
   var farmingItems=catalog.Values.Where(v=>v.Unlocked&&v.Function==3).OrderBy(v=>v.Id).ToArray();
   if(loggingItems.Length==0&&miningItems.Length==0&&farmingItems.Length==0)
    throw new InvalidOperationException("当前尚无可用的农田、伐木场或矿场设施。");
   var targetIds=new HashSet<int>(loggingItems.Concat(miningItems).Concat(farmingItems).Select(v=>v.Id));
   int loggingTarget=loggingItems.Sum(ResourceCap);
   int miningTarget=miningItems.Sum(ResourceCap);
   int farmingTarget=farmingItems.Sum(ResourceCap);
   // Build interleaved large-building slot list (round-robin logging/mining, largest footprint first within each round).
   var largeItems=loggingItems.Concat(miningItems).OrderByDescending(v=>v.HasFootprint?v.Cells.Length:100).ThenBy(v=>v.Function).ThenBy(v=>v.Id).ToArray();
   var largeSlots=new List<LayoutItem>();
   var remCap=largeItems.ToDictionary(v=>v.Id,ResourceCap);
   while(true)
   {
    bool added=false;
    for(int i=0;i<largeItems.Length;i++)
    {
     var it=largeItems[i];
     if(remCap[it.Id]>0){largeSlots.Add(it);remCap[it.Id]--;added=true;}
    }
    if(!added)break;
   }
   // Classify existing non-target objects into fixed hard obstacles vs optional soft obstacles.
   var protectedMap=new Dictionary<string,string>(StringComparer.Ordinal);
   if(w.Protected!=null)foreach(var p in w.Protected)if(p!=null&&!string.IsNullOrEmpty(p.Key))protectedMap[p.Key]=p.Reason??"";
   var placedCounts=new Dictionary<int,int>();
   foreach(var o in w.Objects??new LayoutEntry[0]){int c;placedCounts.TryGetValue(o.ObjectId,out c);placedCounts[o.ObjectId]=c+1;}
   var hardBoard=new Dictionary<long,List<LayoutItem>>();
   var softBoard=new Dictionary<long,List<LayoutItem>>();
   bool hasRemovableBlockers=false;
   var existingExactKeys=new HashSet<string>(StringComparer.Ordinal);
   var existingFarmCells=new HashSet<long>();
   foreach(var o in w.Objects??new LayoutEntry[0])
   {
    if(o==null)continue;
    existingExactKeys.Add(o.Key);
    if(targetIds.Contains(o.ObjectId))
    {
     LayoutItem ti;LayoutChunk tch;
     if(catalog.TryGetValue(o.ObjectId,out ti)&&ti.Function==3&&chunkById.TryGetValue(o.ChunkId,out tch))
      existingFarmCells.Add(PackCell(tch.X*10+o.X,tch.Y*10+o.Y));
     continue;
    }
    LayoutItem item;catalog.TryGetValue(o.ObjectId,out item);
    bool known=item!=null;
    if(item==null)item=new LayoutItem{Id=o.ObjectId,Name="设施 "+o.ObjectId,Layer=3,OverlapLayers=new[]{2},RotationKind=LayoutRotationKind.FourWay,Cells=new[]{new LayoutCellOffset{X=0,Y=0,Water=false}}};
    List<WorldCell> cells;string fc;int fch,fx,fy;
    if(!ResolvePlacementCells(chunkById,chunkByGrid,item,o,out cells,out fc,out fch,out fx,out fy))
    {
     cells=new List<WorldCell>();
     LayoutChunk ch;
     if(chunkById.TryGetValue(o.ChunkId,out ch))cells.Add(new WorldCell{WorldX=ch.X*10+o.X,WorldY=ch.Y*10+o.Y});
    }
    var keys=cells.Select(c=>PackCell(c.WorldX,c.WorldY)).ToArray();
    bool canRemove=known&&!protectedMap.ContainsKey(o.Key)&&item.Function!=101&&item.Function!=102
     &&(item.MinCount<=0||placedCounts[o.ObjectId]>item.MinCount);
    if(canRemove)hasRemovableBlockers=true;
    if(clearMode!=LayoutClearMode.KeepOthers&&canRemove)
    {
     placedCounts[o.ObjectId]--;
     AddItemToBoard(softBoard,item,keys);
    }
    else
     AddItemToBoard(hardBoard,item,keys);
   }
   // Compute unlocked ground cells, 4-connected landmasses, anchor point, and primary reachable landmass.
   var unlockedGround=new HashSet<long>();
   for(int c=0;c<unlockedChunks.Length;c++)
   {
    var ch=unlockedChunks[c];int bx=ch.X*10,by=ch.Y*10;
    for(int y=0;y<10;y++)for(int x=0;x<10;x++)if(TerrainAt(ch,x,y)=='G')unlockedGround.Add(PackCell(bx+x,by+y));
   }
   var compByCell=new Dictionary<long,int>();
   var compSizes=new Dictionary<int,int>();
   int nextComp=1;
   var bfs=new Queue<long>();
   foreach(var cell in unlockedGround)
   {
    if(compByCell.ContainsKey(cell))continue;
    int cid=nextComp++,size=0;
    compByCell[cell]=cid;bfs.Enqueue(cell);
    while(bfs.Count>0)
    {
     long cur=bfs.Dequeue();size++;
     int wx,wy;UnpackCell(cur,out wx,out wy);
     for(int d=0;d<4;d++)
     {
      long nk=PackCell(wx+(d==0?1:d==1?-1:0),wy+(d==2?1:d==3?-1:0));
      if(unlockedGround.Contains(nk)&&!compByCell.ContainsKey(nk)){compByCell[nk]=cid;bfs.Enqueue(nk);}
     }
    }
    compSizes[cid]=size;
   }
   int anchorWx=0,anchorWy=0;bool hasAnchor=false;
   foreach(var o in w.Objects??new LayoutEntry[0])
   {
    LayoutItem it;LayoutChunk ch;
    if(o!=null&&catalog.TryGetValue(o.ObjectId,out it)&&it.Function==201&&chunkById.TryGetValue(o.ChunkId,out ch))
    {anchorWx=ch.X*10+o.X;anchorWy=ch.Y*10+o.Y;hasAnchor=true;break;}
   }
   if(!hasAnchor)
   {
    long sx=0,sy=0;int sc=0;
    foreach(var o in w.Objects??new LayoutEntry[0])
    {
     LayoutChunk ch;
     if(o!=null&&targetIds.Contains(o.ObjectId)&&chunkById.TryGetValue(o.ChunkId,out ch)){sx+=ch.X*10+o.X;sy+=ch.Y*10+o.Y;sc++;}
    }
    if(sc>0){anchorWx=(int)(sx/sc);anchorWy=(int)(sy/sc);hasAnchor=true;}
   }
   int largestComp=compSizes.Count>0?compSizes.OrderByDescending(kv=>kv.Value).First().Key:0;
   if(!hasAnchor&&unlockedGround.Count>0)
   {
    long sx=0,sy=0;int sc=0;
    foreach(var kv in compByCell)if(kv.Value==largestComp){int wx,wy;UnpackCell(kv.Key,out wx,out wy);sx+=wx;sy+=wy;sc++;}
    if(sc>0){anchorWx=(int)(sx/sc);anchorWy=(int)(sy/sc);hasAnchor=true;}
   }
   int primaryComp=largestComp;
   if(hasAnchor&&unlockedGround.Count>0)
   {
    int bestD=int.MaxValue;
    foreach(var cell in unlockedGround)
    {
     int wx,wy;UnpackCell(cell,out wx,out wy);
     int d=Math.Abs(wx-anchorWx)+Math.Abs(wy-anchorWy);
     if(d<bestD){bestD=d;primaryComp=compByCell[cell];}
    }
   }
   var primaryGround=new HashSet<long>();
   foreach(var kv in compByCell)if(kv.Value==primaryComp)primaryGround.Add(kv.Key);
   // Precompute variants per large building item (fallback 10x10 -> 7x7 if unprobed large item cannot fit 10x10).
   var variantsByObject=new Dictionary<int,PresetVariant[]>();
   for(int i=0;i<largeItems.Length;i++)
   {
    var it=largeItems[i];
    var v=BuildPresetVariants(it,false);
    if(!it.HasFootprint&&FindBestLargePlacement(it,v,unlockedChunks,chunkByGrid,hardBoard,softBoard,new Dictionary<long,List<LayoutItem>>(),unlockedGround,primaryGround,existingExactKeys,farmingItems.FirstOrDefault(),farmingTarget,anchorWx,anchorWy)==null)
     v=BuildPresetVariants(it,true);
    variantsByObject[it.Id]=v;
   }
   var farmSample=farmingItems.FirstOrDefault();
   PresetCandidatePlan BuildStrategy(bool keepExistingLarge,bool tightPack)
   {
    var plan=new PresetCandidatePlan();
    var placedBoard=new Dictionary<long,List<LayoutItem>>();
    var remainingLarge=new List<LayoutItem>(largeSlots);
    int sumWx=anchorWx,sumWy=anchorWy,weight=hasAnchor?1:0;
    if(keepExistingLarge)
    {
     var keptCount=new Dictionary<int,int>();
     foreach(var o in w.Objects??new LayoutEntry[0])
     {
      LayoutItem it;LayoutChunk ch;
      if(o==null||!catalog.TryGetValue(o.ObjectId,out it)||!(it.Function==1||it.Function==2)||!it.Unlocked)continue;
      int cap=ResourceCap(it);int curKept;keptCount.TryGetValue(it.Id,out curKept);
      if(curKept>=cap||!chunkById.TryGetValue(o.ChunkId,out ch)||!ch.Unlocked)continue;
      if(it.HasFootprint&&!IsRotationAllowed(it.RotationKind,o.Rotate))continue;
      PresetVariant matchedVar=it.HasFootprint
       ?new PresetVariant{Rotate=o.Rotate,Offsets=TransformCells(it,o.Rotate)}
       :variantsByObject[it.Id][0];
      var kept=TryBuildCandidate(it,ch,o.X,o.Y,matchedVar,chunkByGrid,hardBoard,softBoard,placedBoard,primaryGround,existingExactKeys);
      if(kept==null||kept.SoftHits>0)continue;
      kept.Entry.Rotate=o.Rotate;
      AddItemToBoard(placedBoard,it,kept.CellKeys);
      plan.Large.Add(kept);
      keptCount[it.Id]=curKept+1;
      sumWx+=kept.CenterWx;sumWy+=kept.CenterWy;weight++;
      int slotIdx=remainingLarge.FindIndex(s=>s.Id==it.Id);
      if(slotIdx>=0)remainingLarge.RemoveAt(slotIdx);
     }
    }
    for(int i=0;i<remainingLarge.Count;i++)
    {
     var it=remainingLarge[i];
     int rwx=weight>0?sumWx/weight:anchorWx,rwy=weight>0?sumWy/weight:anchorWy;
     var best=FindBestLargePlacement(it,variantsByObject[it.Id],unlockedChunks,chunkByGrid,hardBoard,softBoard,placedBoard,unlockedGround,primaryGround,existingExactKeys,farmSample,farmingTarget,rwx,rwy,tightPack);
     if(best==null)continue;
     AddItemToBoard(placedBoard,it,best.CellKeys);
     plan.Large.Add(best);
     sumWx+=best.CenterWx;sumWy+=best.CenterWy;weight++;
    }
    if(!keepExistingLarge&&plan.Large.Count<largeSlots.Count&&largeSlots.Count>0)
    {
     var candsByObj=new Dictionary<int,List<PresetPlacement>>();
     for(int i=0;i<largeItems.Length;i++)
     {
      var it=largeItems[i];
      candsByObj[it.Id]=BuildCompactCandidates(it,variantsByObject[it.Id],unlockedChunks,chunkByGrid,hardBoard,softBoard,unlockedGround,primaryGround,existingExactKeys,anchorWx,anchorWy);
     }
     var btBoard=new Dictionary<long,List<LayoutItem>>();
     var bt=BacktrackLargeSlots(largeSlots,candsByObj,btBoard);
     if(bt.Count>plan.Large.Count)
     {
      plan.Large=bt;
      placedBoard.Clear();
      sumWx=anchorWx;sumWy=anchorWy;weight=hasAnchor?1:0;
      for(int i=0;i<bt.Count;i++){AddItemToBoard(placedBoard,bt[i].Item,bt[i].CellKeys);sumWx+=bt[i].CenterWx;sumWy+=bt[i].CenterWy;weight++;}
     }
    }
    int clusterWx=weight>0?sumWx/weight:anchorWx,clusterWy=weight>0?sumWy/weight:anchorWy;
    for(int i=0;i<farmingItems.Length;i++)
    {
     var farm=farmingItems[i];
     int cap=Math.Min(ResourceCap(farm),Math.Max(0,2000-plan.Large.Count-plan.Farms.Count));
     if(cap<=0)break;
     if(IsSingleGroundFarm(farm))
      plan.FarmComponents+=PlaceContiguousFarms(farm,cap,unlockedChunks,chunkByGrid,hardBoard,softBoard,placedBoard,primaryGround,existingFarmCells,clusterWx,clusterWy,plan.Farms);
     else
     {
      var farmVars=BuildPresetVariants(farm,false);
      for(int k=0;k<cap;k++)
      {
       var best=FindBestLargePlacement(farm,farmVars,unlockedChunks,chunkByGrid,hardBoard,softBoard,placedBoard,unlockedGround,primaryGround,existingExactKeys,null,0,clusterWx,clusterWy,tightPack);
       if(best==null)break;
       AddItemToBoard(placedBoard,farm,best.CellKeys);
       plan.Farms.Add(best.Entry);
      }
      if(plan.Farms.Count>0)plan.FarmComponents=Math.Max(1,plan.FarmComponents);
     }
    }
    plan.LoggingPlaced=plan.Large.Count(p=>p.Item.Function==1);
    plan.MiningPlaced=plan.Large.Count(p=>p.Item.Function==2);
    plan.FarmingPlaced=plan.Farms.Count;
    var ordered=plan.Large.OrderBy(p=>p.Item.Function).ThenBy(p=>p.Entry.ChunkId).ThenBy(p=>p.Entry.Y).ThenBy(p=>p.Entry.X).Select(p=>p.Entry)
     .Concat(plan.Farms.OrderBy(e=>e.ChunkId).ThenBy(e=>e.Y).ThenBy(e=>e.X))
     .ToArray();
    if(ordered.Length>0)
    {
     plan.Document=new LayoutDocument{Schema=1,Name="极简资源布局",WorldId=w.WorldId,Objects=ordered};
     try{plan.Quote=Plan(w,plan.Document,clearMode);}catch{plan.Quote=null;}
    }
    return plan;
   }
   var candidates=new[]{BuildStrategy(true,false),BuildStrategy(false,false),BuildStrategy(false,true)}.Where(p=>p.Document!=null).ToList();
   if(candidates.Count==0)
    throw new InvalidOperationException("当前已解锁空地不足，未能摆下任何农田、伐木场或矿场；可切换「多余设施处理」腾出空间后再试。");
   PresetCandidatePlan winner=candidates[0];
   for(int i=1;i<candidates.Count;i++)
   {
    var a=winner;var b=candidates[i];
    bool aValid=a.Quote!=null&&a.Quote.Issues.Length==0;
    bool bValid=b.Quote!=null&&b.Quote.Issues.Length==0;
    if(bValid!=aValid){if(bValid)winner=b;continue;}
    int aCats=(a.LoggingPlaced>0?1:0)+(a.MiningPlaced>0?1:0)+(a.FarmingPlaced>0?1:0);
    int bCats=(b.LoggingPlaced>0?1:0)+(b.MiningPlaced>0?1:0)+(b.FarmingPlaced>0?1:0);
    if(bCats!=aCats){if(bCats>aCats)winner=b;continue;}
    int aLarge=a.LoggingPlaced+a.MiningPlaced,bLarge=b.LoggingPlaced+b.MiningPlaced;
    if(bLarge!=aLarge){if(bLarge>aLarge)winner=b;continue;}
    if(b.FarmingPlaced!=a.FarmingPlaced){if(b.FarmingPlaced>a.FarmingPlaced)winner=b;continue;}
    if(b.FarmComponents!=a.FarmComponents){if(b.FarmComponents<a.FarmComponents)winner=b;continue;}
    int aRem=a.Quote==null?int.MaxValue:a.Quote.Removals.Length,bRem=b.Quote==null?int.MaxValue:b.Quote.Removals.Length;
    if(bRem!=aRem){if(bRem<aRem)winner=b;continue;}
    int aMoves=a.Quote==null?int.MaxValue:a.Quote.Moved+a.Quote.TemporaryMoves*3;
    int bMoves=b.Quote==null?int.MaxValue:b.Quote.Moved+b.Quote.TemporaryMoves*3;
    if(bMoves<aMoves)winner=b;
   }
   return new LayoutPresetResult
   {
    Document=winner.Document,
    LoggingPlaced=winner.LoggingPlaced,
    LoggingTarget=loggingTarget,
    MiningPlaced=winner.MiningPlaced,
    MiningTarget=miningTarget,
    FarmingPlaced=winner.FarmingPlaced,
    FarmingTarget=farmingTarget,
    FarmComponents=winner.FarmComponents,
    HasRemovableBlockers=clearMode==LayoutClearMode.KeepOthers&&hasRemovableBlockers
   };
  }
 }
}
