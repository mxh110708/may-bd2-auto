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
   if(fields==null||fields.Length==0||fields.Length>32||fields.Distinct().Count()!=fields.Length)throw new InvalidOperationException("Invalid projection fields");
   var collection=Resolve(root,path,member) as IEnumerable;
   if(collection==null||collection is string)throw new InvalidOperationException("Expected observed collection");
   var keys=new string[fields.Length];
   var parts=new string[fields.Length][];
   for(int i=0;i<fields.Length;i++){
    keys[i]=scalar(fields[i])+":";
    parts[i]=fields[i]=="$self"?new string[0]:fields[i].Split('.');
   }
   var sb=new StringBuilder(256);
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
 }
}
