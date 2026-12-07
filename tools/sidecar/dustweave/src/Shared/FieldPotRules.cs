using System;
namespace BD2Daily {
 // Raw catalogue discrepancies from the 2026-11-18 route validation. The second
 // chapter-14 scene aliases 33006, so exclude its physical position as well.
 public static class FieldPotRules {
  // The moving lasers and patrols make this optional pot detour unreliable.
  // This policy excludes pots only; ordinary collection keeps its own scope.
  public static bool SkippedMap(long pack,long map) { return pack==1003&&map==10034; }
  public static bool Excluded(long pack,long map,long id) {
   return SkippedMap(pack,map) || pack==9&&id==32011 || pack==14&&(id==34006||map==144&&id==33006)
    || pack==1004&&id>=32010&&id<=32013;
  }
  public static int ApproachSide(long pack,long map,long id,int attempt) {
   if(attempt<0||attempt>2)throw new ArgumentOutOfRangeException("attempt");
   int first=pack==1006&&map==10064&&id==34007?1:0;
   return attempt==0?first:1+(attempt-1)*4+(first==1?4:0);
  }
  public static bool ValidStart(int instance,long[] items) {
   return instance!=0&&items!=null&&items.Length==4&&items[0]>0&&items[0]<=int.MaxValue
    &&items[1]>0&&items[1]<=int.MaxValue&&items[2]>0&&items[2]<=int.MaxValue&&items[3]>=0&&items[3]<=16
    &&!Excluded(items[0],items[1],items[2]);
  }
 }
}
