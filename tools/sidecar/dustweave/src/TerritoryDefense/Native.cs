#nullable disable
using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using FieldEvent.Common;
using Life.LifeAction;
using Proto.Design.common;
using Proto.Net;
using UnityEngine;
using UnityEngine.AI;

namespace Dustweave.TerritoryDefense.Runtime
{
    internal sealed class StageEntry
    {
        public int Id;
        public int Mode;
        public int Stage;
        public bool Unlocked;
        public bool Cleared;
        public int BestMs;
        public string Label { get { return Mode + "-" + Stage; } }
    }

    internal sealed class CharEntry
    {
        public int Id;
        public int Index;
        public int AttackType;
        public bool Selected;
        public string Name = "";
        public int SkillLevelSum;
        public int SkillLevelMax;
        public bool SkillsMaxed;
        public int StaminaSetCount;
        public int StaminaMaxedCount;
        public bool StaminaGearMaxed;
        public bool Boss5Ready;
        public int EquippedCount;
        public string SkillLevels = "";
        public string EquippedSummary = "";
    }

    internal sealed class SpawnDropMeta
    {
        public bool HasLegendary;
        public bool HasUnique;
        public int CrystalTotal;
        public int ArtifactCount;
    }

    internal static class Native
    {
        const BindingFlags All = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static;
        static readonly Assembly GameAsm = typeof(AvatarActionMonsterHuntUI).Assembly;
        static readonly Dictionary<string, MethodInfo> Methods = new Dictionary<string, MethodInfo>();
        static readonly Dictionary<string, FieldInfo> Fields = new Dictionary<string, FieldInfo>();
        static readonly Dictionary<string, Type> Types = new Dictionary<string, Type>();
        static readonly Dictionary<int, int> ArtifactGradeCache = new Dictionary<int, int>();
        static readonly Dictionary<int, int> RangeGroupChasingKindCache = new Dictionary<int, int>();
        static readonly object[] EmptyArgs = new object[0];
        static readonly object[][] SkillSlotArgs = new object[4][];

        // Hot-path cached MethodInfo / FieldInfo / compiled open delegate handles (zero reflection overhead in combat!)
        static MethodInfo mUiTop, mEntityId, mEntityHp, mEntityMaxHp, mEntityType, mEntitySkillRunner, mEntityGetStat, mCombatCanPlayerDash;
        static MethodInfo mPlayerStamina, mPlayerMaxStamina, mPlayerCanUseSkill, mMonsterGrade;
        static MethodInfo mRangeCasterId, mRangeTable, mRangePos, mRangeForward, mRangeElapsed, mRangeDuration;
        static MethodInfo mProjGameObject, mProjTable, mProjCaster, mProjPos, mProjDir;
        static MethodInfo mSrState, mSrTarget, mSrSpeedMult, mGetTickBase, mRewardState;
        static FieldInfo fCombatEntities, fCombatControllers, fRangeList, fRangeHitCount, fProjList;
        static FieldInfo fIndicatorTable, fIndicatorElapsed, fIndicatorSpeedMult, fEvcIndCtrl, fIndList, fRwcItemList;
        static FieldInfo fSrTargetList, fSrRangeList, fSrProjList, fSrHasEnemyTarget, fSrElapsed;
        static FieldInfo fSrTargetIdx, fSrRangeIdx, fSrProjIdx;
        static FieldInfo fMonsterPhases, fMonsterCurPhase, fMonsterSeqIdx, fMonsterNextSeqDelay;
        static Type tMasterCtx, tCombatCtx, tRangeCtx, tProjCtx, tSkillSlotEnum, tStatTypeEnum;
        static object[] aMasterCtx, aCombatCtx, aRangeCtx, aProjCtx, aStatMoveSpeed, aStatAttackSpeed;

        static Func<UIBase, bool> dUiAvailableClick;
        static Func<UIAnimationController, bool> dAnimIsPlaying;
        static Func<AvatarActionMonsterHuntUI, int> dSelectedCharIndex;
        static Func<GameFieldManager> dGfmInstance;
        static Func<GameFieldManager, FieldEventRunner> dGfmRunner;
        static Func<FieldEventRunner, bool> dRunnerInitialized, dRunnerRunning;
        static Func<LifeActionGameFieldDefaultUI, bool> dBossAlertPlaying;
        static Func<LifeActionControllerBase, int> dCtrlEntityIndex;
        static Func<LifeActionControllerBase, bool> dCtrlIsDead, dCtrlIsDashing, dCtrlIsSkillBusy, dCtrlCanMove;
        static Func<LifeActionControllerBase, Vector3> dCtrlWorldCenter;
        static Func<LifeActionPlayerController, Vector3> dPlayerForward;
        static Func<LifeActionMonsterController, Vector3> dMonsterForward, dMonsterSpawnPos;
        static Func<LifeActionMonsterController, int> dMonsterSpawnIndex;
        static Func<LifeActionIndicator, bool> dIndicatorIsExpired;
        static Func<LifeActionIndicator, int> dIndicatorCasterIdx;
        static Func<LifeActionRewardItem, bool> dRewardIsDone, dRewardIsAutoCollect;
        static Func<LifeActionRewardItem, LifeActionRewardInfo> dRewardInfo;
        static Func<LifeActionRewardItem, Vector3> dRewardGroundPos;

        static Func<T, R> MakeGetter<T, R>(string propName)
        {
            MethodInfo m = null;
            for (var t = typeof(T); t != null && m == null; t = t.BaseType)
                m = t.GetMethod("get_" + propName, All, null, Type.EmptyTypes, null);
            if (m == null) throw new MissingMethodException(typeof(T).Name, "get_" + propName);
            return (Func<T, R>)Delegate.CreateDelegate(typeof(Func<T, R>), m);
        }

        static Func<R> MakeStaticGetter<T, R>(string propName)
        {
            var m = typeof(T).GetMethod("get_" + propName, All, null, Type.EmptyTypes, null);
            if (m == null) throw new MissingMethodException(typeof(T).Name, "get_" + propName);
            return (Func<R>)Delegate.CreateDelegate(typeof(Func<R>), m);
        }

        public static bool IsBossAlertPlaying(LifeActionGameFieldDefaultUI hud) { return hud != null && (dBossAlertPlaying ?? (dBossAlertPlaying = MakeGetter<LifeActionGameFieldDefaultUI, bool>("IsBossAlertPlaying")))(hud); }
        public static int CtrlEntityIndex(LifeActionControllerBase c) { return (dCtrlEntityIndex ?? (dCtrlEntityIndex = MakeGetter<LifeActionControllerBase, int>("EntityIndex")))(c); }
        public static bool CtrlIsDead(LifeActionControllerBase c) { return (dCtrlIsDead ?? (dCtrlIsDead = MakeGetter<LifeActionControllerBase, bool>("IsDead")))(c); }
        public static bool CtrlIsDashing(LifeActionControllerBase c) { return (dCtrlIsDashing ?? (dCtrlIsDashing = MakeGetter<LifeActionControllerBase, bool>("IsDashing")))(c); }
        public static bool CtrlIsSkillBusy(LifeActionControllerBase c) { return (dCtrlIsSkillBusy ?? (dCtrlIsSkillBusy = MakeGetter<LifeActionControllerBase, bool>("IsSkillInProgress")))(c); }
        public static bool CtrlCanMove(LifeActionControllerBase c) { return (dCtrlCanMove ?? (dCtrlCanMove = MakeGetter<LifeActionControllerBase, bool>("CanMove")))(c); }
        public static Vector3 CtrlWorldCenter(LifeActionControllerBase c) { return (dCtrlWorldCenter ?? (dCtrlWorldCenter = MakeGetter<LifeActionControllerBase, Vector3>("WorldCenterPosition")))(c); }
        public static Vector3 PlayerForward(LifeActionPlayerController c) { return (dPlayerForward ?? (dPlayerForward = MakeGetter<LifeActionPlayerController, Vector3>("Foward")))(c); }
        public static Vector3 MonsterForward(LifeActionMonsterController c) { return (dMonsterForward ?? (dMonsterForward = MakeGetter<LifeActionMonsterController, Vector3>("Foward")))(c); }
        public static Vector3 MonsterSpawnPos(LifeActionMonsterController c) { return (dMonsterSpawnPos ?? (dMonsterSpawnPos = MakeGetter<LifeActionMonsterController, Vector3>("SpawnPosition")))(c); }
        public static int MonsterSpawnIndex(LifeActionMonsterController c) { return (dMonsterSpawnIndex ?? (dMonsterSpawnIndex = MakeGetter<LifeActionMonsterController, int>("SpawnIndex")))(c); }
        public static bool RewardIsDone(LifeActionRewardItem r) { return (dRewardIsDone ?? (dRewardIsDone = MakeGetter<LifeActionRewardItem, bool>("IsDone")))(r); }
        public static bool RewardIsAutoCollect(LifeActionRewardItem r) { return (dRewardIsAutoCollect ?? (dRewardIsAutoCollect = MakeGetter<LifeActionRewardItem, bool>("IsAutoCollect")))(r); }
        public static LifeActionRewardInfo RewardInfoOf(LifeActionRewardItem r) { return (dRewardInfo ?? (dRewardInfo = MakeGetter<LifeActionRewardItem, LifeActionRewardInfo>("RewardInfo")))(r); }
        public static Vector3 RewardGroundPos(LifeActionRewardItem r) { return (dRewardGroundPos ?? (dRewardGroundPos = MakeGetter<LifeActionRewardItem, Vector3>("GroundPosition")))(r); }
        public static int RewardState(LifeActionRewardItem r)
        {
            if (mRewardState == null) mRewardState = typeof(LifeActionRewardItem).GetMethod("get_State", All, null, Type.EmptyTypes, null);
            return Convert.ToInt32(Call0(mRewardState, r));
        }

        static FieldInfo fMapBossRoom, fBossRoomEnterCollider;
        public static LifeActionBossRoom GetMapBossRoom(LifeActionMapAddOn map)
        {
            if (map == null) return null;
            if (fMapBossRoom == null) fMapBossRoom = typeof(LifeActionMapAddOn).GetField("_bossRoom", All);
            var br = fMapBossRoom != null ? fMapBossRoom.GetValue(map) as LifeActionBossRoom : null;
            return br != null ? br : map.GetComponentInChildren<LifeActionBossRoom>(true);
        }

        public static GameObject GetBossRoomEnterWall(LifeActionBossRoom bossRoom)
        {
            if (bossRoom == null) return null;
            if (fBossRoomEnterCollider == null) fBossRoomEnterCollider = typeof(LifeActionBossRoom).GetField("_onEnterCollider", All);
            return fBossRoomEnterCollider != null ? fBossRoomEnterCollider.GetValue(bossRoom) as GameObject : null;
        }

        // Cached static LifeActionDefaultTable constants
        static bool defaultsLoaded;
        static int cachedSlotCap = 500;
        static double cachedDashCost = 100.0, cachedDashSpeed = 10.0, cachedDashTime = 0.30;

        public static Type BoundType(string key)
        {
            Type t;
            if (!Types.TryGetValue(key, out t))
            {
                t = GameAsm.GetType(Bindings.Names[key], true);
                Types[key] = t;
            }
            return t;
        }

        public static MethodInfo Bound(string key)
        {
            MethodInfo m;
            if (!Methods.TryGetValue(key, out m))
            {
                var p = Bindings.Names[key].Split('|');
                var t = GameAsm.GetType(p[0], true);
                int argc = int.Parse(p[2]);
                string[] paramNames = p.Length >= 4 && !string.IsNullOrEmpty(p[3]) ? p[3].Split(',') : null;
                m = t.GetMethods(All).First(x =>
                {
                    if (x.Name != p[1]) return false;
                    var ps = x.GetParameters();
                    if (ps.Length != argc) return false;
                    if (paramNames != null)
                    {
                        for (int i = 0; i < paramNames.Length; i++)
                            if (ps[i].ParameterType.Name != paramNames[i]) return false;
                    }
                    return true;
                });
                Methods[key] = m;
            }
            return m;
        }

        static FieldInfo BoundFieldInfo(Type type, string key)
        {
            string fieldName = Bindings.Names[key];
            string cacheKey = type.FullName + ":" + fieldName;
            FieldInfo f;
            if (!Fields.TryGetValue(cacheKey, out f))
            {
                for (var t = type; t != null; t = t.BaseType)
                {
                    f = t.GetField(fieldName, All);
                    if (f != null) break;
                }
                if (f == null) throw new MissingFieldException(type.Name, fieldName);
                Fields[cacheKey] = f;
            }
            return f;
        }

        public static object Call(string key, object instance, params object[] args)
        {
            return Bound(key).Invoke(instance, args);
        }

        public static object Call0(MethodInfo m, object instance)
        {
            return m.Invoke(instance, EmptyArgs);
        }

