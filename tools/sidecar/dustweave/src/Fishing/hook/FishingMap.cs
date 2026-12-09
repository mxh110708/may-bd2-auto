using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using UnityEngine;
namespace BD2Fishing.Runtime
{
    internal static class FishingMap
    {
        private static long lastCatalogRead;
        private static int lastCatalogMap = -2;
        private static FishingMapSummary[] cachedMaps = new FishingMapSummary[0];
        private static bool singletonResolved;
        private static MethodInfo singletonCreatedMethod, singletonInstanceMethod;
        private static Type mapGroupCacheType;
        private static FieldInfo mapGroupKeysField;

        internal static object SingletonManager()
        {
            if (!singletonResolved)
            {
                var baseType = typeof(gamfs.Fishing.FishingManager).BaseType;
                if (baseType != null)
                {
                    singletonCreatedMethod = baseType.GetMethod("get_IsInstanceCreated", BindingFlags.Public | BindingFlags.Static);
                    singletonInstanceMethod = baseType.GetMethod("get_Instance", BindingFlags.Public | BindingFlags.Static);
                }
                singletonResolved = true;
            }
            if (singletonCreatedMethod == null || !(bool)singletonCreatedMethod.Invoke(null, null)) return null;
            return singletonInstanceMethod == null ? null : singletonInstanceMethod.Invoke(null, null);
        }

        internal static void Read(object manager,FishingSnapshot s)
        {
            if(manager==null || manager is UnityEngine.Object obj && obj==null)return;
            s.MapGroupId=(int)FishingBindings.Num(manager,"ὭὡὧὡὢὡὬὬὧὥὯ");
            s.MapTravelBusy=FishingBindings.Get(manager,"ὡὣὧὫὦὯὧὤὧὦὬ")!=null;
            RuntimeEngine.ReadMapTransition(manager,s);
            var lobby=FishingBindings.Get(manager,"ὣὤὣὬὪὡὥὨὪὫὤ") as Component;
            s.LobbyReady=s.MapGroupId==0 && !s.MapTravelBusy && FishingBindings.Active(lobby);
            ReadCatalog(s);
            if(s.MapGroupId<=0)return;
            s.MapUnlocked=Unlocked(s.MapGroupId);
            var start=(DateTime)FishingBindings.Get(manager,"ὢὪὠὠὩὪὧὧὭὨὬ");
            var table=FishingBindings.Read("Tables.Default",null);
            if(start==default(DateTime) || table==null)return;
            var clock=FishingBindings.Read("Clock.Instance",null);
            if(clock==null)return;
            var now=(DateTime)((MethodInfo)FishingBindings.Api("Clock.Now")).Invoke(clock,null);
            var duration=FishingBindings.Num(table,"RoomDuration");
            FillClock(s,start,now,duration);
        }

        private static void ReadCatalog(FishingSnapshot s)
        {
            long now = s.CapturedUtcTicks;
            if (cachedMaps.Length > 0 && lastCatalogMap == s.MapGroupId && now - lastCatalogRead < TimeSpan.FromSeconds(2).Ticks)
            {
                s.FishingMaps = cachedMaps;
                return;
            }
            try
            {
                var cache = FishingBindings.Read("Tables.MapGroupCache", null);
                if (cache == null) { s.FishingMaps = cachedMaps; return; }
                var cacheType = cache.GetType();
                if (mapGroupCacheType != cacheType)
                {
                    string keysName = FishingClient.Apis["Tables.MapGroupKeys"][1];
                    mapGroupKeysField = cacheType.GetField(keysName, BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
                    mapGroupCacheType = cacheType;
                }
                var keys = mapGroupKeysField == null ? null : mapGroupKeysField.GetValue(cache) as IEnumerable;
                if (keys == null) { s.FishingMaps = cachedMaps; return; }
                var ids = new List<int>();
                foreach (var item in keys)
                {
                    int id = Convert.ToInt32(item);
                    if (id > 0 && !ids.Contains(id)) ids.Add(id);
                }
                ids.Sort();
                var list = new List<FishingMapSummary>(ids.Count);
                for (int i = 0; i < ids.Count; i++)
                {
                    int id = ids[i];
                    var row = FishingBindings.Invoke("Tables.MapGroup", id);
                    if (row == null) continue;
                    int nameId = (int)FishingBindings.Num(row, "NameTextId");
                    int level = (int)FishingBindings.Num(row, "RecommendFishingLevel");
                    string name = nameId > 0 ? Convert.ToString(FishingBindings.Invoke("Text.FishName", nameId)) ?? "" : "";
                    list.Add(new FishingMapSummary
                    {
                        MapGroupId = id,
                        Name = name,
                        RecommendLevel = level,
                        Unlocked = Unlocked(id)
                    });
                }
                if (list.Count > 0)
                {
                    cachedMaps = list.ToArray();
                    lastCatalogRead = now;
                    lastCatalogMap = s.MapGroupId;
                }
            }
            catch { }
            s.FishingMaps = cachedMaps;
        }

        internal static void FillClock(FishingSnapshot s,DateTime start,DateTime now,double duration)
        {
            // Both timestamps use the game's synchronized clock; never mix PC local/UTC time.
            var elapsed=(now-start).TotalSeconds;
            s.RoomTimerKnown=start!=default(DateTime) && duration>0 && duration<=7*86400 && elapsed>=-5;
            if(!s.RoomTimerKnown)return;
            s.RoomStartTicks=start.Ticks;s.RoomDurationSeconds=duration;s.RoomRemainingSeconds=duration-elapsed;
        }
        internal static bool Unlocked(int map) => (bool)FishingBindings.Invoke("Inventory.MapUnlocked",map);
        internal static void Travel(object manager,int map)
        {
            if(manager==null || map<0 || map>0 && !Unlocked(map))throw new InvalidOperationException("原钓场未解锁，已暂停自动返回");
            FishingBindings.Call(manager,"EnterPackFishing",map);
        }
    }
}
