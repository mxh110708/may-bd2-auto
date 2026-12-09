using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Reflection;

namespace BD2Daily.Live {
 // Cache only immutable CLR metadata, never a Unity object, getter result or
 // account value. Type identity includes its assembly; renamed client aliases
 // must be resolved before lookup. Getters still run on every observation.
 internal sealed class ObservationMetadata {
  const BindingFlags InstanceFlags=BindingFlags.Public|BindingFlags.NonPublic|BindingFlags.Instance;
  readonly Type fieldStop;
  readonly ConcurrentDictionary<Type,FieldInfo[]> hierarchy=new ConcurrentDictionary<Type,FieldInfo[]>();
  readonly ConcurrentDictionary<Type,FieldInfo[]> instanceFields=new ConcurrentDictionary<Type,FieldInfo[]>();
  readonly ConcurrentDictionary<Type,FieldInfo> popupFields=new ConcurrentDictionary<Type,FieldInfo>();
  readonly ConcurrentDictionary<Type,FieldInfo[]> linkFields=new ConcurrentDictionary<Type,FieldInfo[]>();
  readonly ConcurrentDictionary<Type,FieldInfo[]> goFields=new ConcurrentDictionary<Type,FieldInfo[]>();
  readonly ConcurrentDictionary<Type,Members> types=new ConcurrentDictionary<Type,Members>();
  internal ObservationMetadata(Type fieldStop=null){this.fieldStop=fieldStop;}
  internal FieldInfo[] Fields(Type type){FieldInfo[] fields;return hierarchy.TryGetValue(type,out fields)?fields:hierarchy.GetOrAdd(type,CollectFields);}
  FieldInfo[] CollectFields(Type type){
   var result=new List<FieldInfo>();
   for(var t=type;t!=null&&t!=fieldStop;t=t.BaseType)
    result.AddRange(t.GetFields(InstanceFlags|BindingFlags.DeclaredOnly));
   return result.ToArray();
  }
  internal FieldInfo PopupField(Type type){
   FieldInfo field;
   if(popupFields.TryGetValue(type,out field))return field;
   var all=Fields(type);
   for(int i=0;i<all.Length;i++)if(all[i].Name=="_isPopupUI"){field=all[i];break;}
   popupFields.TryAdd(type,field);
   return field;
  }
  internal FieldInfo[] LinkFields(Type type,Assembly uiAssembly,Type gameObjectType,Type componentType,Type unityObjectType){
   FieldInfo[] fields;
   if(linkFields.TryGetValue(type,out fields))return fields;
   var all=Fields(type);
   var result=new List<FieldInfo>(all.Length);
   for(int i=0;i<all.Length;i++)if(CanHoldLink(all[i].FieldType,uiAssembly,gameObjectType,componentType,unityObjectType))result.Add(all[i]);
   fields=result.ToArray();
   linkFields.TryAdd(type,fields);
   return fields;
  }
  internal FieldInfo[] GoFields(Type type,Type gameObjectType,Type componentType,Type unityObjectType){
   FieldInfo[] fields;
   if(goFields.TryGetValue(type,out fields))return fields;
   var all=InstanceFields(type);
   var result=new List<FieldInfo>(all.Length);
   for(int i=0;i<all.Length;i++)if(CanHoldGameObject(all[i].FieldType,gameObjectType,componentType,unityObjectType))result.Add(all[i]);
   fields=result.ToArray();
   goFields.TryAdd(type,fields);
   return fields;
  }
  static bool CanHoldGameObject(Type ft,Type gameObjectType,Type componentType,Type unityObjectType){
   if(ft==typeof(object)||ft.IsInterface||ft==unityObjectType||ft==gameObjectType)return true;
   if(componentType!=null&&(componentType.IsAssignableFrom(ft)||ft.IsAssignableFrom(componentType)))return true;
   return false;
  }
  static bool CanHoldLink(Type ft,Assembly uiAssembly,Type gameObjectType,Type componentType,Type unityObjectType){
   if(CanHoldGameObject(ft,gameObjectType,componentType,unityObjectType))return true;
   if(unityObjectType!=null&&unityObjectType.IsAssignableFrom(ft))return false;
   if(ft.IsPrimitive||ft.IsEnum||ft==typeof(string)||ft==typeof(decimal)||ft.IsArray||ft.IsPointer||typeof(Delegate).IsAssignableFrom(ft))return false;
   if(uiAssembly!=null&&ft.Assembly==uiAssembly)return true;
   if(ft.IsValueType||ft.IsSealed)return false;
   if(ft.Namespace!=null&&(ft.Namespace=="System"||ft.Namespace.StartsWith("System.",StringComparison.Ordinal)||ft.Namespace.StartsWith("UnityEngine",StringComparison.Ordinal)||ft.Namespace.StartsWith("TMPro",StringComparison.Ordinal)||ft.Namespace.StartsWith("Google.",StringComparison.Ordinal)))return false;
   return true;
  }
  internal FieldInfo[] InstanceFields(Type type){FieldInfo[] fields;return instanceFields.TryGetValue(type,out fields)?fields:instanceFields.GetOrAdd(type,CollectInstanceFields);}
  static FieldInfo[] CollectInstanceFields(Type type){return type.GetFields(InstanceFlags);}
  static Members CreateMembers(Type type){return new Members(type);}
  internal object Read(object instance,Type type,string name,bool isStatic=false){
   Members m;
   if(!types.TryGetValue(type,out m))m=types.GetOrAdd(type,CreateMembers);
   var member=m.Value(name,isStatic);
   var property=member as PropertyInfo;
   return property!=null?property.GetValue(instance,null):((FieldInfo)member).GetValue(instance);
  }
  internal MethodInfo Method(Type type,string name,bool isStatic=false){
   Members m;
   if(!types.TryGetValue(type,out m))m=types.GetOrAdd(type,CreateMembers);
   return m.Method(name,isStatic);
  }
  sealed class Members {
   readonly Type type;
   readonly ConcurrentDictionary<string,MemberInfo> instanceValues=new ConcurrentDictionary<string,MemberInfo>(StringComparer.Ordinal);
   readonly ConcurrentDictionary<string,MemberInfo> staticValues=new ConcurrentDictionary<string,MemberInfo>(StringComparer.Ordinal);
   readonly ConcurrentDictionary<string,MethodInfo> instanceMethods=new ConcurrentDictionary<string,MethodInfo>(StringComparer.Ordinal);
   readonly ConcurrentDictionary<string,MethodInfo> staticMethods=new ConcurrentDictionary<string,MethodInfo>(StringComparer.Ordinal);
   internal Members(Type type){this.type=type;}
   internal MemberInfo Value(string name,bool isStatic){
    var cache=isStatic?staticValues:instanceValues;MemberInfo value;
    if(cache.TryGetValue(name,out value))return value;
    var flags=BindingFlags.Public|BindingFlags.NonPublic|(isStatic?BindingFlags.Static:BindingFlags.Instance);
    for(var t=type;t!=null;t=t.BaseType){
     var p=t.GetProperty(name,flags|BindingFlags.DeclaredOnly);
     if(p!=null&&p.GetIndexParameters().Length==0){cache.TryAdd(name,p);return p;}
     var f=t.GetField(name,flags|BindingFlags.DeclaredOnly);
     if(f!=null){cache.TryAdd(name,f);return f;}
    }
    throw new MissingMemberException(type.FullName,name);
   }
   internal MethodInfo Method(string name,bool isStatic){
    var cache=isStatic?staticMethods:instanceMethods;MethodInfo value;
    if(cache.TryGetValue(name,out value))return value;
    var flags=BindingFlags.Public|BindingFlags.NonPublic|(isStatic?BindingFlags.Static:BindingFlags.Instance);
    value=type.GetMethod(name,flags,null,Type.EmptyTypes,null);
    if(value!=null)cache.TryAdd(name,value);
    return value;
   }
  }
 }
}