        public static object Invoke(object instance, string name, params object[] args)
        {
            if (instance == null) return null;
            var type = instance as Type ?? instance.GetType();
            string key = type.FullName + "::" + name + "/" + args.Length;
            MethodInfo m;
            if (!Methods.TryGetValue(key, out m))
            {
                for (var t = type; t != null && m == null; t = t.BaseType)
                    m = t.GetMethods(All).FirstOrDefault(x => x.Name == name && x.GetParameters().Length == args.Length);
                if (m == null) throw new MissingMethodException(type.Name, name);
                Methods[key] = m;
            }
            return m.Invoke(instance is Type ? null : instance, args);
        }

        public static object Get(object instance, string property)
        {
            return Invoke(instance, "get_" + property);
        }

        public static int I(object x, string p) { return x == null ? 0 : Convert.ToInt32(Get(x, p)); }
        public static long L(object x, string p) { return x == null ? 0L : Convert.ToInt64(Get(x, p)); }
        public static double D(object x, string p) { return x == null ? 0.0 : Convert.ToDouble(Get(x, p)); }
        public static bool B(object x, string p) { return x != null && Convert.ToBoolean(Get(x, p)); }

        public static object Field(object instance, string name)
        {
            if (instance == null) return null;
            var type = instance.GetType();
            string key = type.FullName + ":" + name;
            FieldInfo f;
            if (!Fields.TryGetValue(key, out f))
            {
                for (var t = type; t != null; t = t.BaseType)
                {
                    f = t.GetField(name, All);
                    if (f != null) break;
                }
                if (f == null) throw new MissingFieldException(type.Name, name);
                Fields[key] = f;
            }
            return f.GetValue(instance);
        }

        public static object BoundField(object instance, string key)
        {
            return Field(instance, Bindings.Names[key]);
        }

        public static GameObject AsGo(object obj)
        {
            if (obj is GameObject g) return g;
            if (obj is Component c) return c.gameObject;
            return null;
        }

        public static T FindActive<T>() where T : Component
        {
            var all = UnityEngine.Object.FindObjectsOfType<T>();
            for (int i = 0; i < all.Length; i++)
                if (all[i] != null && all[i].gameObject.activeInHierarchy)
                    return all[i];
            return null;
        }

        public static UIBase TopUi()
        {
            try
            {
                if (mUiTop == null) mUiTop = Bound("uiTop");
                return Call0(mUiTop, null) as UIBase;
            }
            catch { return null; }
        }

        public static bool Ready(UIBase ui)
        {
            if (ui == null || !ui.gameObject.activeInHierarchy) return false;
            try
            {
                if (!(dUiAvailableClick ?? (dUiAvailableClick = MakeGetter<UIBase, bool>("IsAvailableClick")))(ui)) return false;
                var anim = BoundField(ui, "uiAnimation") as UIAnimationController;
                return anim == null || !(dAnimIsPlaying ?? (dAnimIsPlaying = MakeGetter<UIAnimationController, bool>("IsPlaying")))(anim);
            }
            catch { return false; }
        }

        public static bool ClickOnUi(UIBase ui, GameObject go)
        {
            if (ui == null || go == null || !go.activeInHierarchy || !Ready(ui)) return false;
            ui.OnClickUI(go);
            return true;
        }

        public static bool ClickFieldOnUi(UIBase ui, string fieldName)
        {
            return ClickOnUi(ui, AsGo(Field(ui, fieldName)));
        }

        public static bool ClickTab(Component tab, string fieldName)
        {
            if (tab == null || !tab.gameObject.activeInHierarchy) return false;
            var go = AsGo(Field(tab, fieldName));
            if (go == null || !go.activeInHierarchy) return false;
            var parent = tab.GetComponentInParent<UIBase>();
            if (parent != null && !Ready(parent)) return false;
            Invoke(tab, "OnClickUI", go);
            return true;
        }

        public static bool IsTutorialOrStoryActive(UIBase[] activeUis)
        {
            if (activeUis == null) return false;
            for (int i = 0; i < activeUis.Length; i++)
            {
                var u = activeUis[i];
                if (u == null || !u.gameObject.activeInHierarchy) continue;
                string n = u.GetType().Name;
                if (n == "StoryPopupUI" || n.IndexOf("Tutorial", StringComparison.OrdinalIgnoreCase) >= 0)
                    return true;
            }
            return false;
        }

        // --- DataMgr & Tables ---
        public static LifeActionCurrentStatusInfo CurrentStatus() { try { return Call("dataCurrentStatus", null) as LifeActionCurrentStatusInfo; } catch { return null; } }
        public static LifeActionManagementStatusInfo MgmtStatus() { try { return Call("dataMgmtStatus", null) as LifeActionManagementStatusInfo; } catch { return null; } }
        public static LifeActionBattleInfo BattleInfo() { try { return Call("dataBattleInfo", null) as LifeActionBattleInfo; } catch { return null; } }

        static void EnsureDefaults()
        {
            if (defaultsLoaded) return;
            try
            {
                var def = Call("tableDefault", null) as LifeActionDefaultTable;
                if (def != null)
                {
                    if (def.DefaultArtifactSlotCount > 0) cachedSlotCap = def.DefaultArtifactSlotCount;
                    if (def.DashCost > 0) cachedDashCost = def.DashCost;
                    if (def.DashSpeed > 0) cachedDashSpeed = def.DashSpeed;
                    if (def.DashTime > 0) cachedDashTime = def.DashTime;
                    defaultsLoaded = true;
                }
            }
            catch { }
        }

        public static long GetManaCrystal()
        {
            var s = CurrentStatus();
            return s == null ? 0L : s.ManaCrystal;
        }

        public static int GetArtifactCount()
        {
            try
            {
                var list = Call("dataArtifacts", null) as ICollection;
                if (list != null && list.Count > 0) return list.Count;
            }
            catch { }
            var s = CurrentStatus();
            return s == null ? 0 : s.ArtifactCount;
        }

        public static int GetSlotCap() { EnsureDefaults(); return cachedSlotCap; }
        public static double GetDashCost() { EnsureDefaults(); return cachedDashCost; }
        public static double GetDashSpeed() { EnsureDefaults(); return cachedDashSpeed; }
        public static double GetDashTime() { EnsureDefaults(); return cachedDashTime; }

        public static int GetLootingType()
        {
            try { return Convert.ToInt32(Call("dataGetLooting", null)); }
            catch { return 0; }
        }

        public static void SetLootingType(int value, LifeActionGameFieldDefaultUI cachedHud = null)
        {
            if (value < 0 || value > 2) return;
            try
            {
                var setter = Bound("dataSetLooting");
                var enumType = setter.GetParameters()[0].ParameterType;
                object enumVal = Enum.ToObject(enumType, value);
                setter.Invoke(null, new[] { enumVal });
                var hud = cachedHud != null && cachedHud.gameObject.activeInHierarchy ? cachedHud : FindActive<LifeActionGameFieldDefaultUI>();
                if (hud != null)
                {
                    try { Invoke(hud, "SetMiniMapLootingType", enumVal); } catch { }
                }
            }
            catch { }
        }

        public static int GetArtifactGrade(int artifactTableId)
        {
            int g;
            if (ArtifactGradeCache.TryGetValue(artifactTableId, out g)) return g;
            try
            {
                var tbl = Call("tableArtifact", null, artifactTableId) as LifeActionArtifactTable;
                g = tbl == null ? 0 : tbl.Grade;
            }
            catch { g = 0; }
            ArtifactGradeCache[artifactTableId] = g;
            return g;
        }

        public static StageEntry[] GetStages(out int highestUnlocked)
        {
            highestUnlocked = 1;
            var result = new List<StageEntry>();
            try
            {
                var list = Call("tableStages", null) as List<LifeActionStageTable>;
                if (list == null) return result.ToArray();
                for (int i = 0; i < list.Count; i++)
                {
                    var tbl = list[i];
                    if (tbl == null) continue;
                    int id = tbl.Id;
                    int mode = tbl.Mode;
                    int stage = tbl.Stage;
                    bool unlocked = false;
                    try { unlocked = !Convert.ToBoolean(Call("dataStageLocked", null, tbl)); } catch { unlocked = id == 1; }
                    bool cleared = false;
                    int bestMs = 0;
                    try
                    {
                        var info = Call("dataStageInfo", null, id) as LifeActionStageInfo;
                        if (info != null)
                        {
                            cleared = info.ClearCount > 0;
                            bestMs = info.BestBossDefeatTimeMs;
                        }
                    }
                    catch { }
                    if (unlocked && id > highestUnlocked) highestUnlocked = id;
                    result.Add(new StageEntry { Id = id, Mode = mode, Stage = stage, Unlocked = unlocked, Cleared = cleared, BestMs = bestMs });
                }
            }
            catch { }
            result.Sort((a, b) => a.Id.CompareTo(b.Id));
            return result.ToArray();
        }

        public static LifeActionStageTable FindStageTable(int stageId)
        {
            try
            {
                var list = Call("tableStages", null) as List<LifeActionStageTable>;
                if (list == null) return null;
                for (int i = 0; i < list.Count; i++)
                    if (list[i] != null && list[i].Id == stageId)
                        return list[i];
            }
            catch { }
            return null;
        }

        public static bool IsStageUnlockedById(int stageId)
        {
            var tbl = FindStageTable(stageId);
            if (tbl == null) return false;
            try { return !Convert.ToBoolean(Call("dataStageLocked", null, tbl)); }
            catch { return false; }
        }

        public static CharEntry[] GetCharacters(AvatarActionMonsterHuntUI prep)
        {
            var result = new List<CharEntry>();
            if (prep != null && prep.gameObject.activeInHierarchy)
            {
                int selIdx = -1;
                try { selIdx = (dSelectedCharIndex ?? (dSelectedCharIndex = MakeGetter<AvatarActionMonsterHuntUI, int>("SelectedCharIndex")))(prep); } catch { }
                for (int idx = 0; idx < 8; idx++)
                {
                    LifeActionCharTable ch = null;
                    try { ch = prep.GetCharData(idx); } catch { break; }
                    if (ch == null) break;
                    int cid = ch.Id;
                    if (cid <= 0) break;
                    result.Add(new CharEntry
                    {
                        Id = cid,
                        Index = idx,
                        AttackType = ch.AttackType,
                        Selected = idx == selIdx,
                        Name = cid.ToString()
                    });
                }
            }
            if (result.Count == 0)
            {
                var mgmt = MgmtStatus();
                int lastChar = mgmt == null ? 0 : mgmt.LastCharacterId;
                var chars = mgmt == null ? null : mgmt.Character;
                if (chars != null)
                {
                    for (int idx = 0; idx < chars.Count; idx++)
                    {
                        int cid = chars[idx].CharacterId;
                        if (cid > 0) result.Add(new CharEntry { Id = cid, Index = idx, AttackType = cid == 102 ? 1 : 0, Selected = cid == lastChar, Name = cid.ToString() });
                    }
                }
            }
            for (int i = 0; i < result.Count; i++)
            {
                var entry = result[i];
                var skills = GetCharacterSkills(entry.Id);
                var equipped = GetEquippedArtifacts(entry.Id, false);
                var readiness = LoopRules.EvaluateBoss5Readiness(skills, equipped);
                entry.SkillLevelSum = readiness.SkillLevelSum;
                entry.SkillLevelMax = readiness.SkillLevelMax;
                entry.SkillsMaxed = readiness.SkillsMaxed;
                entry.StaminaSetCount = readiness.StaminaSetCount;
                entry.StaminaMaxedCount = readiness.StaminaMaxedCount;
                entry.StaminaGearMaxed = readiness.StaminaGearMaxed;
                entry.Boss5Ready = readiness.Ready;
                entry.EquippedCount = equipped.Count;
                entry.SkillLevels = string.Join("/", skills.OrderBy(s => s.SlotIndex).Select(s => s.Level.ToString()).ToArray());
                entry.EquippedSummary = string.Join(",", equipped.OrderBy(a => a.PartsType).Select(a => "S" + a.SetType + "G" + a.Grade + "+" + a.Level).ToArray());
            }
            return result.ToArray();
        }

        // --- Character Skills, Gear Inventory, Treasure Catalog & Progression Upgrades ---
        static readonly Dictionary<int, LifeActionArtifactTable> ArtifactTableCache = new Dictionary<int, LifeActionArtifactTable>();
        static Dictionary<int, SetBonusSnapshot> cachedSetBonuses;
        static Dictionary<int, int[]> cachedStageGrade3Catalog;

        public static LifeActionArtifactTable GetArtifactTable(int artifactTableId)
        {
            if (artifactTableId <= 0) return null;
            LifeActionArtifactTable tbl;
            if (ArtifactTableCache.TryGetValue(artifactTableId, out tbl)) return tbl;
            try { tbl = Call("tableArtifact", null, artifactTableId) as LifeActionArtifactTable; } catch { tbl = null; }
            ArtifactTableCache[artifactTableId] = tbl;
            return tbl;
        }

