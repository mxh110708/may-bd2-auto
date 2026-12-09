#nullable disable
using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Text;
namespace BD2Daily.Live {
 // Bounded, complete scalar projection. No silent truncation and no business calls.
 internal static class ObservationProjection {
  internal static object Resolve(object value,string path,Func<object,string,object> member){
   if(path=="$self")return value;
   foreach(var part in path.Split('.')){if(value==null)throw new InvalidOperationException("Null observation: "+path);value=member(value,part);}return value;
  }
  static object ResolveParts(object value,string path,string[] parts,Func<object,string,object> member){
   for(int i=0;i<parts.Length;i++){if(value==null)throw new InvalidOperationException("Null observation: "+path);value=member(value,parts[i]);}
   return value;
  }
  internal static string Capture(object root,string path,string[] fields,int limit,Func<object,string,object> member,Func<object,string> scalar){
   if(limit<1||limit>10000)throw new InvalidOperationException("Projection limit must be 1..10000");
   if(fields==null||fields.Length==0||fields.Length>32)throw new InvalidOperationException("Invalid projection fields");
   for(int i=0;i<fields.Length;i++)for(int j=i+1;j<fields.Length;j++)if(fields[i]==fields[j])throw new InvalidOperationException("Invalid projection fields");
   var collection=Resolve(root,path,member) as IEnumerable;
   if(collection==null||collection is string)throw new InvalidOperationException("Expected observed collection");
   var keys=new string[fields.Length];
   var parts=new string[fields.Length][];
   for(int i=0;i<fields.Length;i++){
    keys[i]=scalar(fields[i])+":";
    parts[i]=fields[i]=="$self"?new string[0]:fields[i].Split('.');
   }
   var coll=collection as ICollection;
   var sb=new StringBuilder(coll!=null&&coll.Count>0?Math.Min(coll.Count,limit)*Math.Max(16,fields.Length*20):256);
   sb.Append('[');
   int count=0;
   foreach(var item in collection){
    if(count==limit)throw new InvalidOperationException("Observed collection exceeds projection limit; no partial result");
    if(item==null)throw new InvalidOperationException("Null observation row");
    if(count>0)sb.Append(',');
    sb.Append('{');
    for(int i=0;i<fields.Length;i++){
     if(i>0)sb.Append(',');
     sb.Append(keys[i]);
     sb.Append(scalar(ResolveParts(item,fields[i],parts[i],member)));
    }
    sb.Append('}');
    count++;
   }
   sb.Append(']');
   return sb.ToString();
  }
  static readonly byte[] FrameNullNeedle=Encoding.UTF8.GetBytes("\"Frame\":null");
  internal static byte[] SpliceFrame(byte[] stateBytes,byte[] frameBytes){
   if(stateBytes==null||frameBytes==null)return null;
   int depth=0;bool inString=false,escaped=false;int n=stateBytes.Length,needleLen=FrameNullNeedle.Length;
   for(int i=0;i<n;i++){
    byte b=stateBytes[i];
    if(inString){
     if(escaped){escaped=false;continue;}
     if(b==(byte)'\\'){escaped=true;continue;}
     if(b==(byte)'"')inString=false;
     continue;
    }
    if(b==(byte)'"'){
     if(depth==1&&i+needleLen<n){
      byte after=stateBytes[i+needleLen];
      if(after==(byte)','||after==(byte)'}'){
       bool match=true;
       for(int k=0;k<needleLen;k++)if(stateBytes[i+k]!=FrameNullNeedle[k]){match=false;break;}
       if(match){
        int prefixLen=i+8; // up to and including `"Frame":`
        int suffixStart=i+needleLen;
        int suffixLen=n-suffixStart;
        var merged=new byte[prefixLen+frameBytes.Length+suffixLen];
        Buffer.BlockCopy(stateBytes,0,merged,0,prefixLen);
        Buffer.BlockCopy(frameBytes,0,merged,prefixLen,frameBytes.Length);
        Buffer.BlockCopy(stateBytes,suffixStart,merged,prefixLen+frameBytes.Length,suffixLen);
        return merged;
       }
      }
     }
     inString=true;continue;
    }
    if(b==(byte)'{'||b==(byte)'[')depth++;
    else if(b==(byte)'}'||b==(byte)']')depth--;
   }
   return null;
  }
 }
}
