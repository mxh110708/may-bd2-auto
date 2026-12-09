using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Runtime.Serialization.Json;
namespace BD2Daily.Runtime
{
    internal static class LocalStorage
    {
        // The injected observer keeps one IPC root for its entire lifetime.
        // Resolving LocalApplicationData repeatedly calls the shell inside the
        // sandbox, even though every live read/write below is in-memory IPC.
        internal static readonly string Root=DailyIdentity.DataRoot;
        private static readonly ConcurrentDictionary<string,string> paths=new ConcurrentDictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        private static readonly object statusSync=new object();
        private static readonly DataContractJsonSerializer statusSerializer=new DataContractJsonSerializer(typeof(DailyRuntimeStatus));
        [ThreadStatic] private static Dictionary<Type,DataContractJsonSerializer> serializers;
        internal static string FilePath(string name){string full;if(paths.TryGetValue(name,out full))return full;full=Path.Combine(Root,name);if(paths.Count<64)paths.TryAdd(name,full);return full;}
        internal static DataContractJsonSerializer Serializer(Type type)
        {
            var map=serializers;
            if(map==null)serializers=map=new Dictionary<Type,DataContractJsonSerializer>();
            DataContractJsonSerializer serializer;
            if(!map.TryGetValue(type,out serializer))map[type]=serializer=new DataContractJsonSerializer(type);
            return serializer;
        }
        internal static bool Exists(string name)
        {var path=FilePath(name);if(BD2.LocalIpc.RuntimeFiles.Handles(path))return BD2.LocalIpc.RuntimeFiles.Exists(path);return File.Exists(path);}
        internal static T Read<T>(string name) where T:class
        {try{var path=FilePath(name);if(BD2.LocalIpc.RuntimeFiles.Handles(path)){var bytes=BD2.LocalIpc.RuntimeFiles.Read(path);if(bytes==null)return null;using(var memory=new MemoryStream(bytes))return(T)Serializer(typeof(T)).ReadObject(memory);}using(var s=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))return (T)Serializer(typeof(T)).ReadObject(s);}catch{return null;}}
        internal static void Write(string name,object data)
        {
            var path=FilePath(name);byte[] bytes;
            if(data is DailyRuntimeStatus){lock(statusSync){using(var memory=new MemoryStream()){statusSerializer.WriteObject(memory,data);bytes=memory.ToArray();}}}
            else{var serializer=Serializer(data.GetType());using(var memory=new MemoryStream()){serializer.WriteObject(memory,data);bytes=memory.ToArray();}}
            if(BD2.LocalIpc.RuntimeFiles.Write(path,bytes))return;WriteFile(path,bytes);
        }
        private static void WriteFile(string path,byte[] bytes)
        {Directory.CreateDirectory(Root);var tmp=path+"."+Guid.NewGuid().ToString("N")+".tmp";try{File.WriteAllBytes(tmp,bytes);if(File.Exists(path))File.Replace(tmp,path,null);else File.Move(tmp,path);}finally{if(File.Exists(tmp))File.Delete(tmp);}}
    }
}
