#nullable disable
using System;
using System.Collections.Generic;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
namespace BD2Territory
{
 public static class LayoutClearMode
 {
  public const int KeepOthers=0;
  public const int ClearBlocking=1;
  public const int ClearAllExtra=2;
 }
 public static class LayoutRotationKind
 {
  public const int Unknown=0;
  public const int NoRotation=1;
  public const int Flip=2;
  public const int FourWay=3;
  public const int FourWayEach=4;
 }
 public sealed class LayoutEntry
 {
  public int ObjectId{get;set;}public int ChunkId{get;set;}public int X{get;set;}public int Y{get;set;}public int Rotate{get;set;}=1;
  public string Key=>ChunkId+":"+ObjectId+":"+X+":"+Y+":"+Rotate;
  public string PositionKey=>ChunkId+":"+ObjectId+":"+X+":"+Y;
 }
 public sealed class LayoutDocument
 {
  public int Schema{get;set;}=1;public string Name{get;set;}="领地布局";public int WorldId{get;set;}
  public LayoutEntry[] Objects{get;set;}=new LayoutEntry[0];
 }
 public sealed class LayoutCost
 {
  public int Type{get;set;}public int Id{get;set;}public string Name{get;set;}="";public long Count{get;set;}public long Owned{get;set;}
  public string Key=>Type+":"+Id;public long Missing=>Math.Max(0,Count-Owned);
 }
 public sealed class LayoutCellOffset
 {
  public int X{get;set;}public int Y{get;set;}public bool Water{get;set;}
 }
 public sealed class LayoutFootprint
 {
  public int ObjectId{get;set;}public int RotationKind{get;set;}
  public LayoutCellOffset[] Cells{get;set;}=new LayoutCellOffset[0];
  public bool Valid=>RotationKind>0&&Cells!=null&&Cells.Length>0;
 }
 public sealed class LayoutItem
 {
  public int Id{get;set;}public string Name{get;set;}="";public int ObjectType{get;set;}public int Function{get;set;}public int Layer{get;set;}public int[] OverlapLayers{get;set;}=new int[0];
  public int MinCount{get;set;}public int MaxCount{get;set;}public int LayerLimit{get;set;}public bool Unlocked{get;set;}public long TotalOwned{get;set;}
  public LayoutCost[] Costs{get;set;}=new LayoutCost[0];public LayoutCost[] CraftCosts{get;set;}=new LayoutCost[0];
  public int RotationKind{get;set;}public LayoutCellOffset[] Cells{get;set;}=new LayoutCellOffset[0];
  public bool HasFootprint=>RotationKind>0&&Cells!=null&&Cells.Length>0;
 }
 public sealed class LayoutChunk
 {
  public int Id{get;set;}public int X{get;set;}public int Y{get;set;}public bool Unlocked{get;set;}=true;public string Terrain{get;set;}="";
  public string Label=>""+Id+"（"+X+", "+Y+"）";
 }
 public sealed class LayoutProtected
 {
  public string Key{get;set;}="";public string Reason{get;set;}="";
 }
 public sealed class LayoutWorldType
 {
  public int Id{get;set;}public string Name{get;set;}="";
 }
 public static class LayoutWorldTypes
 {
  public static string FallbackName(int worldId)
  {
   switch(worldId)
   {
    case 1:return "平原地形";
    case 2:return "河流地形I";
    case 3:return "河流地形II";
    case 4:return "海岸地形";
    case 5:return "海滩地形 I";
    case 6:return "海滩地形 II";
    default:return "";
   }
  }
  public static string ResolveName(LayoutWorld w,int worldId)
  {
   if(w!=null&&w.WorldTypes!=null)
   {
    for(int i=0;i<w.WorldTypes.Length;i++)
    {
     var t=w.WorldTypes[i];
     if(t!=null&&t.Id==worldId&&!string.IsNullOrEmpty(t.Name))return t.Name;
    }
   }
   return FallbackName(worldId);
  }
  public static string Format(LayoutWorld w,int worldId)
  {
   if(worldId<=0)return "未知类型";
   string name=ResolveName(w,worldId);
   return string.IsNullOrEmpty(name)?"类型 #"+worldId:name+" (#"+worldId+")";
  }
 }
 public sealed class LayoutWorld
 {
  public string Runtime{get;set;}=TerritoryIdentity.RuntimeName;public int ProcessId{get;set;}public long CapturedUtcTicks{get;set;}
  public string Account{get;set;}="";public int WorldId{get;set;}public int MapYaw{get;set;}
  public int CraftingSlotsUsed{get;set;}public int CraftingSlotLimit{get;set;}=100;
  public LayoutWorldType[] WorldTypes{get;set;}=new LayoutWorldType[0];
  public LayoutChunk[] Chunks{get;set;}=new LayoutChunk[0];
  public LayoutItem[] Catalog{get;set;}=new LayoutItem[0];
  public LayoutEntry[] Objects{get;set;}=new LayoutEntry[0];
  public LayoutProtected[] Protected{get;set;}=new LayoutProtected[0];
 }
 public sealed class LayoutCraftItem
 {
  public int ObjectId{get;set;}public string Name{get;set;}="";
  public int Missing{get;set;}public int Craftable{get;set;}
  public string BlockedReason{get;set;}="";
 }
 public sealed class LayoutStep
 {
  public string Kind{get;set;}="";public int ObjectId{get;set;}public LayoutEntry Source{get;set;}public LayoutEntry Target{get;set;}
 }
 public sealed class LayoutIssue
 {
  public string Code{get;set;}="";public int ChunkId{get;set;}public int X{get;set;}public int Y{get;set;}
  public LayoutEntry Entry{get;set;}public LayoutEntry Blocker{get;set;}public string Message{get;set;}="";
 }
 public sealed class LayoutQuote
 {
  public string Signature{get;set;}="";public int ClearMode{get;set;}public bool FootprintsComplete{get;set;}
  public int Existing{get;set;}public LayoutEntry[] Missing{get;set;}=new LayoutEntry[0];public LayoutEntry[] Sources{get;set;}=new LayoutEntry[0];
  public LayoutEntry[] Removals{get;set;}=new LayoutEntry[0];
  public LayoutStep[] Steps{get;set;}=new LayoutStep[0];
  public LayoutIssue[] Issues{get;set;}=new LayoutIssue[0];
  public int Moved=>Sources.Count(v=>v!=null);
  public int Purchased=>Missing.Length-Moved;
  public int TemporaryMoves{get;set;}public int BlockedByExisting{get;set;}public int ProtectedExisting{get;set;}
  public LayoutCost[] Costs{get;set;}=new LayoutCost[0];
  public LayoutCraftItem[] CraftPlan{get;set;}=new LayoutCraftItem[0];
  public LayoutCost[] CraftMaterials{get;set;}=new LayoutCost[0];
  public LayoutCost[] TotalMaterialDemand{get;set;}=new LayoutCost[0];
  public int CraftMissingTotal=>CraftPlan==null?0:CraftPlan.Sum(v=>v.Missing);
  public int CraftableTotal=>CraftPlan==null?0:CraftPlan.Sum(v=>v.Craftable);
 }
 public sealed class LayoutRequest
 {
  public string Token{get;set;}="";public string Account{get;set;}="";public string Operation{get;set;}="preview";
  public int ClearMode{get;set;}
  public string QuoteSignature{get;set;}="";public LayoutDocument Document{get;set;}
 }
 public sealed class LayoutStatus
 {
  public string Token{get;set;}="";public string State{get;set;}="idle";public string Message{get;set;}="";public int Done{get;set;}public int Total{get;set;}
  public LayoutQuote Quote{get;set;}public LayoutFootprint[] Footprints{get;set;}=new LayoutFootprint[0];public long CapturedUtcTicks{get;set;}
 }
 public sealed class LayoutIntent
 {
  public string Account{get;set;}="";public int WorldId{get;set;}public string Kind{get;set;}="place";public LayoutEntry Source{get;set;}public LayoutEntry Entry{get;set;}public int ObjectId{get;set;}public int Count{get;set;}public long BeforeOwned{get;set;}public string Token{get;set;}="";
 }
 public sealed class LayoutPresetResult
 {
  public LayoutDocument Document{get;set;}
  public int LoggingPlaced{get;set;}public int LoggingTarget{get;set;}
  public int MiningPlaced{get;set;}public int MiningTarget{get;set;}
  public int FarmingPlaced{get;set;}public int FarmingTarget{get;set;}
  public int FarmComponents{get;set;}
  public bool HasRemovableBlockers{get;set;}
  public bool IsFull=>LoggingPlaced>=LoggingTarget&&MiningPlaced>=MiningTarget&&FarmingPlaced>=FarmingTarget;
 }
 public static class LayoutPlanner
 {
  public static void Validate(LayoutDocument d)
  {
   if(d==null||d.Schema!=1||d.WorldId<=0||d.Objects==null||d.Objects.Length==0||d.Objects.Length>2000||d.Name==null||d.Name.Length>160)throw new InvalidOperationException("布局文件无效：需要 1–2000 个设施和有效领地类型。");
   if(d.Objects.Any(v=>v==null||v.ObjectId<=0||v.ChunkId<0||v.X<0||v.X>=10||v.Y<0||v.Y>=10||v.Rotate<1||v.Rotate>4))throw new InvalidOperationException("布局坐标或朝向无效（朝向编号应为 1–4）。");
   if(d.Objects.Select(v=>v.Key).Distinct().Count()!=d.Objects.Length)throw new InvalidOperationException("布局含重复设施。");
  }
  public static LayoutQuote Quote(LayoutWorld w,LayoutDocument d,int clearMode=LayoutClearMode.KeepOthers)
  {
   Validate(d);
   if(clearMode<LayoutClearMode.KeepOthers||clearMode>LayoutClearMode.ClearAllExtra)clearMode=LayoutClearMode.KeepOthers;
   if(w==null||string.IsNullOrEmpty(w.Account))throw new InvalidOperationException("请先连接游戏并进入自己的领地，等待实时区域信息。");
   if(w.WorldId!=d.WorldId)throw new InvalidOperationException("布局的领地类型与当前账号不一致：导入布局为 "+LayoutWorldTypes.Format(w,d.WorldId)+"，当前账号为 "+LayoutWorldTypes.Format(w,w.WorldId));
   var catalog=w.Catalog.ToDictionary(v=>v.Id);
   var chunkById=w.Chunks.ToDictionary(v=>v.Id);
   var current=new HashSet<string>(w.Objects.Select(v=>v.Key));
   foreach(var e in d.Objects)
   {
    if(!catalog.TryGetValue(e.ObjectId,out var item))throw new InvalidOperationException("布局包含不支持自动建造的设施："+e.ObjectId);
    if(!chunkById.TryGetValue(e.ChunkId,out var chunk)||!chunk.Unlocked)throw new InvalidOperationException("区域尚未解锁："+e.ChunkId);
    if(!current.Contains(e.Key)&&!item.Unlocked)throw new InvalidOperationException(item.Name+" 尚未解锁。");
   }
   return LayoutSimulator.Plan(w,d,clearMode);
  }
  public static LayoutPresetResult MinimalResourcePreset(LayoutWorld w,int clearMode=LayoutClearMode.KeepOthers)
  {
   return LayoutSimulator.BuildMinimalResourcePreset(w,clearMode);
  }
  public static LayoutDocument Template(LayoutWorld w,int chunkId,int function)
  {
   var item=w.Catalog.Where(v=>v.Function==function&&v.Unlocked).OrderBy(v=>v.Id).FirstOrDefault();if(item==null)throw new InvalidOperationException("当前尚无可用的此类设施。");
   var list=new List<LayoutEntry>();
   if(function==3){for(int y=0;y<10;y++)for(int x=0;x<10;x++)list.Add(new LayoutEntry{ObjectId=item.Id,ChunkId=chunkId,X=x,Y=y,Rotate=1});}
   else list.Add(new LayoutEntry{ObjectId=item.Id,ChunkId=chunkId,X=5,Y=5,Rotate=1});
   return new LayoutDocument{WorldId=w.WorldId,Name=function==3?"百格连片农田":function==2?"矿场区域":"林场区域",Objects=list.ToArray()};
  }
  public static string ComputeSignature(LayoutWorld w,LayoutDocument d,int clearMode,LayoutCost[] costs,LayoutEntry[] removals,LayoutStep[] steps,LayoutCraftItem[] craftPlan=null)
  {
   string craftPart=craftPlan==null||craftPlan.Length==0?"":"/c="+string.Join(";",craftPlan.Select(v=>v.ObjectId+":"+v.Missing+":"+v.Craftable));
   string identity=w.Account+"/"+w.WorldId+"/m="+clearMode+"/"
    +string.Join(";",d.Objects.Select(v=>v.Key))+"/"
    +string.Join(";",w.Objects.Select(v=>v.Key).OrderBy(v=>v,StringComparer.Ordinal))+"/"
    +string.Join(";",costs.Select(v=>v.Key+"="+v.Count))+"/"
    +string.Join(";",removals.Select(v=>v.Key).OrderBy(v=>v,StringComparer.Ordinal))+"/"
    +string.Join(";",steps.Select(s=>s.Kind+":"+(s.Source==null?"":s.Source.Key)+"->"+(s.Target==null?"":s.Target.Key)))
    +craftPart;
   using(var sha=SHA256.Create())return BitConverter.ToString(sha.ComputeHash(Encoding.UTF8.GetBytes(identity))).Replace("-","");
  }
 }
}
