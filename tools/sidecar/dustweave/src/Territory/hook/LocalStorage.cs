using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.Serialization.Json;
using System.Text;
namespace BD2Territory.Runtime
{
    internal static class LocalStorage
    {
        internal static string DataRoot=>TerritoryIdentity.DataRoot;
        [ThreadStatic] private static Dictionary<Type,DataContractJsonSerializer> serializers;
        internal static DataContractJsonSerializer Serializer(Type type)
        {
            var map=serializers;if(map==null)serializers=map=new Dictionary<Type,DataContractJsonSerializer>();
            DataContractJsonSerializer s;if(!map.TryGetValue(type,out s))map[type]=s=new DataContractJsonSerializer(type);return s;
        }
        internal static void WriteJsonAtomically(string path,object value)
        {using(var b=new MemoryStream()){Serializer(value.GetType()).WriteObject(b,value);WriteAtomically(path,b.ToArray());}}
        internal static void WriteAtomically(string path,byte[] value)
        {
            if(BD2.LocalIpc.RuntimeFiles.Write(path,value))return;
            TerritoryJournalStore.WriteBytesDurable(path,value);
        }
        internal static void Log(string message)
        {
            try{Directory.CreateDirectory(TerritoryStorage.Diagnostics);var path=Path.Combine(TerritoryStorage.Diagnostics,"runtime.log");lock(typeof(LocalStorage))
            {if(File.Exists(path)&&new FileInfo(path).Length>1000000){var old=path+".previous";if(File.Exists(old))File.Delete(old);File.Move(path,old);}File.AppendAllText(path,DateTime.UtcNow.ToString("O")+" "+message+Environment.NewLine,Encoding.UTF8);}}catch{}
        }
    }
}