        public static Dictionary<int, SetBonusSnapshot> GetSetBonuses()
        {
            if (cachedSetBonuses != null && cachedSetBonuses.Count > 0) return cachedSetBonuses;
            var map = new Dictionary<int, SetBonusSnapshot>();
            for (int setType = 1; setType <= 12; setType++)
            {
                try
                {
                    var tbl = Call("tableArtifactSet", null, setType) as LifeActionArtifactSetTable;
                    if (tbl == null || tbl.StatsType == null || tbl.Value == null) continue;
                    map[setType] = new SetBonusSnapshot
                    {
                        SetType = tbl.SetType,
                        StatsTypes = tbl.StatsType.ToArray(),
                        CalculationTypes = tbl.CalculationType != null ? tbl.CalculationType.ToArray() : new int[0],
                        Values = tbl.Value.Select(v => (double)v).ToArray()
                    };
                }
                catch { }
            }
            cachedSetBonuses = map;
            return map;
        }

        public static string SummarizeBagSets()
        {
            try
            {
                var inv = GetInventorySnapshots(false);
                if (inv == null || inv.Count == 0) return "";
                var parts = new List<string>();
                for (int setType = 1; setType <= 8; setType++)
                {
                    int[] bestGrade = new int[4];
                    int[] bestLevel = new int[4];
                    int count = 0;
                    for (int i = 0; i < inv.Count; i++)
                    {
                        var a = inv[i];
                        if (a == null || !a.IsActive || a.SetType != setType || a.PartsType < 1 || a.PartsType > 3) continue;
                        count++;
                        if (a.Grade > bestGrade[a.PartsType] || (a.Grade == bestGrade[a.PartsType] && a.Level > bestLevel[a.PartsType]))
                        {
                            bestGrade[a.PartsType] = a.Grade;
                            bestLevel[a.PartsType] = a.Level;
                        }
                    }
                    if (count == 0) continue;
                    string p1 = bestGrade[1] > 0 ? "G" + bestGrade[1] + "+" + bestLevel[1] : "-";
                    string p2 = bestGrade[2] > 0 ? "G" + bestGrade[2] + "+" + bestLevel[2] : "-";
                    string p3 = bestGrade[3] > 0 ? "G" + bestGrade[3] + "+" + bestLevel[3] : "-";
                    parts.Add("S" + setType + "(" + p1 + "/" + p2 + "/" + p3 + ")");
                }
                return string.Join(" ", parts.ToArray());
            }
            catch { return ""; }
        }

        public static Dictionary<int, int[]> GetStageGrade3Catalog()
        {
            if (cachedStageGrade3Catalog != null && cachedStageGrade3Catalog.Count > 0) return cachedStageGrade3Catalog;
            var map = new Dictionary<int, int[]>();
            try
            {
                var list = Call("tableStages", null) as List<LifeActionStageTable>;
                if (list != null)
                {
                    for (int i = 0; i < list.Count; i++)
                    {
                        var st = list[i];
                        if (st == null || st.RewardPreviewId <= 0) continue;
                        var rp = Call("tableRewardPreview", null, st.RewardPreviewId) as LifeActionRewardPreviewTable;
                        if (rp == null || rp.RewardId == null) continue;
                        var g3 = new List<int>();
                        var seen = new HashSet<int>();
                        for (int j = 0; j < rp.RewardId.Count; j++)
                        {
                            int rType = rp.RewardType != null && j < rp.RewardType.Count ? rp.RewardType[j] : 74;
                            if (rType != 74) continue;
                            int aid = rp.RewardId[j];
                            if (!seen.Add(aid)) continue;
                            var at = GetArtifactTable(aid);
                            if (at != null && at.Grade == 3) g3.Add(aid);
                        }
                        if (g3.Count > 0) map[st.Id] = g3.ToArray();
                    }
                }
            }
            catch { }
            if (map.Count == 0) map = LoopRules.DefaultStageGrade3Catalog();
            cachedStageGrade3Catalog = map;
            return map;
        }

        public static HashSet<int> GetOwnedGrade3ArtifactIds()
        {
            var owned = new HashSet<int>();
            try
            {
                var list = Call("dataArtifacts", null) as IList<LifeActionManagementArtifactInfo>;
                if (list != null)
                {
                    for (int i = 0; i < list.Count; i++)
                    {
                        var a = list[i]?.Artifact;
                        if (a != null && a.Grade == 3 && a.ArtifactId > 0)
                            owned.Add(a.ArtifactId);
                    }
                }
            }
            catch { }
            return owned;
        }

        public static List<SkillSlotInfo> GetCharacterSkills(int charId)
        {
            var result = new List<SkillSlotInfo>();
            if (charId <= 0) return result;
            try
            {
                var sg = Call("tableCharSkillGroup", null, charId) as LifeActionCharSkillGroupTable;
                if (sg == null) return result;
                var chMgmt = Call("dataGetCharMgmt", null, charId) as LifeActionCharacterManagementInfo;
                int[] groupIds = new[]
                {
                    sg.NormalAttackSkillGroupId,
                    sg.FirstActiveSkillGroupId,
                    sg.SecondActiveSkillGroupId,
                    sg.SpecialActiveSkillGroupId
                };
                for (int slot = 0; slot < groupIds.Length; slot++)
                {
                    int gid = groupIds[slot];
                    if (gid <= 0) continue;
                    int lv = 1;
                    if (chMgmt != null && chMgmt.SkillLevel != null)
                    {
                        for (int k = 0; k < chMgmt.SkillLevel.Count; k++)
                            if (chMgmt.SkillLevel[k].SkillGroupId == gid) { lv = chMgmt.SkillLevel[k].Level; break; }
                    }
                    int maxLv = slot == 3 ? 5 : 10;
                    var allRows = Call("tableSkillList", null, gid) as IReadOnlyList<LifeActionSkillTable>;
                    if (allRows != null && allRows.Count > 0)
                    {
                        int m = 0;
                        for (int k = 0; k < allRows.Count; k++)
                            if (allRows[k].Id > m) m = allRows[k].Id;
                        if (m > 0) maxLv = m;
                    }
                    int nextCost = 0;
                    if (lv < maxLv)
                    {
                        var curTbl = Call("tableSkill", null, gid, lv) as LifeActionSkillTable;
                        if (curTbl != null) nextCost = curTbl.ItemCount;
                    }
                    result.Add(new SkillSlotInfo
                    {
                        SlotIndex = slot,
                        SkillGroupId = gid,
                        Level = lv,
                        MaxLevel = maxLv,
                        NextUpgradeCost = nextCost
                    });
                }
            }
            catch { }
            return result;
        }

        public static long GetUpgradeItemStock(int itemType, int itemId)
        {
            try
            {
                if (itemType == 65)
                {
                    var obj = Call("lifeObjectItem", null, itemId) as ItemDBInfo;
                    return obj == null ? 0L : obj.Count;
                }
                if (itemType == 66)
                {
                    return Convert.ToInt64(Call("lifeConsumableCount", null, itemId));
                }
                if (itemType == 73)
                {
                    return GetManaCrystal();
                }
                var curMethod = Bound("currencyItemCount");
                var enumType = curMethod.GetParameters()[0].ParameterType;
                object enumVal = Enum.ToObject(enumType, itemType);
                return Convert.ToInt64(curMethod.Invoke(null, new object[] { enumVal, itemId, true }));
            }
            catch { return 0L; }
        }

        public static bool CanAffordArtifactUpgrade(LifeActionArtifactTable tbl, int currentLevel, out int manaCost, long extraCrystals = 0L)
        {
            manaCost = 0;
            if (tbl == null || currentLevel >= tbl.MaxLevel) return false;
            try
            {
                var growth = Call("tableArtifactGrowth", null, tbl.GrowthGroupId, currentLevel + 1) as LifeActionArtifactGrowthTable;
                if (growth == null) return false;
                manaCost = growth.UpgradePriceCount;
                if (growth.UpgradePriceCount > 0)
                {
                    long stock = GetUpgradeItemStock(growth.UpgradePriceType, growth.UpgradePriceId);
                    if (growth.UpgradePriceType == 73 && extraCrystals > 0) stock += extraCrystals;
                    if (stock < growth.UpgradePriceCount) return false;
                }
                int matCount = growth.UpgradeItemId != null && growth.UpgradeItemType != null && growth.UpgradeItemCount != null
                    ? Math.Min(growth.UpgradeItemId.Count, Math.Min(growth.UpgradeItemType.Count, growth.UpgradeItemCount.Count))
                    : 0;
                for (int i = 0; i < matCount; i++)
                {
                    int need = growth.UpgradeItemCount[i];
                    if (need <= 0) continue;
                    long stock = GetUpgradeItemStock(growth.UpgradeItemType[i], growth.UpgradeItemId[i]);
                    if (growth.UpgradeItemType[i] == 73 && extraCrystals > 0) stock += extraCrystals;
                    if (stock < need)
                        return false;
                }
                return true;
            }
            catch { return false; }
        }

        static ArtifactSnapshot ToArtifactSnapshot(LifeActionManagementArtifactInfo m, bool checkUpgradeAffordability, long extraCrystals = 0L)
        {
            if (m == null || m.Artifact == null) return null;
            var a = m.Artifact;
            var tbl = GetArtifactTable(a.ArtifactId);
            if (tbl == null) return null;
            var snap = new ArtifactSnapshot
            {
                InstanceId = a.ArtifactInstanceId,
                ArtifactId = a.ArtifactId,
                Grade = a.Grade > 0 ? a.Grade : tbl.Grade,
                SetType = tbl.SetType,
                PartsType = tbl.PartsType,
                AttackType = tbl.AttackType,
                Level = a.Level,
                MaxLevel = tbl.MaxLevel > 0 ? tbl.MaxLevel : 10,
                EquipCharacterId = m.EquipCharacterId,
                IsActive = a.IsActive,
                IsLock = m.IsLock
            };
            if (a.MainOption != null)
            {
                snap.MainOption = new ArtifactOptionSnapshot
                {
                    StatsType = a.MainOption.StatsType,
                    CalculationType = a.MainOption.CalculationType,
                    Value = a.MainOption.Value,
                    GrowthValue = a.MainOption.GrowthValue
                };
            }
            if (a.SubOption != null)
            {
                for (int i = 0; i < a.SubOption.Count; i++)
                {
                    var so = a.SubOption[i];
                    if (so == null) continue;
                    snap.SubOptions.Add(new ArtifactOptionSnapshot
                    {
                        StatsType = so.StatsType,
                        CalculationType = so.CalculationType,
                        Value = so.Value,
                        GrowthValue = so.GrowthValue
                    });
                }
            }
            if (checkUpgradeAffordability && snap.IsActive && snap.Level < snap.MaxLevel)
            {
                int cost;
                snap.CanAffordNextUpgrade = CanAffordArtifactUpgrade(tbl, snap.Level, out cost, extraCrystals);
                snap.NextUpgradeManaCost = cost;
            }
            return snap;
        }

        public static List<ArtifactSnapshot> GetInventorySnapshots(bool checkUpgradeAffordability, long extraCrystals = 0L)
        {
            var result = new List<ArtifactSnapshot>();
            try
            {
                var list = Call("dataArtifacts", null) as IList<LifeActionManagementArtifactInfo>;
                if (list == null) return result;
                for (int i = 0; i < list.Count; i++)
                {
                    var snap = ToArtifactSnapshot(list[i], checkUpgradeAffordability, extraCrystals);
                    if (snap != null) result.Add(snap);
                }
            }
            catch { }
            return result;
        }

        public static List<ArtifactSnapshot> GetEquippedArtifacts(int charId, bool checkUpgradeAffordability, long extraCrystals = 0L)
        {
            var result = new List<ArtifactSnapshot>();
            if (charId <= 0) return result;
            try
            {
                var chMgmt = Call("dataGetCharMgmt", null, charId) as LifeActionCharacterManagementInfo;
                if (chMgmt != null && chMgmt.EquippedArtifact != null)
                {
                    for (int i = 0; i < chMgmt.EquippedArtifact.Count; i++)
                    {
                        var snap = ToArtifactSnapshot(chMgmt.EquippedArtifact[i], checkUpgradeAffordability, extraCrystals);
                        if (snap != null)
                        {
                            snap.EquipCharacterId = charId;
                            result.Add(snap);
                        }
                    }
                }
            }
            catch { }
            return result;
        }

        public static bool HasStaminaSetEquipped(int charId)
        {
            var eq = GetEquippedArtifacts(charId, false);
            bool p1 = false, p2 = false, p3 = false;
            for (int i = 0; i < eq.Count; i++)
            {
                if (eq[i].SetType != LoopRules.StaminaSetType) continue;
                if (eq[i].PartsType == 1) p1 = true;
                else if (eq[i].PartsType == 2) p2 = true;
                else if (eq[i].PartsType == 3) p3 = true;
            }
            return p1 && p2 && p3;
        }

        public static bool UpgradeSkillAsync(int charId, int skillGroupId, Action<bool> onComplete)
        {
            try
            {
                Action<LifeActionSkillUpgradeResponse> cb = resp =>
                {
                    try { onComplete?.Invoke(resp != null); } catch { }
                };
                Call("dataUpgradeSkill", null, charId, skillGroupId, cb);
                return true;
            }
            catch { return false; }
        }

