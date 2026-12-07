using System;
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
        [ThreadStatic] private static Dictionary<Type,DataContractJsonSerializer> serializers;
        internal static DataContractJsonSerializer Serializer(Type type)
        {
            var map=serializers;
            if(map==null)serializers=map=new Dictionary<Type,DataContractJsonSerializer>();
            DataContractJsonSerializer serializer;
            if(!map.TryGetValue(type,out serializer))map[type]=serializer=new DataContractJsonSerializer(type);
            return serializer;
        }
        internal static T Read<T>(string name) where T:class
        {try{var path=Path.Combine(Root,name);if(BD2.LocalIpc.RuntimeFiles.Handles(path)){var bytes=BD2.LocalIpc.RuntimeFiles.Read(path);if(bytes==null)return null;using(var memory=new MemoryStream(bytes))return(T)Serializer(typeof(T)).ReadObject(memory);}using(var s=new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))return (T)Serializer(typeof(T)).ReadObject(s);}catch{return null;}}
        internal static void Write(string name,object data)
        {var serializer=Serializer(data.GetType());var path=Path.Combine(Root,name);using(var memory=new MemoryStream()){serializer.WriteObject(memory,data);if(BD2.LocalIpc.RuntimeFiles.Write(path,memory.ToArray()))return;}Directory.CreateDirectory(Root);var tmp=path+"."+Guid.NewGuid().ToString("N")+".tmp";try{using(var s=File.Create(tmp))serializer.WriteObject(s,data);if(File.Exists(path))File.Replace(tmp,path,null);else File.Move(tmp,path);}finally{if(File.Exists(tmp))File.Delete(tmp);}}
    }
}
