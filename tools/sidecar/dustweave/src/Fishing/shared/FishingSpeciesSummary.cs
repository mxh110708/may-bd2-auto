namespace BD2Fishing
{
    public sealed class FishingSpeciesSummary
    {
        public int FishId {get;set;}
        public string Name {get;set;}="";
        public int Count {get;set;}
        public int MinSize {get;set;}
        public int MaxSize {get;set;}
    }

    public sealed class FishingMapSummary
    {
        public int MapGroupId {get;set;}
        public string Name {get;set;}="";
        public int RecommendLevel {get;set;}
        public bool Unlocked {get;set;}
    }

    public sealed class FishingKnownMap
    {
        public int MapGroupId;
        public int RecommendLevel;
        public string NameCn;
        public string NameTw;
        public string NameEn;
        public string Name(string language)
        {
            if (language == "en-US") return NameEn;
            if (language == "zh-TW") return NameTw;
            return NameCn;
        }
    }

    public static class FishingKnownMaps
    {
        public static readonly FishingKnownMap[] All = new[]
        {
            new FishingKnownMap { MapGroupId = 1, RecommendLevel = 1, NameCn = "烟波湖", NameTw = "濃霧湖", NameEn = "Misty Lake" },
            new FishingKnownMap { MapGroupId = 2, RecommendLevel = 7, NameCn = "浅岸", NameTw = "淺海沿岸", NameEn = "Shallow Coastal Waters" },
            new FishingKnownMap { MapGroupId = 3, RecommendLevel = 12, NameCn = "寒霜海峡", NameTw = "冰霜海峽", NameEn = "Frosty Strait" },
            new FishingKnownMap { MapGroupId = 4, RecommendLevel = 19, NameCn = "深渊巨口", NameTw = "深淵岔口", NameEn = "Abyssal Maw" },
            new FishingKnownMap { MapGroupId = 5, RecommendLevel = 22, NameCn = "亚特兰蒂斯", NameTw = "亞特蘭蒂斯", NameEn = "Atlantis" },
            new FishingKnownMap { MapGroupId = 7, RecommendLevel = 31, NameCn = "天空岛", NameTw = "天空島", NameEn = "Sky Island" }
        };

        public static string FallbackName(int mapGroupId, string language)
        {
            for (int i = 0; i < All.Length; i++)
                if (All[i].MapGroupId == mapGroupId)
                    return All[i].Name(language);
            return language == "en-US" ? "Sea #" + mapGroupId : "海域 #" + mapGroupId;
        }
    }
}