        public static bool EquipArtifactAsync(long artifactInstanceId, int charId, Action<bool> onComplete)
        {
            return EquipArtifactAsync(artifactInstanceId, charId, false, onComplete);
        }

        public static bool EquipArtifactAsync(long artifactInstanceId, int charId, bool unequipFromOtherFirst, Action<bool> onComplete)
        {
            try
            {
                Action<LifeActionArtifactEquipResponse> equipCb = resp =>
                {
                    try { onComplete?.Invoke(resp != null); } catch { }
                };
                if (unequipFromOtherFirst)
                {
                    Action<LifeActionArtifactUnequipResponse> unequipCb = unequipResp =>
                    {
                        if (unequipResp == null)
                        {
                            try { onComplete?.Invoke(false); } catch { }
                            return;
                        }
                        try
                        {
                            Call("dataEquipArtifact", null, artifactInstanceId, charId, equipCb);
                        }
                        catch
                        {
                            try { onComplete?.Invoke(false); } catch { }
                        }
                    };
                    Call("dataUnequipArtifact", null, artifactInstanceId, unequipCb);
                    return true;
                }
                Call("dataEquipArtifact", null, artifactInstanceId, charId, equipCb);
                return true;
            }
            catch { return false; }
        }

        public static bool UpgradeArtifactAsync(long artifactInstanceId, int count, Action<bool> onComplete)
        {
            try
            {
                Action<LifeActionArtifactUpgradeResponse> cb = resp =>
                {
                    try { onComplete?.Invoke(resp != null); } catch { }
                };
                Call("dataUpgradeArtifact", null, artifactInstanceId, count, cb);
                return true;
            }
            catch { return false; }
        }

        public static bool SplitArtifactsAsync(IEnumerable<long> artifactInstanceIds, Action<bool> onComplete)
        {
            try
            {
                Action<LifeActionArtifactSplitResponse> cb = resp =>
                {
                    try { onComplete?.Invoke(resp != null); } catch { }
                };
                Call("dataSplitArtifacts", null, artifactInstanceIds, cb);
                return true;
            }
            catch { return false; }
        }

        public static bool CanAffordArtifactCombine(IList<long> tripleIds, long extraCrystals, out int priceCount)
        {
            priceCount = LoopRules.DefaultCombineCrystalCost;
            if (tripleIds == null || tripleIds.Count != 3) return false;
            try
            {
                var list = Call("dataArtifacts", null) as IList<LifeActionManagementArtifactInfo>;
                if (list == null || list.Count < 3) return false;
                var matched = new List<LifeActionManagementArtifactInfo>(3);
                for (int k = 0; k < 3; k++)
                {
                    long wantId = tripleIds[k];
                    LifeActionManagementArtifactInfo found = null;
                    for (int i = 0; i < list.Count; i++)
                    {
                        var m = list[i];
                        if (m != null && m.Artifact != null && m.Artifact.ArtifactInstanceId == wantId)
                        {
                            found = m;
                            break;
                        }
                    }
                    if (found == null || !found.Artifact.IsActive || found.IsLock || found.EquipCharacterId > 0 || found.Artifact.Level > 0 || found.Artifact.Grade >= 3)
                        return false;
                    matched.Add(found);
                }
                var tbl = Call("tableArtifactCombine", null, (IList<LifeActionManagementArtifactInfo>)matched) as LifeActionArtifactCombineTable;
                if (tbl == null) return false;
                priceCount = tbl.CombinePriceCount;
                if (tbl.CombinePriceCount <= 0) return true;
                long stock = GetUpgradeItemStock(tbl.CombinePriceType, tbl.CombinePriceId);
                if (tbl.CombinePriceType == 73 && extraCrystals > 0)
                    stock += extraCrystals;
                return stock >= tbl.CombinePriceCount;
            }
            catch { return false; }
        }

        public static bool CombineArtifactsAsync(IEnumerable<long> artifactInstanceIds, Action<bool> onComplete)
        {
            try
            {
                Action<LifeActionArtifactCombineResponse> cb = resp =>
                {
                    try { onComplete?.Invoke(resp != null); } catch { }
                };
                Call("dataCombineArtifacts", null, artifactInstanceIds, cb);
                return true;
            }
            catch { return false; }
        }

        public static int GetSelectedCharacterId(AvatarActionMonsterHuntUI prep)
        {
            if (prep != null && prep.gameObject.activeInHierarchy)
            {
                try
                {
                    int selIdx = (dSelectedCharIndex ?? (dSelectedCharIndex = MakeGetter<AvatarActionMonsterHuntUI, int>("SelectedCharIndex")))(prep);
                    var ch = prep.GetCharData(selIdx);
                    if (ch != null) return ch.Id;
                }
                catch { }
            }
            var bi = BattleInfo();
            if (bi != null && bi.CharacterId > 0) return bi.CharacterId;
            var mgmt = MgmtStatus();
            return mgmt == null ? 101 : Math.Max(101, mgmt.LastCharacterId);
        }

        public static Dictionary<int, SpawnDropMeta> BuildSpawnDropMeta()
        {
            var map = new Dictionary<int, SpawnDropMeta>();
            var bi = BattleInfo();
            if (bi == null || bi.SpawnInfo == null) return map;
            for (int i = 0; i < bi.SpawnInfo.Count; i++)
            {
                var sp = bi.SpawnInfo[i];
                if (sp == null) continue;
                var meta = new SpawnDropMeta();
                if (sp.RewardInfo != null)
                {
                    for (int j = 0; j < sp.RewardInfo.Count; j++)
                    {
                        var r = sp.RewardInfo[j];
                        if (r.ItemType == 73) meta.CrystalTotal += r.ItemCount;
                        else if (r.ItemType == 74)
                        {
                            meta.ArtifactCount += Math.Max(1, r.ItemCount);
                            int grade = GetArtifactGrade(r.ItemId);
                            if (grade >= 3) meta.HasLegendary = true;
                            else if (grade == 2) meta.HasUnique = true;
                        }
                    }
                }
                map[sp.SpawnIndex] = meta;
            }
            return map;
        }

        // --- FieldEventRunner & Runtime Contexts ---
        public static FieldEventRunner GetRunner()
        {
            try
            {
                var gfm = (dGfmInstance ?? (dGfmInstance = MakeStaticGetter<GameFieldManager, GameFieldManager>("Instance")))();
                return gfm == null ? null : (dGfmRunner ?? (dGfmRunner = MakeGetter<GameFieldManager, FieldEventRunner>("FieldEventRunner")))(gfm);
            }
            catch { return null; }
        }

        public static bool IsRunnerActive(FieldEventRunner runner)
        {
            if (runner == null) return false;
            try
            {
                return (dRunnerInitialized ?? (dRunnerInitialized = MakeGetter<FieldEventRunner, bool>("IsInitialized")))(runner)
                    && (dRunnerRunning ?? (dRunnerRunning = MakeGetter<FieldEventRunner, bool>("IsRunning")))(runner);
            }
            catch { return false; }
        }

        static object GetTickContext(FieldEventRunner runner, object[] typeArg)
        {
            if (runner == null || typeArg == null) return null;
            try
            {
                if (mGetTickBase == null)
                    mGetTickBase = typeof(FieldEventRunner).GetMethods(All).First(m => m.Name == "GetTickBase" && !m.IsGenericMethod && m.GetParameters().Length == 1);
                return mGetTickBase.Invoke(runner, typeArg);
            }
            catch { return null; }
        }

        public static LifeActionMasterInfo GetMasterInfo(FieldEventRunner runner)
        {
            if (aMasterCtx == null) { tMasterCtx = BoundType("masterCtxType"); aMasterCtx = new object[] { tMasterCtx }; }
            var ctx = GetTickContext(runner, aMasterCtx);
            if (ctx == null) return null;
            try { return Call0(Bound("masterInfoGetter"), ctx) as LifeActionMasterInfo; }
            catch { return null; }
        }

        public static IDictionary GetCombatEntities(FieldEventRunner runner)
        {
            if (aCombatCtx == null) { tCombatCtx = BoundType("combatCtxType"); aCombatCtx = new object[] { tCombatCtx }; }
            var ctx = GetTickContext(runner, aCombatCtx);
            if (ctx == null) return null;
            try
            {
                if (fCombatEntities == null) fCombatEntities = BoundFieldInfo(tCombatCtx, "combatEntitiesField");
                return fCombatEntities.GetValue(ctx) as IDictionary;
            }
            catch { return null; }
        }

        public static Dictionary<int, LifeActionControllerBase> GetCombatControllers(FieldEventRunner runner)
        {
            if (aCombatCtx == null) { tCombatCtx = BoundType("combatCtxType"); aCombatCtx = new object[] { tCombatCtx }; }
            var ctx = GetTickContext(runner, aCombatCtx);
            if (ctx == null) return null;
            try
            {
                if (fCombatControllers == null) fCombatControllers = BoundFieldInfo(tCombatCtx, "combatControllersField");
                return fCombatControllers.GetValue(ctx) as Dictionary<int, LifeActionControllerBase>;
            }
            catch { return null; }
        }

        public static List<LifeActionIndicator> GetActiveIndicators(LifeActionEntityViewController entityView)
        {
            if (entityView == null) return null;
            try
            {
                if (fEvcIndCtrl == null) fEvcIndCtrl = BoundFieldInfo(typeof(LifeActionEntityViewController), "entityViewIndicatorCtrlField");
                var indCtrl = fEvcIndCtrl.GetValue(entityView) as LifeActionIndicatorController;
                if (indCtrl == null) return null;
                if (fIndList == null) fIndList = BoundFieldInfo(typeof(LifeActionIndicatorController), "indicatorListField");
                return fIndList.GetValue(indCtrl) as List<LifeActionIndicator>;
            }
            catch { return null; }
        }

        public static List<LifeActionRewardItem> GetActiveRewardItems(LifeActionRewardItemViewController rewardView)
        {
            if (rewardView == null) return null;
            try
            {
                if (fRwcItemList == null) fRwcItemList = BoundFieldInfo(typeof(LifeActionRewardItemViewController), "rewardItemListField");
                return fRwcItemList.GetValue(rewardView) as List<LifeActionRewardItem>;
            }
            catch { return null; }
        }

        public static int EntityId(object entity)
        {
            if (entity == null) return 0;
            if (mEntityId == null) mEntityId = Bound("entityId");
            return (int)Call0(mEntityId, entity);
        }

        public static int EntityHp(object entity)
        {
            if (entity == null) return 0;
            if (mEntityHp == null) mEntityHp = Bound("entityHp");
            return (int)Call0(mEntityHp, entity);
        }

        public static int EntityMaxHp(object entity)
        {
            if (entity == null) return 0;
            if (mEntityMaxHp == null) mEntityMaxHp = Bound("entityMaxHp");
            return (int)Call0(mEntityMaxHp, entity);
        }

        public static int EntityType(object entity)
        {
            if (entity == null) return 99;
            if (mEntityType == null) mEntityType = Bound("entityType");
            return Convert.ToInt32(Call0(mEntityType, entity));
        }

        public static double EntityMoveSpeed(object entity, double fallback = 0.0)
        {
            if (entity == null) return fallback;
            try
            {
                if (mEntityGetStat == null) mEntityGetStat = Bound("entityGetStat");
                if (aStatMoveSpeed == null)
                {
                    if (tStatTypeEnum == null) tStatTypeEnum = BoundType("statTypeEnumType");
                    aStatMoveSpeed = new[] { Enum.ToObject(tStatTypeEnum, int.Parse(Bindings.Names["statMoveSpeed"])) };
                }
                double v = Convert.ToDouble(mEntityGetStat.Invoke(entity, aStatMoveSpeed));
                return v > 0.1 ? v : fallback;
            }
            catch { return fallback; }
        }

        public static double EntityAttackSpeed(object entity, double fallback = 1.0)
        {
            if (entity == null) return fallback;
            try
            {
                if (mEntityGetStat == null) mEntityGetStat = Bound("entityGetStat");
                if (aStatAttackSpeed == null)
                {
                    if (tStatTypeEnum == null) tStatTypeEnum = BoundType("statTypeEnumType");
                    aStatAttackSpeed = new[] { Enum.ToObject(tStatTypeEnum, int.Parse(Bindings.Names["statAttackSpeed"])) };
                }
                double v = Convert.ToDouble(mEntityGetStat.Invoke(entity, aStatAttackSpeed));
                return v > 0.1 ? v : fallback;
            }
            catch { return fallback; }
        }

        public static bool CanPlayerDash(FieldEventRunner runner)
        {
            if (aCombatCtx == null) { tCombatCtx = BoundType("combatCtxType"); aCombatCtx = new object[] { tCombatCtx }; }
            var ctx = GetTickContext(runner, aCombatCtx);
            if (ctx == null) return true;
            try
            {
                if (mCombatCanPlayerDash == null) mCombatCanPlayerDash = Bound("combatCanPlayerDash");
                return (bool)Call0(mCombatCanPlayerDash, ctx);
            }
            catch { return true; }
        }

        public static double PlayerStamina(object playerEntity)
        {
            if (playerEntity == null) return 0;
            try
            {
                if (mPlayerStamina == null) mPlayerStamina = Bound("playerStamina");
                return Convert.ToDouble(Call0(mPlayerStamina, playerEntity));
            }
            catch { return 300; }
        }

        public static double PlayerMaxStamina(object playerEntity)
        {
            if (playerEntity == null) return 300;
            try
            {
                if (mPlayerMaxStamina == null) mPlayerMaxStamina = Bound("playerMaxStamina");
                return Convert.ToDouble(Call0(mPlayerMaxStamina, playerEntity));
            }
            catch { return 300; }
        }

        static object[] GetSkillSlotArg(int slot)
        {
            var arr = SkillSlotArgs[slot];
            if (arr == null)
            {
                if (tSkillSlotEnum == null) tSkillSlotEnum = BoundType("skillSlotEnumType");
                arr = new[] { Enum.ToObject(tSkillSlotEnum, slot) };
                SkillSlotArgs[slot] = arr;
            }
            return arr;
        }

        public static bool CanUseSkill(object playerEntity, int slot)
        {
            if (playerEntity == null || slot < 1 || slot > 3) return false;
            try
            {
                if (mPlayerCanUseSkill == null) mPlayerCanUseSkill = Bound("playerCanUseSkill");
                return (bool)mPlayerCanUseSkill.Invoke(playerEntity, GetSkillSlotArg(slot));
            }
            catch { return false; }
        }

        public static void ClickSkill(LifeActionGameFieldDefaultUI hud, int slot)
        {
            if (hud == null || slot < 1 || slot > 3) return;
            try
            {
                Invoke(hud, "ClickSkillButtonByGamePad", GetSkillSlotArg(slot)[0]);
            }
            catch { }
        }

        public static bool IsMonsterElite(object monsterEntity)
        {
            if (monsterEntity == null) return false;
            try
            {
                if (mMonsterGrade == null) mMonsterGrade = Bound("monsterGrade");
                return Convert.ToInt32(Call0(mMonsterGrade, monsterEntity)) >= 3;
            }
            catch { return false; }
        }

        public static double GetPlayerTornadoRadius(FieldEventRunner runner, int playerEntityId)
        {
            if (aRangeCtx == null) { tRangeCtx = BoundType("rangeCtxType"); aRangeCtx = new object[] { tRangeCtx }; }
            var rctx = GetTickContext(runner, aRangeCtx);
            if (rctx == null) return 0.0;
            if (fRangeList == null) fRangeList = BoundFieldInfo(tRangeCtx, "rangeListField");
            var list = fRangeList.GetValue(rctx) as IList;
            if (list == null) return 0.0;
            if (mRangeCasterId == null) mRangeCasterId = Bound("rangeCasterId");
            if (mRangeTable == null) mRangeTable = Bound("rangeTable");
            for (int i = 0; i < list.Count; i++)
            {
                var ar = list[i];
                if (ar == null) continue;
                try
                {
                    int caster = (int)Call0(mRangeCasterId, ar);
                    if (caster != playerEntityId) continue;
                    var tbl = Call0(mRangeTable, ar) as LifeActionRangeSkillTable;
                    if (tbl != null && tbl.RangeDuration >= 4.0 && tbl.RangeRadius >= 2.5) return tbl.RangeRadius;
                }
                catch { }
            }
            return 0.0;
        }

        public static bool IsPlayerTornadoActive(FieldEventRunner runner, int playerEntityId)
        {
            return GetPlayerTornadoRadius(runner, playerEntityId) > 0.1;
        }

        sealed class RecentIndicator
        {
            public Hazard Hazard;
            public int GroupId;
            public double HitAt;
            public double ExpireAt;
        }

        static readonly Dictionary<int, RecentIndicator> recentIndicators = new Dictionary<int, RecentIndicator>();
        static readonly HashSet<int> seenIndicators = new HashSet<int>();
        static readonly List<int> expiredIndicatorKeys = new List<int>();
        static readonly HashSet<int> coveredMultiChargeGroups = new HashSet<int>();

        public static void ClearHazardMemory()
        {
            recentIndicators.Clear();
            seenIndicators.Clear();
            expiredIndicatorKeys.Clear();
            coveredMultiChargeGroups.Clear();
        }

        static Vector3 SimulateClampedMove(Vector3 start, Vector3 disp)
        {
            disp.y = 0f;
            float dist = disp.magnitude;
            if (dist < 0.05f) return start;
            Vector3 end = start + disp;
            NavMeshHit hit;
            if (!NavMesh.Raycast(start, end, out hit, NavMesh.AllAreas))
                return end;
            Vector3 pos = hit.position;
            Vector3 n = hit.normal;
            n.y = 0f;
            if (n.sqrMagnitude > 1e-4f)
            {
                n.Normalize();
                Vector3 rem = end - pos;
                rem.y = 0f;
                float intoWall = Vector3.Dot(rem, n);
                if (intoWall < 0f) rem -= n * intoWall;
                pos += n * Math.Min(0.25f, hit.distance * 0.5f);
                if (rem.sqrMagnitude > 0.01f)
                {
                    Vector3 slideEnd = pos + rem;
                    NavMeshHit slideHit;
                    pos = NavMesh.Raycast(pos, slideEnd, out slideHit, NavMesh.AllAreas) ? slideHit.position : slideEnd;
                }
            }
            return pos;
        }

        static void EmitPeriodicMovingCircles(
            List<Hazard> output,
            LifeActionRangeSkillTable tbl,
            Vector3 startPos,
            Vector3 fwd,
            double playerRadius,
            double elapsed,
            double actualDur,
            int startHitCount,
            double baseEta,
            double speedMult,
            double weight,
            string tagPrefix)
        {
            double spd = Math.Max(0.25, speedMult);
            double hitPeriod = tbl.RangeHitPeriod / spd;
            if (hitPeriod <= 0.01) return;
            fwd.y = 0f;
            if (fwd.sqrMagnitude < 1e-6f) fwd = Vector3.forward;
            fwd.Normalize();
            var right = new Vector3(fwd.z, 0f, -fwd.x);
            var moveVec = fwd * (float)tbl.MoveZ + right * (float)tbl.MoveX;
            moveVec.y = 0f;
            double legDist = moveVec.magnitude;
            var moveDir = legDist > 1e-4 ? moveVec / (float)legDist : fwd;

            for (int k = startHitCount; k < startHitCount + 6; k++)
            {
                double hitTime = k * hitPeriod;
                if (hitTime > actualDur + 1e-5) break;
                double hitEta = baseEta + Math.Max(0.0, hitTime - elapsed);
                double travelDist = HazardRules.ComputePeriodicHitTravelDist(legDist, tbl.MoveSpeed, spd, elapsed, hitTime);
                Vector3 hitPos = travelDist > 0.05 ? SimulateClampedMove(startPos, moveDir * (float)travelDist) : startPos;
                output.Add(new Hazard
                {
                    Kind = HazardKind.Sector,
                    Origin = new Point2(hitPos.x, hitPos.z),
                    Forward = new Point2(fwd.x, fwd.z),
                    Radius = tbl.RangeRadius,
                    InflateRadius = playerRadius + 0.52,
                    HalfAngleRad = Math.PI,
                    Eta = hitEta,
                    ActiveUntil = hitEta + 0.14,
                    Weight = weight,
                    Tag = tagPrefix + "-mhit-" + tbl.GroupId
                });
            }
        }

        static void EmitRangeHazard(List<Hazard> output, LifeActionRangeSkillTable tbl, Vector3 pos, Vector3 fwd, double playerRadius, double eta, double activeUntil, double weight, string tagPrefix, double sectorPad = 0.35, double speedMult = 1.0, bool applyOffset = true, bool includeMovement = true)
        {
            int rType = tbl.RangeType;
            double rRad = tbl.RangeRadius;
            if (rRad <= 0.05) return; // Skip zero-radius movement-only dashes (e.g. Boss 5 53123 id=1)
            double rAng = tbl.RangeAngle;
            int rOff = tbl.RangeOffset;
            double mvSpd = includeMovement ? tbl.MoveSpeed * Math.Max(0.25, speedMult) : 0.0;
            double mvX = tbl.MoveX;
            double mvZ = tbl.MoveZ;

            fwd.y = 0f;
            if (fwd.sqrMagnitude < 1e-6f) fwd = Vector3.forward;
            fwd.Normalize();
            // Exact game OffsetHelper: RangeType==0 uses 1.0*rRad, RangeType==1 uses 0.5*rRad
            if (applyOffset && rOff == 1) pos += fwd * (float)(rType == 0 ? rRad : rRad * 0.5);

            Vector3 worldVel = Vector3.zero;
            if (mvSpd > 0.1 && (mvX * mvX + mvZ * mvZ) > 0.01)
            {
                var right = new Vector3(fwd.z, 0f, -fwd.x);
                var moveDir = fwd * (float)mvZ + right * (float)mvX;
                moveDir.y = 0f;
                if (moveDir.sqrMagnitude > 1e-6f)
                    worldVel = moveDir.normalized * (float)mvSpd;
            }

            if (rType == 0 && worldVel.sqrMagnitude > 0.01f && (rAng <= 0 || rAng >= 355))
            {
                output.Add(new Hazard
                {
                    Kind = HazardKind.SweptCircle,
                    Origin = new Point2(pos.x, pos.z),
                    Velocity = new Point2(worldVel.x, worldVel.z),
                    Radius = rRad + playerRadius + 0.45,
                    Eta = eta,
                    ActiveUntil = activeUntil,
                    Weight = weight,
                    Tag = tagPrefix + "-charge-" + tbl.GroupId
                });
            }
            else if (rType == 0)
            {
                output.Add(new Hazard
                {
                    Kind = HazardKind.Sector,
                    Origin = new Point2(pos.x, pos.z),
                    Forward = new Point2(fwd.x, fwd.z),
                    Radius = rRad,
                    InflateRadius = playerRadius + sectorPad,
                    HalfAngleRad = Math.Min(Math.PI, (rAng <= 0 ? 360.0 : rAng) * 0.5 * Math.PI / 180.0),
                    Eta = eta,
                    ActiveUntil = activeUntil,
                    Weight = weight,
                    Tag = tagPrefix + "-sec-" + tbl.GroupId
                });
            }
            else
            {
                double moveWindow = Math.Max(0.0, activeUntil - eta);
                double sweep = worldVel.sqrMagnitude > 0.01f ? Math.Min(moveWindow, 0.55) * mvSpd : 0.0;
                if (sweep > 0.01)
                {
                    var sweepDir = worldVel.normalized;
                    pos += sweepDir * (float)(sweep * 0.5);
                    fwd = sweepDir;
                }
                output.Add(new Hazard
                {
                    Kind = HazardKind.Rectangle,
                    Origin = new Point2(pos.x, pos.z),
                    Forward = new Point2(fwd.x, fwd.z),
                    HalfLength = rRad * 0.5 + sweep * 0.5 + playerRadius + 0.35,
                    HalfWidth = rAng * 0.5 + playerRadius + 0.35,
                    Eta = eta,
                    ActiveUntil = activeUntil,
                    Weight = weight,
                    Tag = tagPrefix + "-rect-" + tbl.GroupId
                });
            }
        }

        static int NextValidPhaseSeq(LifeActionPhaseTable phase, int startIdx)
        {
            if (phase == null || phase.Sequence == null) return 0;
            int idx = Math.Max(0, startIdx);
            while (idx < phase.Sequence.Count && phase.Sequence[idx] <= 0) idx++;
            return idx;
        }

        // Cached classification of a LifeActionRangeSkillTable groupId: bit 1 = >=2 repeating self-circles (53123), bit 2 = >=2 moving full-circles (33122/53124)
        static int ClassifyRangeSkillGroup(int rangeGroupId)
        {
            if (rangeGroupId <= 0) return 0;
            int cached;
            if (RangeGroupChasingKindCache.TryGetValue(rangeGroupId, out cached))
                return cached;
            int flags = 0;
            try
            {
                var rows = Call("tableRangeSkillList", null, rangeGroupId) as IReadOnlyList<LifeActionRangeSkillTable>;
                if (rows != null && rows.Count > 0)
                {
                    int repeatingSelfCircles = 0;
                    int movingFullCircles = 0;
                    for (int i = 0; i < rows.Count; i++)
                    {
                        var r = rows[i];
                        if (r == null || r.RangeRadius <= 0.05) continue;
                        bool fullCircle = r.RangeType == 0 && (r.RangeAngle <= 0 || r.RangeAngle >= 355);
                        if (!fullCircle) continue;
                        bool moves = r.MoveSpeed > 0.1 && (r.MoveX != 0 || r.MoveZ != 0);
                        if (moves) movingFullCircles++;
                        else if (r.RangeOffset == 0) repeatingSelfCircles++;
                    }
                    if (repeatingSelfCircles >= 2) flags |= 1;
                    if (movingFullCircles >= 2) flags |= 2;
                }
            }
            catch
            {
                // Safe fallback if table lookup ever fails: never classify unknown Skill_Special as multi-charge
                flags = 1;
            }
            RangeGroupChasingKindCache[rangeGroupId] = flags;
            return flags;
        }

        static bool IsPhaseSlotChasingAura(LifeActionPhaseTable phase, int idx)
        {
            if (phase == null || idx < 0) return false;
            if (phase.RangeSkillGroupId == null || idx >= phase.RangeSkillGroupId.Count || phase.RangeSkillGroupId[idx] <= 0)
                return false;
            int rgid = phase.RangeSkillGroupId[idx];
            bool isMoveActiveZero = phase.IsMoveActive != null && idx < phase.IsMoveActive.Count && phase.IsMoveActive[idx] == 0;
            bool isSpecialAction = phase.SkillAction != null && idx < phase.SkillAction.Count
                && string.Equals(phase.SkillAction[idx], "Skill_Special", StringComparison.Ordinal);
            if (!isMoveActiveZero && !isSpecialAction) return false;
            int flags = ClassifyRangeSkillGroup(rgid);
            return HazardRules.IsChasingAuraOrMultiChargeSlot(
                isMoveActiveZero,
                isSpecialAction,
                repeatingSelfCircleCount: (flags & 1) != 0 ? 2 : 0,
                movingFullCircleCount: (flags & 2) != 0 ? 2 : 0);
        }

        static LifeActionPhaseTable SelectPhaseForHp(IReadOnlyList<LifeActionPhaseTable> phases, int hpPct)
        {
            if (phases == null || phases.Count == 0) return null;
            LifeActionPhaseTable best = null;
            for (int i = 0; i < phases.Count; i++)
            {
                var p = phases[i];
                if (p == null) continue;
                if (hpPct <= p.HpCondition && (best == null || p.HpCondition < best.HpCondition))
                    best = p;
            }
            return best ?? phases[phases.Count - 1];
        }

        static double PredictBossUpcomingChasingAuraEta(object ent, bool isSkillInProgress, bool curSkillIsChasingAura, double srElapsed, double srSpeedMult)
        {
            if (ent == null || curSkillIsChasingAura) return double.PositiveInfinity;
            try
            {
                var entType = ent.GetType();
                if (fMonsterPhases == null)
                {
                    fMonsterPhases = BoundFieldInfo(entType, "monsterPhasesField");
                    fMonsterCurPhase = BoundFieldInfo(entType, "monsterCurPhaseField");
                    fMonsterSeqIdx = BoundFieldInfo(entType, "monsterSeqIdxField");
                    fMonsterNextSeqDelay = BoundFieldInfo(entType, "monsterNextSeqDelayField");
                }
                var phases = fMonsterPhases.GetValue(ent) as IReadOnlyList<LifeActionPhaseTable>;
                if (phases == null || phases.Count == 0) return double.PositiveInfinity;
                var curPhase = fMonsterCurPhase.GetValue(ent) as LifeActionPhaseTable;
                int seqIdx = (int)fMonsterSeqIdx.GetValue(ent);
                double nextDelay = (double)fMonsterNextSeqDelay.GetValue(ent);

                int hp = EntityHp(ent);
                int maxHp = EntityMaxHp(ent);
                int hpPct = maxHp > 0 ? (int)(100L * hp / maxHp) : 100;
                var hpPhase = SelectPhaseForHp(phases, hpPct);

                if (isSkillInProgress)
                {
                    var activePhase = curPhase ?? hpPhase;
                    if (activePhase == null || activePhase.Sequence == null || activePhase.Sequence.Count == 0)
                        return double.PositiveInfinity;
                    int curSlot = Math.Max(0, Math.Min(seqIdx, activePhase.Sequence.Count - 1));
                    double actionDur = activePhase.SkillActionTime != null && curSlot < activePhase.SkillActionTime.Count ? activePhase.SkillActionTime[curSlot] : 0.0;
                    double postDelay = activePhase.NextSequenceDelay != null && curSlot < activePhase.NextSequenceDelay.Count ? activePhase.NextSequenceDelay[curSlot] : 0.0;
                    double spd = Math.Max(0.25, srSpeedMult);
                    double curRem = Math.Max(0.0, (actionDur - srElapsed) / spd);
                    double postDelaySec = Math.Max(0.0, postDelay / spd);

                    LifeActionPhaseTable nextPhase;
                    int nextSlot;
                    if (hpPhase != null && hpPhase != activePhase)
                    {
                        nextPhase = hpPhase;
                        nextSlot = NextValidPhaseSeq(nextPhase, 0);
                    }
                    else
                    {
                        int cand = NextValidPhaseSeq(activePhase, curSlot + 1);
                        if (cand >= activePhase.Sequence.Count)
                        {
                            nextPhase = hpPhase ?? activePhase;
                            nextSlot = NextValidPhaseSeq(nextPhase, 0);
                        }
                        else
                        {
                            nextPhase = activePhase;
                            nextSlot = cand;
                        }
                    }
                    bool nextIsAura = IsPhaseSlotChasingAura(nextPhase, nextSlot);
                    return HazardRules.ComputeUpcomingChasingAuraEta(nextIsAura, postDelaySec, curRem, false);
                }
                else
                {
                    LifeActionPhaseTable nextPhase;
                    int nextSlot;
                    if (hpPhase != null && hpPhase != curPhase)
                    {
                        nextPhase = hpPhase;
                        nextSlot = NextValidPhaseSeq(nextPhase, 0);
                    }
                    else
                    {
                        nextPhase = curPhase ?? hpPhase;
                        nextSlot = NextValidPhaseSeq(nextPhase, seqIdx);
                        if (nextPhase != null && nextPhase.Sequence != null && nextSlot >= nextPhase.Sequence.Count)
                            nextSlot = NextValidPhaseSeq(nextPhase, 0);
                    }
                    bool nextIsAura = IsPhaseSlotChasingAura(nextPhase, nextSlot);
                    // Also anticipate crossing the 80% HP phase threshold within 2% HP when not casting
                    if (!nextIsAura && hpPct > 80 && hpPct <= 82)
                    {
                        var phase80 = SelectPhaseForHp(phases, 80);
                        if (phase80 != null && phase80 != nextPhase && IsPhaseSlotChasingAura(phase80, NextValidPhaseSeq(phase80, 0)))
                            return Math.Max(0.25, nextDelay);
                    }
                    return HazardRules.ComputeUpcomingChasingAuraEta(nextIsAura, nextDelay, 0.0, false);
                }
            }
            catch { return double.PositiveInfinity; }
        }

        public static void CollectHazards(
            FieldEventRunner runner,
            int playerEntityId,
            Vector3 playerPos3,
            double playerHpRatio,
            double playerRadius,
            Dictionary<int, LifeActionControllerBase> controllers,
            IDictionary entities,
            LifeActionEntityViewController entityView,
            List<Hazard> output,
            out double incomingTargetHitEta,
            out bool incomingTargetHitFromBoss,
            out double targetChasingAuraRadius,
            out double targetChasingAuraSpeed,
            out bool hasChasingAuraLunge,
            out Point2 targetChasingAuraLungeEnd,
            out double upcomingChasingAuraEta,
            out bool targetMovingChargeActive)
        {
            output.Clear();
            seenIndicators.Clear();
            coveredMultiChargeGroups.Clear();
            incomingTargetHitEta = double.PositiveInfinity;
            incomingTargetHitFromBoss = false;
            targetChasingAuraRadius = 0.0;
            targetChasingAuraSpeed = 0.0;
            hasChasingAuraLunge = false;
            targetChasingAuraLungeEnd = new Point2(0, 0);
            upcomingChasingAuraEta = double.PositiveInfinity;
            targetMovingChargeActive = false;
            double bossTargetEta = double.PositiveInfinity;
            double otherTargetEta = double.PositiveInfinity;
            double now = Time.realtimeSinceStartup;

            // 1. Visual telegraph indicators (ZERO FindObjectsOfType: read directly from IndicatorController's active list!)
            //    Scale animation-time elapsed/duration by each indicator's exact AttackSpeed multiplier (e.g. 1.25x Hard, 1.875x Hard+53111).
            IList<LifeActionIndicator> indicators = GetActiveIndicators(entityView);
            if (indicators == null) indicators = UnityEngine.Object.FindObjectsOfType<LifeActionIndicator>();
            if (indicators != null && indicators.Count > 0)
            {
                if (fIndicatorTable == null) fIndicatorTable = BoundFieldInfo(typeof(LifeActionIndicator), "indicatorTableField");
                if (fIndicatorElapsed == null) fIndicatorElapsed = BoundFieldInfo(typeof(LifeActionIndicator), "indicatorElapsedField");
                if (fIndicatorSpeedMult == null) fIndicatorSpeedMult = BoundFieldInfo(typeof(LifeActionIndicator), "indicatorSpeedMultField");
                if (dIndicatorIsExpired == null) dIndicatorIsExpired = MakeGetter<LifeActionIndicator, bool>("IsExpired");
                if (dIndicatorCasterIdx == null) dIndicatorCasterIdx = MakeGetter<LifeActionIndicator, int>("CasterEntityIndex");
                for (int i = 0; i < indicators.Count; i++)
                {
                    var ind = indicators[i];
                    if (ind == null || !ind.gameObject.activeInHierarchy || dIndicatorIsExpired(ind)) continue;
                    try
                    {
                        if (dIndicatorCasterIdx(ind) == playerEntityId) continue;
                        var tbl = fIndicatorTable.GetValue(ind) as LifeActionIndicatorUITable;
                        if (tbl == null) continue;
                        double elapsed = (double)fIndicatorElapsed.GetValue(ind);
                        double indSpeedMult = Math.Max(0.25, Convert.ToDouble(fIndicatorSpeedMult.GetValue(ind)));
                        int rType = tbl.RangeType;
                        double rRad = tbl.RangeRadius;
                        double rAng = tbl.RangeAngle;
                        double dur = tbl.Duration;
                        int gid = tbl.GroupId;

                        var pos = ind.transform.position;
                        var fwd = ind.transform.forward;
                        fwd.y = 0f;
                        if (fwd.sqrMagnitude < 1e-6f) fwd = Vector3.forward;
                        fwd.Normalize();

                        double eta, activeUntil;
                        HazardRules.ComputeIndicatorTiming(dur, elapsed, indSpeedMult, out eta, out activeUntil);
                        Hazard hz;
                        if (rType == 0)
                        {
                            hz = new Hazard
                            {
                                Kind = HazardKind.Sector,
                                Origin = new Point2(pos.x, pos.z),
                                Forward = new Point2(fwd.x, fwd.z),
                                Radius = rRad,
                                InflateRadius = playerRadius + 0.30,
                                HalfAngleRad = Math.Min(Math.PI, rAng * 0.5 * Math.PI / 180.0 + 0.04),
                                Eta = eta,
                                ActiveUntil = activeUntil,
                                Weight = 3.0,
                                Tag = "ind-sec-" + gid
                            };
                        }
                        else
                        {
                            bool isChargeLane = rRad >= 6.0;
                            double extraW = isChargeLane ? 1.05 : 0.55;
                            // Charging Boss skills (23122/23123/33121/33122/53124) telegraph a forward
                            // rangeOffset=1 rectangle, then spawn a rangeOffset=0 circle/box centered on
                            // the Boss that hits up to 3.2m BEHIND the Boss on frame 0!
                            double backPad = isChargeLane ? 3.20 : 0.45;
                            double frontPad = 0.55;
                            double shiftBack = (backPad - frontPad) * 0.5;
                            var rectCenter = pos - fwd * (float)shiftBack;
                            hz = new Hazard
                            {
                                Kind = HazardKind.Rectangle,
                                Origin = new Point2(rectCenter.x, rectCenter.z),
                                Forward = new Point2(fwd.x, fwd.z),
                                HalfLength = rRad * 0.5 + (backPad + frontPad) * 0.5 + playerRadius,
                                HalfWidth = rAng * 0.5 + playerRadius + extraW,
                                Eta = eta,
                                ActiveUntil = activeUntil,
                                Weight = 3.4,
                                Tag = "ind-rect-" + gid
                            };
                        }
                        output.Add(hz);
                        int iid = ind.GetInstanceID();
                        seenIndicators.Add(iid);
                        recentIndicators[iid] = new RecentIndicator
                        {
                            Hazard = hz,
                            GroupId = gid,
                            HitAt = now + eta,
                            ExpireAt = now + activeUntil
                        };
                    }
                    catch { }
                }
            }

            // Emit lingering afterimage hazards during the dark gap & strike window after an indicator expires
            if (recentIndicators.Count > 0)
            {
                expiredIndicatorKeys.Clear();
                foreach (var kv in recentIndicators)
                {
                    if (now >= kv.Value.ExpireAt)
                    {
                        expiredIndicatorKeys.Add(kv.Key);
                        continue;
                    }
                    if (seenIndicators.Contains(kv.Key)) continue;
                    var h = kv.Value.Hazard;
                    output.Add(new Hazard
                    {
                        Kind = h.Kind,
                        Origin = h.Origin,
                        Forward = h.Forward,
                        Velocity = h.Velocity,
                        Radius = h.Radius,
                        InflateRadius = h.InflateRadius,
                        HalfAngleRad = h.HalfAngleRad,
                        HalfLength = h.HalfLength,
                        HalfWidth = h.HalfWidth,
                        Eta = Math.Max(0, kv.Value.HitAt - now),
                        ActiveUntil = Math.Max(0.15, kv.Value.ExpireAt - now),
                        Weight = h.Weight,
                        Tag = h.Tag + "-linger"
                    });
                }
                for (int i = 0; i < expiredIndicatorKeys.Count; i++)
                    recentIndicators.Remove(expiredIndicatorKeys[i]);
            }

            // 2. Active enemy range skills (Boss 5 53123 aura, moving charge circles 23122/33121/33122/53124, elite AoEs)
            if (aRangeCtx == null) { tRangeCtx = BoundType("rangeCtxType"); aRangeCtx = new object[] { tRangeCtx }; }
            var rctx = GetTickContext(runner, aRangeCtx);
            if (rctx != null)
            {
                if (fRangeList == null) fRangeList = BoundFieldInfo(tRangeCtx, "rangeListField");
                var rangeList = fRangeList.GetValue(rctx) as IList;
                if (rangeList != null && rangeList.Count > 0)
                {
                    if (mRangeCasterId == null) mRangeCasterId = Bound("rangeCasterId");
                    if (mRangeTable == null) mRangeTable = Bound("rangeTable");
                    if (mRangePos == null) mRangePos = Bound("rangePos");
                    if (mRangeForward == null) mRangeForward = Bound("rangeForward");
                    if (mRangeElapsed == null) mRangeElapsed = Bound("rangeElapsed");
                    if (mRangeDuration == null) mRangeDuration = Bound("rangeDuration");
                    if (fRangeHitCount == null && rangeList[0] != null) fRangeHitCount = BoundFieldInfo(rangeList[0].GetType(), "rangeHitCountField");
                    for (int i = 0; i < rangeList.Count; i++)
                    {
                        var ar = rangeList[i];
                        if (ar == null) continue;
                        try
                        {
                            int caster = (int)Call0(mRangeCasterId, ar);
                            if (caster == playerEntityId) continue;
                            var tbl = Call0(mRangeTable, ar) as LifeActionRangeSkillTable;
                            if (tbl == null) continue;
                            if (fRangeHitCount == null) fRangeHitCount = BoundFieldInfo(ar.GetType(), "rangeHitCountField");
                            int hitCount = (int)fRangeHitCount.GetValue(ar);
                            double elapsed = (double)Call0(mRangeElapsed, ar);
                            double actualDur = (double)Call0(mRangeDuration, ar);
                            double speedMult = actualDur > 0.01 && tbl.RangeDuration > 0.01
                                ? Math.Max(0.25, tbl.RangeDuration / actualDur)
                                : 1.0;

                            // Skip stationary single-hit ActiveRanges whose sole frame-0 hit check already fired
                            // (e.g. Boss 5 53121/53122/53123 corpses lingering 0.20s after impact) so we never burn Dash on dead hitboxes!
                            if (HazardRules.IsSpentStationaryActiveRange(hitCount, tbl.RangeHitPeriod, tbl.MoveSpeed, tbl.MoveX, tbl.MoveZ, actualDur, speedMult))
                                continue;

                            double rem = Math.Max(0.06, actualDur - elapsed);
                            double eta = 0.0;
                            bool isMoving = tbl.MoveSpeed > 0.1 && (tbl.MoveX * tbl.MoveX + tbl.MoveZ * tbl.MoveZ) > 0.01;
                            bool includeMove = isMoving;
                            if (isMoving)
                            {
                                double legDist = Math.Sqrt(tbl.MoveX * tbl.MoveX + tbl.MoveZ * tbl.MoveZ);
                                double legTravelDur = legDist / Math.Max(0.1, tbl.MoveSpeed * speedMult);
                                if (elapsed >= legTravelDur) includeMove = false;
                                else rem = Math.Min(rem, Math.Max(0.06, legTravelDur - elapsed + 0.04));
                                if (tbl.RangeRadius >= 1.5 && entities != null && entities.Contains(caster) && EntityType(entities[caster]) == 2)
                                    targetMovingChargeActive = true;
                            }
                            else if (tbl.RangeHitPeriod > 0.0 && hitCount > 0)
                            {
                                double nextHitAt = hitCount * (tbl.RangeHitPeriod / speedMult);
                                eta = Math.Max(0.0, nextHitAt - elapsed);
                            }

                            Vector3 pos = (Vector3)Call0(mRangePos, ar);
                            Vector3 fwd = (Vector3)Call0(mRangeForward, ar);
                            bool applyOffset = false;
                            // For caster-anchored skills (MoveRange == 0), read live controller transform to avoid 1-frame lag & double-offset.
                            bool isCasterAnchored = tbl.MoveRange == 0 && (tbl.RangeOffset == 0 || tbl.RangeOffset == 1);
                            if (isCasterAnchored && controllers != null && controllers.TryGetValue(caster, out var ctrl) && ctrl != null && ctrl.gameObject.activeInHierarchy)
                            {
                                pos = ctrl.transform.position;
                                fwd = ctrl.transform.forward;
                                applyOffset = true;
                            }
                            bool isPeriodicMovingCircle = isMoving
                                && tbl.RangeHitPeriod > 0.0
                                && tbl.RangeType == 0
                                && (tbl.RangeAngle <= 0 || tbl.RangeAngle >= 355)
                                && tbl.RangeOffset == 0
                                && tbl.RangeRadius > 0.05;
                            if (isPeriodicMovingCircle)
                            {
                                EmitPeriodicMovingCircles(output, tbl, pos, fwd, playerRadius, elapsed, actualDur, hitCount, 0.0, speedMult, 3.8, "range");
                            }
                            else
                            {
                                bool isCasterAura = tbl.RangeOffset == 0 && !isMoving;
                                EmitRangeHazard(output, tbl, pos, fwd, playerRadius, eta, rem, 3.8, "range", isCasterAura && tbl.RangeDuration <= 0.35 ? 0.10 : 0.35, speedMult, applyOffset, includeMove);
                            }
                        }
                        catch { }
                    }
                }
            }

            // 3. Active enemy projectiles in flight (Boss 3 33131/33132, Boss 4 43131, ranged mobs)
            if (aProjCtx == null) { tProjCtx = BoundType("projCtxType"); aProjCtx = new object[] { tProjCtx }; }
            var pctx = GetTickContext(runner, aProjCtx);
            if (pctx != null)
            {
                if (fProjList == null) fProjList = BoundFieldInfo(tProjCtx, "projListField");
                var projList = fProjList.GetValue(pctx) as IList;
                if (projList != null && projList.Count > 0)
                {
                    if (mProjCaster == null) mProjCaster = Bound("projCaster");
                    if (mProjTable == null) mProjTable = Bound("projTable");
                    if (mProjGameObject == null) mProjGameObject = Bound("projGameObject");
                    if (mProjPos == null) mProjPos = Bound("projPos");
                    if (mProjDir == null) mProjDir = Bound("projDir");
                    for (int i = 0; i < projList.Count; i++)
                    {
                        var pr = projList[i];
                        if (pr == null) continue;
                        try
                        {
                            var caster = Call0(mProjCaster, pr);
                            if (caster != null && EntityType(caster) == 0) continue; // player projectile
                            var tbl = Call0(mProjTable, pr) as LifeActionProjectileSkillTable;
                            if (tbl == null) continue;
                            var go = Call0(mProjGameObject, pr) as GameObject;
                            Vector3 pos = go != null && go.activeInHierarchy ? go.transform.position : (Vector3)Call0(mProjPos, pr);
                            Vector3 dir = (Vector3)Call0(mProjDir, pr);
                            if (dir.sqrMagnitude < 1e-6f && go != null) dir = go.transform.forward;
                            dir.y = 0f;
                            if (dir.sqrMagnitude < 1e-6f) continue;
                            dir.Normalize();
                            double speed = Math.Max(2.0, tbl.ProjectileSpeed);
                            double radius = Math.Max(0.45, tbl.RangeRadius) + playerRadius + 0.25;
                            output.Add(new Hazard
                            {
                                Kind = HazardKind.SweptCircle,
                                Origin = new Point2(pos.x, pos.z),
                                Velocity = new Point2(dir.x * speed, dir.z * speed),
                                Radius = radius,
                                Eta = 0.0,
                                ActiveUntil = 1.25,
                                Weight = 3.2,
                                Tag = "proj-" + tbl.GroupId
                            });
                        }
                        catch { }
                    }
                }
            }

            // 4. Live SkillRunner predictive hazards (catches ALL untelegraphed attacks BEFORE they hit or spawn!):
            //    - Untelegraphed TargetSkills (Boss 1 13111, Boss 4 43111, Elites) -> precision Dash i-frame!
            //    - Untelegraphed ProjectileSkills (Boss 3 33131/33132 point-blank fan, Boss 4 43131, ranged mobs) -> firing-lane sidestep!
            //    - Untelegraphed / multi-segment RangeSkills (Boss 5 53123 aura, Boss 3 33121/33122 & Boss 5 53124 zigzags, Elites)!
            if (controllers != null && entities != null)
            {
                if (mEntitySkillRunner == null) mEntitySkillRunner = Bound("entitySkillRunner");
                if (mSrState == null) mSrState = Bound("srState");
                if (mSrTarget == null) mSrTarget = Bound("srTarget");
                if (mSrSpeedMult == null) mSrSpeedMult = Bound("srSpeedMult");

                foreach (var kv in controllers)
                {
                    var mc = kv.Value as LifeActionMonsterController;
                    if (mc == null || !mc.gameObject.activeInHierarchy || !mc.enabled || CtrlIsDead(mc)) continue;
                    int eid = CtrlEntityIndex(mc);
                    if (!entities.Contains(eid)) continue;
                    var ent = entities[eid];
                    if (ent == null) continue;

                    int et = EntityType(ent);
                    bool isBoss = et == 2 || MonsterSpawnIndex(mc) == 9999;
                    Vector3 mp = mc.transform.position;
                    float dx = mp.x - playerPos3.x;
                    float dz = mp.z - playerPos3.z;
                    if (!isBoss && (dx * dx + dz * dz) > 196f) continue; // Ignore distant field mobs (> 14m)

                    try
                    {
                        var sr = Call0(mEntitySkillRunner, ent);
                        bool srRunning = sr != null && Convert.ToInt32(Call0(mSrState, sr)) == 2; // 2 == OnProgress
                        if (!srRunning)
                        {
                            if (isBoss)
                            {
                                double predEta = PredictBossUpcomingChasingAuraEta(ent, false, false, 0.0, EntityAttackSpeed(ent, 1.0));
                                if (predEta < upcomingChasingAuraEta) upcomingChasingAuraEta = predEta;
                            }
                            continue;
                        }

                        var srType = sr.GetType();
                        if (fSrElapsed == null)
                        {
                            fSrElapsed = BoundFieldInfo(srType, "srElapsedField");
                            fSrHasEnemyTarget = BoundFieldInfo(srType, "srHasEnemyTargetField");
                            fSrTargetList = BoundFieldInfo(srType, "srTargetListField");
                            fSrRangeList = BoundFieldInfo(srType, "srRangeListField");
                            fSrProjList = BoundFieldInfo(srType, "srProjListField");
                            fSrTargetIdx = BoundFieldInfo(srType, "srTargetIdxField");
                            fSrRangeIdx = BoundFieldInfo(srType, "srRangeIdxField");
                            fSrProjIdx = BoundFieldInfo(srType, "srProjIdxField");
                        }

                        double elapsed = (double)fSrElapsed.GetValue(sr);
                        double speedMult = Math.Max(0.25, Convert.ToDouble(Call0(mSrSpeedMult, sr)));
                        Vector3 fwd = MonsterForward(mc);
                        fwd.y = 0f;
                        if (fwd.sqrMagnitude < 1e-6f) { fwd = mc.transform.forward; fwd.y = 0f; }
                        if (fwd.sqrMagnitude < 1e-6f) fwd = Vector3.forward;
                        fwd.Normalize();
                        bool entIsChasingAura = false;

                        // 4a. Upcoming RangeSkills (untelegraphed AoEs, multi-pulse chasing auras like Boss 5 53123, & chained zigzag charges like 53124)
                        var rList = fSrRangeList.GetValue(sr) as IReadOnlyList<LifeActionRangeSkillTable>;
                        if (rList != null && rList.Count > 0)
                        {
                            int rIdx = (int)fSrRangeIdx.GetValue(sr);
                            double monsterMoveSpeed = EntityMoveSpeed(ent, isBoss ? 5.5 : 4.0);
                            Point2 fwd2 = new Point2(fwd.x, fwd.z);
                            Vector3 simPos = mp;
                            bool activePreLunge = false;
                            // Account for remaining displacement of the currently-executing moving leg (e.g. 53123 id=1 5m lunge or 53124 leg j-1),
                            // clamped to the Boss Room NavMesh so predicted subsequent legs never drift outside arena walls!
                            if (rIdx > 0 && rIdx <= rList.Count)
                            {
                                var prevTbl = rList[rIdx - 1];
                                if (prevTbl != null && prevTbl.MoveSpeed > 0.1 && (prevTbl.MoveX != 0 || prevTbl.MoveZ != 0))
                                {
                                    double sincePrev = (elapsed - prevTbl.ActionTime) / speedMult;
                                    var remDisp = HazardRules.RemainingSegmentDisplacement(fwd2, prevTbl.MoveX, prevTbl.MoveZ, prevTbl.MoveSpeed, speedMult, sincePrev);
                                    simPos = SimulateClampedMove(simPos, new Vector3((float)remDisp.X, 0f, (float)remDisp.Z));
                                    if (prevTbl.RangeRadius <= 0.05 && remDisp.Length() > 0.25)
                                        activePreLunge = true;
                                    else if (isBoss && prevTbl.RangeRadius >= 1.5)
                                    {
                                        targetMovingChargeActive = true;
                                        if (rList.Count >= 2 && prevTbl.RangeHitPeriod > 0.0 && prevTbl.RangeType == 0)
                                            coveredMultiChargeGroups.Add(prevTbl.GroupId);
                                    }
                                }
                            }
                            int emitted = 0;
                            for (int j = rIdx; j < rList.Count && emitted < 4; j++)
                            {
                                var rTbl = rList[j];
                                if (rTbl == null) continue;
                                double eta = (rTbl.ActionTime - elapsed) / speedMult;
                                bool segMoves = rTbl.MoveSpeed > 0.1 && (rTbl.MoveX != 0 || rTbl.MoveZ != 0);
                                if (!segMoves && emitted >= 2) break;
                                double maxLookahead = segMoves ? 1.65 : (emitted == 0 ? 1.45 : 0.90);
                                if (eta < -0.15) continue;
                                if (eta > maxLookahead) break;
                                if (rTbl.RangeRadius <= 0.05)
                                {
                                    // Movement-only pre-lunge (e.g. Boss 5 53123 id=1: 30*speedMult m/s 5m lunge before whirlwind!)
                                    if (segMoves)
                                    {
                                        var lungeDisp = HazardRules.LocalMoveToWorld(fwd2, rTbl.MoveX, rTbl.MoveZ);
                                        simPos = SimulateClampedMove(simPos, new Vector3((float)lungeDisp.X, 0f, (float)lungeDisp.Z));
                                        activePreLunge = true;
                                    }
                                    continue;
                                }
                                double clampedEta = Math.Max(0.0, eta);
                                double scaledDur = rTbl.RangeDuration > 0.01 ? rTbl.RangeDuration / speedMult : 0.15;
                                double activeUntil;
                                if (segMoves)
                                {
                                    double legDist = Math.Sqrt(rTbl.MoveX * rTbl.MoveX + rTbl.MoveZ * rTbl.MoveZ);
                                    double legDur = legDist / Math.Max(0.1, rTbl.MoveSpeed * speedMult);
                                    activeUntil = Math.Max(clampedEta + 0.12, clampedEta + Math.Min(scaledDur, legDur + 0.06));
                                }
                                else
                                {
                                    activeUntil = Math.Max(0.20, clampedEta + Math.Max(0.12, scaledDur) + 0.08);
                                }
                                // Detect repeating caster-centered full-circle aura (e.g. Boss 5 53123 13-tick whirlwind):
                                // report tight hitbox radius + live Boss MoveSpeed so CombatPlanner kites outside and i-frame dashes accurately!
                                bool isSelfCircle = rTbl.RangeType == 0 && (rTbl.RangeAngle <= 0 || rTbl.RangeAngle >= 355) && rTbl.RangeOffset == 0 && !segMoves;
                                bool isRepeatingAura = false;
                                if (isSelfCircle)
                                {
                                    bool hasNextPulse = j + 1 < rList.Count
                                        && rList[j + 1] != null
                                        && rList[j + 1].RangeRadius > 0.05
                                        && rList[j + 1].RangeOffset == 0
                                        && (rList[j + 1].ActionTime - rTbl.ActionTime) <= 1.05;
                                    bool hasPrevPulse = j > 0
                                        && rList[j - 1] != null
                                        && rList[j - 1].RangeRadius > 0.05
                                        && rList[j - 1].RangeOffset == 0
                                        && (rTbl.ActionTime - rList[j - 1].ActionTime) <= 1.05;
                                    if (hasNextPulse || hasPrevPulse)
                                    {
                                        isRepeatingAura = true;
                                        entIsChasingAura = true;
                                        if (isBoss || (dx * dx + dz * dz) <= 81f)
                                        {
                                            targetChasingAuraRadius = Math.Max(targetChasingAuraRadius, rTbl.RangeRadius);
                                            targetChasingAuraSpeed = Math.Max(targetChasingAuraSpeed, monsterMoveSpeed);
                                            if (activePreLunge && emitted == 0 && clampedEta > 0.25)
                                            {
                                                hasChasingAuraLunge = true;
                                                targetChasingAuraLungeEnd = new Point2(simPos.x, simPos.z);
                                            }
                                        }
                                    }
                                }
                                bool isPredPeriodicMovingCircle = segMoves
                                    && rTbl.RangeHitPeriod > 0.0
                                    && rTbl.RangeType == 0
                                    && (rTbl.RangeAngle <= 0 || rTbl.RangeAngle >= 355)
                                    && rTbl.RangeOffset == 0;
                                if (isPredPeriodicMovingCircle)
                                {
                                    EmitPeriodicMovingCircles(output, rTbl, simPos, fwd, playerRadius, 0.0, scaledDur, 0, clampedEta, speedMult, isBoss ? 3.5 : 2.7, "pred-range");
                                    if (isBoss && rList.Count >= 2 && rTbl.RangeRadius >= 1.5)
                                        coveredMultiChargeGroups.Add(rTbl.GroupId);
                                }
                                else
                                {
                                    EmitRangeHazard(output, rTbl, simPos, fwd, playerRadius, clampedEta, activeUntil, isBoss ? 3.5 : 2.7, "pred-range", isRepeatingAura ? 0.10 : 0.35, speedMult);
                                }
                                if (segMoves)
                                {
                                    if (isBoss && rTbl.RangeRadius >= 1.5 && clampedEta <= 1.20)
                                        targetMovingChargeActive = true;
                                    var stepDisp = HazardRules.LocalMoveToWorld(fwd2, rTbl.MoveX, rTbl.MoveZ);
                                    simPos = SimulateClampedMove(simPos, new Vector3((float)stepDisp.X, 0f, (float)stepDisp.Z));
                                }
                                emitted++;
                            }
                        }

                        if (isBoss && !entIsChasingAura)
                        {
                            double predEta = PredictBossUpcomingChasingAuraEta(ent, true, false, elapsed, speedMult);
                            if (predEta < upcomingChasingAuraEta) upcomingChasingAuraEta = predEta;
                        }

                        // 4b. Upcoming ProjectileSkills (exact firing-lane prediction BEFORE projectile spawns!)
                        var pList = fSrProjList.GetValue(sr) as IReadOnlyList<LifeActionProjectileSkillTable>;
                        if (pList != null && pList.Count > 0)
                        {
                            int pIdx = (int)fSrProjIdx.GetValue(sr);
                            Vector3 centerPos = CtrlWorldCenter(mc);
                            Vector3 right = new Vector3(fwd.z, 0f, -fwd.x);
                            double waveActionTime = double.PositiveInfinity;
                            for (int j = pIdx; j < pList.Count; j++)
                            {
                                var pTbl = pList[j];
                                if (pTbl == null) continue;
                                double eta = (pTbl.ActionTime - elapsed) / speedMult;
                                if (eta < -0.10) continue;
                                if (eta > 1.15) break;
                                // Emit all projectiles belonging to the soonest upcoming wave (e.g. Boss 3 3-way fan)
                                if (double.IsPositiveInfinity(waveActionTime)) waveActionTime = pTbl.ActionTime;
                                else if (Math.Abs(pTbl.ActionTime - waveActionTime) > 0.25) break;

                                Vector3 spawnPos = centerPos
                                    + fwd * (float)pTbl.ProjectileOffsetFront
                                    + right * (float)pTbl.ProjectileOffsetSide;
                                Vector3 dir = Quaternion.Euler(0f, (float)pTbl.ProjectileAngle, 0f) * fwd;
                                dir.y = 0f;
                                if (dir.sqrMagnitude < 1e-6f) dir = fwd;
                                dir.Normalize();

                                double laneLen = Math.Max(2.0, pTbl.ProjectileDistance);
                                double spd = Math.Max(2.0, pTbl.ProjectileSpeed);
                                double rad = Math.Max(0.45, pTbl.RangeRadius) + playerRadius + 0.30;
                                double along = Math.Max(0.0, Vector3.Dot(playerPos3 - spawnPos, dir) - rad);
                                double hitEta = Math.Max(0.0, eta) + along / spd;
                                double activeUntil = Math.Max(0.35, Math.Max(0.0, eta) + laneLen / spd + 0.15);
                                Vector3 laneCenter = spawnPos + dir * (float)(laneLen * 0.5);
                                output.Add(new Hazard
                                {
                                    Kind = HazardKind.Rectangle,
                                    Origin = new Point2(laneCenter.x, laneCenter.z),
                                    Forward = new Point2(dir.x, dir.z),
                                    HalfLength = laneLen * 0.5 + rad,
                                    HalfWidth = rad,
                                    Eta = hitEta,
                                    ActiveUntil = activeUntil,
                                    Weight = isBoss ? 3.3 : 2.5,
                                    Tag = "pred-proj-" + pTbl.GroupId
                                });
                            }
                        }

                        // 4c. Upcoming damaging TargetSkills (guaranteed hit unless Dash i-framed; skips self-buffs via HasEnemyTarget!)
                        if ((bool)fSrHasEnemyTarget.GetValue(sr))
                        {
                            var tList = fSrTargetList.GetValue(sr) as IReadOnlyList<LifeActionTargetSkillTable>;
                            int tIdx = (int)fSrTargetIdx.GetValue(sr);
                            if (tList != null && tIdx < tList.Count)
                            {
                                var srTgt = Call0(mSrTarget, sr);
                                if (srTgt != null && EntityId(srTgt) == playerEntityId)
                                {
                                    double eta = (tList[tIdx].ActionTime - elapsed) / speedMult;
                                    if (eta >= -0.04 && eta <= 0.90)
                                    {
                                        if (isBoss)
                                        {
                                            if (eta < bossTargetEta) bossTargetEta = eta;
                                        }
                                        else
                                        {
                                            if (eta < otherTargetEta) otherTargetEta = eta;
                                        }
                                    }
                                }
                            }
                        }
                    }
                    catch { }
                }
            }

            // Purge crude static indicator rectangles (and their lingering afterimages) for active multi-leg
            // periodic charges (e.g. Boss 5 53124 / Boss 3 33122) whose exact discrete hit circles are already emitted above!
            if (coveredMultiChargeGroups.Count > 0)
            {
                for (int i = output.Count - 1; i >= 0; i--)
                {
                    var tag = output[i].Tag;
                    if (tag == null || !tag.StartsWith("ind-rect-", StringComparison.Ordinal)) continue;
                    foreach (int gid in coveredMultiChargeGroups)
                    {
                        string prefix = "ind-rect-" + gid;
                        if (tag == prefix || tag.StartsWith(prefix + "-", StringComparison.Ordinal))
                        {
                            output.RemoveAt(i);
                            break;
                        }
                    }
                }
                if (recentIndicators.Count > 0)
                {
                    expiredIndicatorKeys.Clear();
                    foreach (var kv in recentIndicators)
                        if (coveredMultiChargeGroups.Contains(kv.Value.GroupId))
                            expiredIndicatorKeys.Add(kv.Key);
                    for (int i = 0; i < expiredIndicatorKeys.Count; i++)
                        recentIndicators.Remove(expiredIndicatorKeys[i]);
                }
            }

            if (bossTargetEta <= otherTargetEta + 0.06 && !double.IsPositiveInfinity(bossTargetEta))
            {
                incomingTargetHitEta = bossTargetEta;
                incomingTargetHitFromBoss = true;
            }
            else if (!double.IsPositiveInfinity(otherTargetEta))
            {
                incomingTargetHitEta = otherTargetEta;
                incomingTargetHitFromBoss = false;
            }
            else if (!double.IsPositiveInfinity(bossTargetEta))
            {
                incomingTargetHitEta = bossTargetEta;
                incomingTargetHitFromBoss = true;
            }
        }
    }
}
