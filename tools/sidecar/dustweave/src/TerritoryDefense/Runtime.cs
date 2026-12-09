#nullable disable
using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text;
using BD2.LocalIpc;
using FieldEvent.Common;
using Life.LifeAction;
using Newtonsoft.Json;
using UnityEngine;
using UnityEngine.AI;

namespace Dustweave.TerritoryDefense.Runtime
{
    public sealed class Engine
    {
        MainThread loop;
        Control control = new Control();
        bool handingOff, stopped, faulted, finished, ownsMove;
        string reason = "ready", detail = "";
        bool entryValidated;
        float runStartSince, waitSince, nextControl, nextObserve, nextCombat, nextWrite, nextUi, nextPath;
        float resultShownSince, enteringBattleSince, lastDashClick, lastSkillClick;
        float dismantleStepSince, stuckCheckAt, lootFocusSince;
        Vector3 stuckAnchor;
        float stuckWantedMoveDist, lastCombatTickAt;
        float unstickUntil, unstickCooldownUntil;
        Point2 unstickDir;
        int unstickRetries, stuckRecoveryCount;
        float lastPlayerX, lastPlayerZ;
        double lastTargetDist, lastUpcomingAuraEta = double.PositiveInfinity;
        readonly RaycastHit[] physHits = new RaycastHit[12];

        NavMeshPath navPath;
        long currentBattleId, lastSettledBattleId, lastDefeatBattleId;
        int activeStageId, highestUnlockedStage = 1, progressionStageId;
        int completedRounds, consecutiveDefeats, dismantleCount;
        long sessionCrystals, startManaCrystal = -1;
        int sessionArtifacts, startArtifactCount = -1;
        int artifactCount, slotCap = 500, lootingType;
        long manaCrystal;
        int playerHp, playerMaxHp, bossHp, bossMaxHp;
        double playerStamina, playerMaxStamina;
        int selectedCharacterId = 101;
        string topUiName = "", entryState = "needs-entry", combatAction = "";

        StageEntry[] stages = new StageEntry[0];
        CharEntry[] characters = new CharEntry[0];
        UIBase[] activeUis = new UIBase[0];
        Dictionary<int, SpawnDropMeta> spawnDropMeta = new Dictionary<int, SpawnDropMeta>();
        readonly List<Hazard> hazards = new List<Hazard>();
        readonly List<EnemySnapshot> enemySnapshots = new List<EnemySnapshot>();
        readonly List<LootSnapshot> lootSnapshots = new List<LootSnapshot>();
        readonly HashSet<int> blacklistedLootIds = new HashSet<int>();
        readonly Dictionary<int, float> tempSkippedMobUntil = new Dictionary<int, float>();
        readonly Dictionary<int, int> mobStallFailCounts = new Dictionary<int, int>();
        readonly Dictionary<int, int> fieldEnemyLastHp = new Dictionary<int, int>();
        readonly HashSet<int> fieldSeenEnemyIds = new HashSet<int>();
        readonly List<int> fieldDeadEnemyIds = new List<int>();
        readonly FieldOscillationWatchdog fieldOscillation = new FieldOscillationWatchdog();
        int focusedLootId, focusedMobId, focusedMobHp;
        float focusedMobProgressAt, lastMobUnstickAt;
        int focusedCampId, focusedCampUnsticks, lastFieldMobCount = -1;
        float focusedCampProgressAt, lastFieldKillAt;
        double focusedCampBestDist = double.PositiveInfinity;

        LifeActionBossRoom bossRoomObj;
        GameObject bossOnEnterWallGo;
        readonly List<Collider> bossTriggerCols = new List<Collider>();
        readonly List<Point2> navCorners2D = new List<Point2>();
        Collider bossWallCol, cachedPlayerCollider;
        Vector3 bossRoomCenter;
        bool bossRoomResolved, bossRoomEntered, skippedBossCutscene;
        bool fieldFarmGiveUpPending, bossStalemateGiveUpPending, fieldStallRestartPending;
        int bossStalemateBestHp;
        float bossStalemateBestAt;
        int fieldMobsRemaining;

        // Auto-dismantle / auto-merge state
        bool dismantlePending, dismantleTogglesApplied, dismantleSubmitted, dismantleConfirmed;
        int dismantleCountBefore;
        bool combineOpInFlight, combineOpDone, combineOpOk;
        float combineOpSince;
        int combineBatchSuccesses, combineBatchFailures;

        // Treasure Hunt & Progression auto-maintenance / Boss 5 Set-7 detour state
        TreasureHuntPlan treasurePlan = new TreasureHuntPlan();
        bool allStagesCleared;
        bool progressionExitCompletePending;
        bool progressionOpInFlight, progressionOpDone, progressionOpOk;
        float progressionOpSince;
        int progressionOpFailures;
        bool retriedAfterUpgradeThisStage;
        bool progressionUseStaminaSet;
        bool progressionRequireDpsGear;
        bool staminaDetourPowerFarm;
        string bagSetsSummary = "";
        int staminaDetourReturnStage, staminaDetourRounds, staminaDetourBatchRounds, staminaDetourSinceMaintenance, staminaDetourMinGrade;
        int maxedBoss5Defeats;
        long lastDetourCreditBattleId;
        int sessionSkillUpgrades, sessionEquipChanges, sessionArtifactUpgrades;
        bool playerHasStaminaSet;
        double rangedSkill1Range = 4.8;
        double rangedTornadoRadius = 3.0;
        bool rangedSkill2AppliesVulnerable;
        int battleSkill1Casts, battleSkill2Casts, battleSkill3Casts, battleDashCount;
        bool lastTornadoActive;

        Point2 prevMove;
        bool inBattle;

        // Per-battle cached scene singletons & reusable buffers (zero FindObjectsOfType / minimal GC in combat)
        LifeActionGameFieldDefaultUI cachedHud;
        LifeActionEntityViewController cachedEntityView;
        LifeActionRewardItemViewController cachedRewardView;
        LifeActionPlayerController cachedPlayerCtrl;
        readonly CombatInput combatInput = new CombatInput();
        readonly Stopwatch tickWatch = new Stopwatch();
        double tickMsSum, maxTickMs;
        int tickCount;

        public static object Create()
        {
            var e = new Engine();
            e.StartLoop();
            return e;
        }

        void StartLoop()
        {
            navPath = new NavMeshPath();
            waitSince = Time.realtimeSinceStartup;
            loop = new MainThread(Tick, err => Fail("runtime-error", err.GetType().Name + ": " + err.Message));
            loop.Schedule();
        }

        public void PrepareHandoff()
        {
            handingOff = true;
            control.Enabled = false;
            Release();
        }

        public string HandoffBusy() { return ""; }

        public void Stop()
        {
            stopped = true;
            PrepareHandoff();
            if (loop != null)
            {
                loop.Dispose();
                loop = null;
            }
        }

        bool Live { get { return !stopped && !handingOff && !faulted && !finished && control.Enabled && control.Valid(DateTime.UtcNow.Ticks); } }

        bool Tick()
        {
            if (stopped) return false;
            try
            {
                float now = Time.realtimeSinceStartup;
                if (now >= nextControl)
                {
                    nextControl = now + 0.10f;
                    ReadControl();
                }
                if (now >= nextObserve)
                {
                    nextObserve = now + (inBattle ? 0.15f : Live ? 0.30f : LoopRules.IsInsideTerritoryDefenseUi(topUiName) ? 0.50f : 1.00f);
                    Observe();
                    if (Live) Act();
                    else Release();
                }
                if (Live && inBattle && !fieldFarmGiveUpPending && !bossStalemateGiveUpPending && !fieldStallRestartPending && !dismantlePending)
                {
                    if (now >= nextCombat)
                    {
                        nextCombat = now + (bossRoomEntered ? 0.03f : 0.05f);
                        TickCombat();
                    }
                }
                else
                {
                    Release();
                }
                if (!Live && !faulted && !finished)
                    reason = control.Enabled ? "lease-expired" : "paused";
                if (now >= nextWrite)
                {
                    nextWrite = now + (Live || inBattle ? 0.40f : 1.00f);
                    WriteSnapshot();
                }
            }
            catch (Exception e)
            {
                Fail("runtime-error", e.GetType().Name + ": " + e.Message);
            }
            return !stopped;
        }

        byte[] lastControlBytes;
        float nextMetaRefresh;
        int lastMetaArtifacts = -1, lastMetaSlotCap = -1;
        long lastMetaMana = -1;
        string lastMetaTopUi = "";
        bool lastMetaPrep;

        void ReadControl()
        {
            if (handingOff) return;
            var bytes = RuntimeFiles.Read(Path.Combine(Loader.Root, "control.json"));
            if (bytes == null || ReferenceEquals(bytes, lastControlBytes)) return;
            lastControlBytes = bytes;
            var next = JsonConvert.DeserializeObject<Control>(Encoding.UTF8.GetString(bytes));
            if (next == null || !next.Valid(DateTime.UtcNow.Ticks)) return;
            if (next.Enabled && !control.Enabled) { nextObserve = 0; nextWrite = 0; nextMetaRefresh = 0; }
            if (next.RunId != control.RunId)
            {
                faulted = false;
                finished = false;
                detail = "";
                entryValidated = false;
                completedRounds = 0;
                consecutiveDefeats = 0;
                dismantleCount = 0;
                sessionCrystals = 0;
                sessionArtifacts = 0;
                startManaCrystal = Native.GetManaCrystal();
                startArtifactCount = Native.GetArtifactCount();
                progressionStageId = 0;
                progressionExitCompletePending = false;
                progressionOpInFlight = false;
                progressionOpDone = false;
                progressionOpOk = false;
                progressionOpFailures = 0;
                retriedAfterUpgradeThisStage = false;
                progressionUseStaminaSet = false;
                progressionRequireDpsGear = false;
                staminaDetourPowerFarm = false;
                staminaDetourReturnStage = 0;
                staminaDetourRounds = 0;
                staminaDetourBatchRounds = 0;
                staminaDetourSinceMaintenance = 0;
                staminaDetourMinGrade = 1;
                maxedBoss5Defeats = 0;
                lastDetourCreditBattleId = 0;
                sessionSkillUpgrades = 0;
                sessionEquipChanges = 0;
                sessionArtifactUpgrades = 0;
                dismantlePending = false;
                dismantleTogglesApplied = false;
                dismantleSubmitted = false;
                dismantleConfirmed = false;
                combineOpInFlight = false;
                combineOpDone = false;
                combineOpOk = false;
                combineBatchSuccesses = 0;
                combineBatchFailures = 0;
                fieldFarmGiveUpPending = false;
                bossStalemateGiveUpPending = false;
                fieldStallRestartPending = false;
                bossStalemateBestHp = 0;
                bossStalemateBestAt = 0f;
                // Do not double-credit an already-open Result/Defeat UI from a prior run as Round 1 of the new run.
                bool onResultNow = activeUis.Any(u => u is LifeActionRightResultUI || u is AvatarActionResultPopupUI);
                lastSettledBattleId = onResultNow ? currentBattleId : 0;
                lastDefeatBattleId = onResultNow ? currentBattleId : 0;
                resultShownSince = 0;
                enteringBattleSince = 0;
                runStartSince = waitSince = Time.realtimeSinceStartup;
                nextObserve = 0;
                nextWrite = 0;
                reason = "starting";
                ResetBattleCache();
            }
            control = next;
        }

        void ResetBattleCache()
        {
            bossRoomResolved = false;
            bossRoomEntered = false;
            skippedBossCutscene = false;
            bossStalemateBestHp = 0;
            bossStalemateBestAt = 0f;
            bossRoomObj = null;
            bossOnEnterWallGo = null;
            bossTriggerCols.Clear();
            bossWallCol = null;
            cachedPlayerCollider = null;
            bossRoomCenter = Vector3.zero;
            blacklistedLootIds.Clear();
            tempSkippedMobUntil.Clear();
            mobStallFailCounts.Clear();
            fieldEnemyLastHp.Clear();
            fieldOscillation.Reset();
            focusedLootId = 0;
            focusedMobId = 0;
            focusedMobHp = 0;
            focusedMobProgressAt = 0;
            focusedCampId = 0;
            focusedCampUnsticks = 0;
            focusedCampProgressAt = 0;
            focusedCampBestDist = double.PositiveInfinity;
            lastFieldKillAt = 0;
            lastFieldMobCount = -1;
            lastMobUnstickAt = 0;
            lootFocusSince = 0;
            stuckCheckAt = 0;
            stuckWantedMoveDist = 0;
            lastCombatTickAt = 0;
            unstickUntil = 0;
            unstickCooldownUntil = 0;
            unstickDir = new Point2(0, 0);
            unstickRetries = 0;
            stuckRecoveryCount = 0;
            lastUpcomingAuraEta = double.PositiveInfinity;
            spawnDropMeta.Clear();
            Native.ClearHazardMemory();
            prevMove = new Point2(0, 0);
            combatAction = "";
            bossHp = 0;
            bossMaxHp = 0;
            cachedHud = null;
            cachedEntityView = null;
            cachedRewardView = null;
            cachedPlayerCtrl = null;
            tickMsSum = 0;
            maxTickMs = 0;
            tickCount = 0;
            battleSkill1Casts = 0;
            battleSkill2Casts = 0;
            battleSkill3Casts = 0;
            battleDashCount = 0;
            lastTornadoActive = false;
        }

        void Observe()
        {
            var top = Native.TopUi();
            var runner = Native.GetRunner();
            var master = Native.GetMasterInfo(runner);
            bool runnerActive = Native.IsRunnerActive(runner);

            // Fast-path during active combat: when TopUi is still the Battle HUD and battle is neither cleared nor dead,
            // skip FindObjectsOfType<UIBase>() and static stage/character table rebuilds completely!
            bool fastBattle = inBattle
                && cachedHud != null && cachedHud.gameObject.activeInHierarchy
                && top == cachedHud
                && runnerActive
                && !dismantlePending
                && !fieldFarmGiveUpPending
                && !bossStalemateGiveUpPending
                && !fieldStallRestartPending
                && (master == null || !master.IsClearStage)
                && (playerMaxHp <= 0 || playerHp > 0)
                && stages.Length > 0;

            bool tutorial = false;
            LifeActionGameFieldDefaultUI hud;
            if (fastBattle)
            {
                topUiName = "LifeActionGameFieldDefaultUI";
                hud = cachedHud;
                artifactCount = Native.GetArtifactCount();
                slotCap = Native.GetSlotCap();
                manaCrystal = Native.GetManaCrystal();
                lootingType = Native.GetLootingType();
                if (startManaCrystal < 0 && manaCrystal > 0) startManaCrystal = manaCrystal;
            }
            else
            {
                activeUis = UnityEngine.Object.FindObjectsOfType<UIBase>()
                    .Where(u => u != null && u.gameObject.activeInHierarchy)
                    .ToArray();
                topUiName = top == null ? "" : top.GetType().Name;
                if (string.IsNullOrEmpty(topUiName))
                {
                    for (int i = 0; i < activeUis.Length; i++)
                    {
                        string n = activeUis[i].GetType().Name;
                        if (LoopRules.IsInsideTerritoryDefenseUi(n)) { topUiName = n; break; }
                    }
                }
                tutorial = Native.IsTutorialOrStoryActive(activeUis);

                artifactCount = Native.GetArtifactCount();
                slotCap = Native.GetSlotCap();
                manaCrystal = Native.GetManaCrystal();
                lootingType = Native.GetLootingType();
                if (startManaCrystal < 0 && manaCrystal > 0) startManaCrystal = manaCrystal;

                hud = null;
                AvatarActionMonsterHuntUI prep = null;
                LifeActionRightResultUI rightResult = null;
                AvatarActionResultPopupUI resultPopup = null;
                AvatarActionPausePopupUI pausePopup = null;
                AvatarActionBattleGiveUpPopupUI giveUpPopup = null;
                for (int i = 0; i < activeUis.Length; i++)
                {
                    var u = activeUis[i];
                    if (hud == null && u is LifeActionGameFieldDefaultUI h) hud = h;
                    else if (prep == null && u is AvatarActionMonsterHuntUI p) prep = p;
                    else if (rightResult == null && u is LifeActionRightResultUI rr) rightResult = rr;
                    else if (resultPopup == null && u is AvatarActionResultPopupUI rp) resultPopup = rp;
                    else if (pausePopup == null && u is AvatarActionPausePopupUI pp) pausePopup = pp;
                    else if (giveUpPopup == null && u is AvatarActionBattleGiveUpPopupUI gp) giveUpPopup = gp;
                }
                cachedHud = hud;
                inBattle = hud != null && runnerActive && rightResult == null && resultPopup == null && pausePopup == null && giveUpPopup == null;

                if (!inBattle || stages.Length == 0)
                {
                    float nowMeta = Time.realtimeSinceStartup;
                    bool prepOpen = prep != null;
                    bool metaChanged = stages.Length == 0
                        || artifactCount != lastMetaArtifacts
                        || slotCap != lastMetaSlotCap
                        || manaCrystal != lastMetaMana
                        || topUiName != lastMetaTopUi
                        || prepOpen != lastMetaPrep;
                    if (metaChanged || nowMeta >= nextMetaRefresh)
                    {
                        lastMetaArtifacts = artifactCount;
                        lastMetaSlotCap = slotCap;
                        lastMetaMana = manaCrystal;
                        lastMetaTopUi = topUiName;
                        lastMetaPrep = prepOpen;
                        nextMetaRefresh = nowMeta + (Live ? 0.50f : 2.00f);
                        stages = Native.GetStages(out highestUnlockedStage);
                        allStagesCleared = stages.Any(s => s.Id == LoopRules.MaxStageId && s.Cleared);
                        characters = Native.GetCharacters(prep);
                        treasurePlan = ComputeTreasureHuntPlan();
                        bagSetsSummary = Native.SummarizeBagSets();
                    }
                }
                selectedCharacterId = Native.GetSelectedCharacterId(prep);
            }

            int effCap = LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold);
            entryState = LoopRules.CheckEntry(topUiName, tutorial, artifactCount, effCap, control.AutoDismantle, LoopRules.CanDismantleAny(control));

            if (master != null)
            {
                long bid = master.BattleId;
                if (bid > 0 && bid != currentBattleId)
                {
                    currentBattleId = bid;
                    activeStageId = master.StageId;
                    resultShownSince = 0;
                    enteringBattleSince = 0;
                    fieldFarmGiveUpPending = false;
                    bossStalemateGiveUpPending = false;
                    fieldStallRestartPending = false;
                    progressionExitCompletePending = false;
                    ResetBattleCache();
                    cachedHud = hud;
                    spawnDropMeta = Native.BuildSpawnDropMeta();
                    RefreshBattleCharacterMeta(selectedCharacterId);
                }
                else if (master.StageId > 0)
                {
                    activeStageId = master.StageId;
                }
            }
            else if (inBattle)
            {
                var bi = Native.BattleInfo();
                if (bi != null)
                {
                    long bid = bi.BattleId;
                    if (bid > 0 && bid != currentBattleId)
                    {
                        currentBattleId = bid;
                        activeStageId = bi.StageId;
                        resultShownSince = 0;
                        enteringBattleSince = 0;
                        fieldFarmGiveUpPending = false;
                        bossStalemateGiveUpPending = false;
                        fieldStallRestartPending = false;
                        progressionExitCompletePending = false;
                        ResetBattleCache();
                        cachedHud = hud;
                        spawnDropMeta = Native.BuildSpawnDropMeta();
                        RefreshBattleCharacterMeta(selectedCharacterId);
                    }
                }
            }

            if (inBattle)
            {
                ResolveBossRoomGeometry();
                ReadPlayerAndBossVitals(runner);
            }
        }

        void ResolveBossRoomGeometry()
        {
            if (bossRoomResolved && bossRoomObj != null && bossTriggerCols.Count > 0) return;
            var map = Native.FindActive<LifeActionMapAddOn>();
            var bossRoom = Native.GetMapBossRoom(map);
            if (bossRoom == null) bossRoom = Native.FindActive<LifeActionBossRoom>();
            if (bossRoom == null) return;
            bossRoomObj = bossRoom;
            bossOnEnterWallGo = Native.GetBossRoomEnterWall(bossRoom);
            bossTriggerCols.Clear();
            bossWallCol = null;
            var cols = bossRoom.GetComponentsInChildren<Collider>(true);
            for (int i = 0; i < cols.Length; i++)
            {
                var c = cols[i];
                if (c == null) continue;
                bool inEnterWall = bossOnEnterWallGo != null && c.transform.IsChildOf(bossOnEnterWallGo.transform);
                if (c.isTrigger && !inEnterWall)
                {
                    bossTriggerCols.Add(c);
                }
                else if (!c.isTrigger && (inEnterWall || bossWallCol == null))
                {
                    if (inEnterWall || bossWallCol == null) bossWallCol = c;
                }
            }
            if (bossTriggerCols.Count == 0)
            {
                var ownCols = bossRoom.GetComponents<Collider>();
                for (int i = 0; i < ownCols.Length; i++)
                    if (ownCols[i] != null) bossTriggerCols.Add(ownCols[i]);
            }
            if (bossTriggerCols.Count > 0)
            {
                Bounds combined = bossTriggerCols[0].bounds;
                for (int i = 1; i < bossTriggerCols.Count; i++)
                    combined.Encapsulate(bossTriggerCols[i].bounds);
                bossRoomCenter = combined.center;
            }
            else
            {
                bossRoomCenter = bossRoom.transform.position;
            }
            bossRoomResolved = true;
        }

        double DistanceToBossRoomTriggerXZ(Vector3 pos)
        {
            if (!bossRoomResolved || bossTriggerCols.Count == 0)
                return double.PositiveInfinity;
            double best = double.PositiveInfinity;
            for (int i = 0; i < bossTriggerCols.Count; i++)
            {
                var c = bossTriggerCols[i];
                if (c == null || !c.enabled || !c.gameObject.activeInHierarchy) continue;
                double d = HorizontalDistanceToCollider(c, pos);
                if (d < best) best = d;
                if (best <= 0.0001) return 0.0;
            }
            return best;
        }

        static double HorizontalDistanceToCollider(Collider c, Vector3 pos)
        {
            var b = c.bounds;
            var q = new Vector3(pos.x, b.center.y, pos.z);
            Vector3 cp;
            if (c is BoxCollider || c is SphereCollider || c is CapsuleCollider || (c is MeshCollider mc && mc.convex))
            {
                cp = c.ClosestPoint(q);
            }
            else
            {
                if (b.Contains(q)) return 0.0;
                cp = b.ClosestPoint(q);
            }
            double dx = q.x - cp.x;
            double dz = q.z - cp.z;
            return Math.Sqrt(dx * dx + dz * dz);
        }

        bool PathEntersBossRoom(Vector3[] corners, float y)
        {
            if (corners == null || corners.Length < 2 || !bossRoomResolved || bossTriggerCols.Count == 0)
                return false;
            navCorners2D.Clear();
            for (int i = 0; i < corners.Length; i++)
                navCorners2D.Add(new Point2(corners[i].x, corners[i].z));
            return BossRoomGuard.PathEntersBossRoom(
                navCorners2D,
                p => DistanceToBossRoomTriggerXZ(new Vector3((float)p.X, y, (float)p.Z)));
        }

        void ReadPlayerAndBossVitals(FieldEventRunner runner)
        {
            var entities = Native.GetCombatEntities(runner);
            if (entities == null) return;
            int foundBossHp = 0, foundBossMax = 0;
            foreach (DictionaryEntry kv in entities)
            {
                var ent = kv.Value;
                if (ent == null) continue;
                int et = Native.EntityType(ent);
                if (et == 0)
                {
                    playerHp = Native.EntityHp(ent);
                    playerMaxHp = Native.EntityMaxHp(ent);
                    playerStamina = Native.PlayerStamina(ent);
                    playerMaxStamina = Native.PlayerMaxStamina(ent);
                }
                else if (et == 2)
                {
                    foundBossHp = Native.EntityHp(ent);
                    foundBossMax = Native.EntityMaxHp(ent);
                }
            }
            bossHp = foundBossHp;
            bossMaxHp = foundBossMax;
        }

        void Act()
        {
            float now = Time.realtimeSinceStartup;
            if (!control.ModeValid()) { Fail("invalid-mode", control.Mode); return; }

            // 1. Validate entry precondition on start
            if (!entryValidated)
            {
                if (!string.IsNullOrEmpty(entryState))
                {
                    if (string.IsNullOrEmpty(topUiName) && now - runStartSince < 2.0f) { reason = "starting"; return; }
                    if (entryState == "bag-full")
                    {
                        Finish("bag-full", artifactCount + "/" + slotCap);
                        return;
                    }
                    Fail(entryState, topUiName);
                    return;
                }
                entryValidated = true;
                if (control.Mode == "Progression")
                    progressionStageId = LoopRules.ResolveTargetStage(control, highestUnlockedStage, activeStageId);
            }

            // 2. Sync built-in looting filter if requested
            if (control.LootingType >= 0 && control.LootingType <= 2 && lootingType != control.LootingType)
            {
                Native.SetLootingType(control.LootingType, cachedHud);
                lootingType = control.LootingType;
            }

            if (now < nextUi) return;

            // Fast-path during uninterrupted combat: avoid scanning activeUis when we already confirmed clean Battle HUD
            if (inBattle && !dismantlePending && !fieldFarmGiveUpPending && !bossStalemateGiveUpPending && !fieldStallRestartPending && cachedHud != null && topUiName == "LifeActionGameFieldDefaultUI")
            {
                enteringBattleSince = 0;
                reason = string.IsNullOrEmpty(combatAction) ? "fighting" : combatAction;
                return;
            }

            // Locate active UIs
            var rewardPopup = activeUis.OfType<RewardReceivePopupUI>().FirstOrDefault();
            var decompPopup = activeUis.OfType<AvatarActionDecompositionPopupUI>().FirstOrDefault();
            var giveUpPopup = activeUis.OfType<AvatarActionBattleGiveUpPopupUI>().FirstOrDefault();
            var pausePopup = activeUis.OfType<AvatarActionPausePopupUI>().FirstOrDefault();
            var rightResult = activeUis.OfType<LifeActionRightResultUI>().FirstOrDefault();
            var resultPopup = activeUis.OfType<AvatarActionResultPopupUI>().FirstOrDefault();
            var stageUi = activeUis.OfType<AvatarActionStageUI>().FirstOrDefault();
            var prepUi = activeUis.OfType<AvatarActionMonsterHuntUI>().FirstOrDefault();
            var hud = activeUis.OfType<LifeActionGameFieldDefaultUI>().FirstOrDefault();

            // 3. Auto-dismantle modal handling (always highest priority while dismantling)
            if (dismantlePending)
            {
                HandleAutoDismantle(now, rewardPopup, decompPopup, prepUi, stageUi, rightResult, resultPopup, pausePopup, giveUpPopup, hud);
                return;
            }

            // 4. FieldFarm / Boss-stalemate GiveUp exit flow
            if (fieldFarmGiveUpPending)
            {
                HandleFieldFarmGiveUp(now, prepUi, giveUpPopup, pausePopup, hud);
                return;
            }
            if (bossStalemateGiveUpPending)
            {
                HandleBossStalemateGiveUp(now, prepUi, giveUpPopup, pausePopup, hud);
                return;
            }
            if (fieldStallRestartPending)
            {
                if (rightResult != null || resultPopup != null)
                {
                    fieldStallRestartPending = false;
                }
                else
                {
                    HandleFieldStallRestart(now, prepUi, giveUpPopup, pausePopup, hud);
                    return;
                }
            }

            // 5. RewardReceivePopupUI (dismiss cleanly if opened unexpectedly after dismantle/first-clear)
            if (rewardPopup != null)
            {
                Release();
                if (Native.Ready(rewardPopup) && rewardPopup.CanCloseUI())
                {
                    rewardPopup.CloseUI();
                    nextUi = now + 0.35f;
                }
                reason = "claiming";
                return;
            }

            // 6. Victory Result UI (LifeActionRightResultUI)
            if (rightResult != null)
            {
                HandleVictoryResult(now, rightResult);
                return;
            }

            // 7. Defeat / Settlement Popup (AvatarActionResultPopupUI)
            if (resultPopup != null)
            {
                HandleDefeatPopup(now, resultPopup);
                return;
            }

            // 8. Pause / GiveUp popup (if user/game paused while active and not FieldFarm GiveUp -> continue!)
            if (giveUpPopup != null)
            {
                Release();
                if (Native.Ready(giveUpPopup))
                {
                    giveUpPopup.ClickCancelButtonByGamePad();
                    nextUi = now + 0.35f;
                }
                reason = "resuming";
                return;
            }
            if (pausePopup != null)
            {
                Release();
                if (Native.Ready(pausePopup))
                {
                    pausePopup.ClickContinueButtonByGamePad();
                    nextUi = now + 0.35f;
                }
                reason = "resuming";
                return;
            }

            // 9. Stage selection UI (AvatarActionStageUI)
            if (stageUi != null)
            {
                HandleStageSelection(now, stageUi);
                return;
            }

            // 10. Prep UI (AvatarActionMonsterHuntUI)
            if (prepUi != null)
            {
                HandlePrepUi(now, prepUi);
                return;
            }

            // 11. Active Battle HUD
            if (inBattle)
            {
                enteringBattleSince = 0;
                reason = string.IsNullOrEmpty(combatAction) ? "fighting" : combatAction;
                return;
            }

            // 12. Transitioning (loading battle / returning to prep)
            if (enteringBattleSince > 0 && now - enteringBattleSince > 35f)
            {
                Fail("enter-timeout", "battle-load-timeout");
                return;
            }
            reason = "loading";
        }

        void HandlePrepUi(float now, AvatarActionMonsterHuntUI prepUi)
        {
            Release();
            if (!Native.Ready(prepUi)) { reason = "preparing"; return; }

            if (progressionExitCompletePending)
            {
                stages = Native.GetStages(out highestUnlockedStage);
                allStagesCleared = stages.Any(s => s.Id == LoopRules.MaxStageId && s.Cleared);
                artifactCount = Native.GetArtifactCount();
                manaCrystal = Native.GetManaCrystal();
                progressionExitCompletePending = false;
                Finish("progression-complete", LoopRules.MaxStageId + "/" + LoopRules.MaxStageId);
                return;
            }

            // Check bag cap before entering battle
            int effCap = LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold);
            if (LoopRules.NeedsBagDismantle(artifactCount, 0, effCap))
            {
                if (LoopRules.CanDismantleAny(control))
                {
                    BeginDismantle(now);
                    return;
                }
                Finish("bag-full", artifactCount + "/" + effCap);
                return;
            }

            // Check round limit (e.g. after FieldFarm returned to prep)
            if (LoopRules.ReachedRoundLimit(control, completedRounds))
            {
                Finish("round-limit", completedRounds.ToString());
                return;
            }

            // Switch character if user explicitly chose 101 or 102 (wait until prepUi finishes populating its list)
            if (control.CharacterId > 0 && selectedCharacterId != control.CharacterId)
            {
                var targetChar = characters.FirstOrDefault(c => c.Id == control.CharacterId);
                if (targetChar != null)
                {
                    bool listReady = false;
                    try { var ch = prepUi.GetCharData(targetChar.Index); listReady = ch != null && ch.Id == targetChar.Id; } catch { }
                    if (!listReady)
                    {
                        nextUi = now + 0.25f;
                        reason = "preparing";
                        return;
                    }
                    prepUi.SelectCharIndex(targetChar.Index);
                    nextUi = now + 0.35f;
                    reason = "selecting-character";
                    return;
                }
            }

            // Validate resolved target stage (handles TreasureHunt completion / Boss5 unlock checks)
            string blockReason, blockDetail;
            int targetStageId = ResolveActiveTargetStage(out blockReason, out blockDetail);
            if (!string.IsNullOrEmpty(blockReason))
            {
                if (blockReason == "stage-locked") Fail(blockReason, blockDetail);
                else Finish(blockReason, blockDetail);
                return;
            }

            // Progression mode: automatically level up skills, equip strongest gear, and upgrade non-blue (Grade >= 2) gear
            if (control.Mode == "Progression")
            {
                if (TryProgressionMaintenance(now, prepUi, targetStageId))
                    return;
                staminaDetourSinceMaintenance = 0;
            }

            // Ensure Info tab (tab 0) is active before clicking _enterButton
            var infoTab = Native.Field(prepUi, "_infoTab") as Component;
            if (infoTab == null || !infoTab.gameObject.activeInHierarchy)
            {
                prepUi.SelectTabMenu(0);
                nextUi = now + 0.30f;
                reason = "preparing";
                return;
            }

            if (Native.ClickTab(infoTab, "_enterButton"))
            {
                nextUi = now + 0.50f;
                reason = "selecting-stage";
            }
        }

        void HandleStageSelection(float now, AvatarActionStageUI stageUi)
        {
            Release();
            if (!Native.Ready(stageUi)) { reason = "selecting-stage"; return; }

            // Check bag cap
            int effCap = LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold);
            if (LoopRules.NeedsBagDismantle(artifactCount, 0, effCap))
            {
                if (LoopRules.CanDismantleAny(control))
                {
                    BeginDismantle(now);
                    stageUi.CloseUI();
                    nextUi = now + 0.45f;
                    return;
                }
                Finish("bag-full", artifactCount + "/" + effCap);
                return;
            }

            // If user requested a different character, exit back to loadout UI to switch cleanly.
            if (control.CharacterId > 0 && selectedCharacterId != control.CharacterId)
            {
                stageUi.CloseUI();
                nextUi = now + 0.45f;
                reason = "returning-prep";
                return;
            }

            string blockReason, blockDetail;
            int targetId = ResolveActiveTargetStage(out blockReason, out blockDetail);
            if (!string.IsNullOrEmpty(blockReason))
            {
                stageUi.CloseUI();
                if (blockReason == "stage-locked") Fail(blockReason, blockDetail);
                else Finish(blockReason, blockDetail);
                return;
            }

            // In Progression mode, return to prep first if affordable upgrades/stronger gear are ready
            if (control.Mode == "Progression" && progressionOpFailures < 3 && HasProgressionMaintenanceWork(targetId))
            {
                stageUi.CloseUI();
                nextUi = now + 0.45f;
                reason = "returning-prep";
                return;
            }

            var stageTbl = Native.FindStageTable(targetId);
            if (stageTbl == null || !Native.IsStageUnlockedById(targetId))
            {
                Fail("stage-locked", "Stage " + targetId);
                return;
            }

            int wantMode = Native.I(stageTbl, "Mode");
            int wantStage = Native.I(stageTbl, "Stage");
            var selected = stageUi.GetSelectedStageTable();
            int curMode = selected == null ? -1 : Native.I(selected, "Mode");
            int curStage = selected == null ? -1 : Native.I(selected, "Stage");

            if (curMode != wantMode)
            {
                stageUi.OnSelectModeIndex(wantMode - 1, false);
                nextUi = now + 0.30f;
                reason = "selecting-stage";
                return;
            }
            if (curStage != wantStage)
            {
                stageUi.OnSelectStageIndex(wantStage - 1);
                nextUi = now + 0.30f;
                reason = "selecting-stage";
                return;
            }

            if (Native.ClickFieldOnUi(stageUi, "_enterBattle"))
            {
                enteringBattleSince = now;
                nextUi = now + 0.80f;
                reason = "entering-battle";
            }
        }

        void HandleVictoryResult(float now, LifeActionRightResultUI rightResult)
        {
            Release();
            if (resultShownSince <= 0f) resultShownSince = now;

            // Wait for all Boss auto-collect drops to finish flying into player (prevents lost Boss loot!)
            int activeAuto = CountInFlightAutoCollectDrops();
            if (LoopRules.ShouldWaitForAutoCollectDrops(activeAuto, now - resultShownSince, 2.5))
            {
                reason = "collecting-drops";
                return;
            }

            // Credit round once per BattleId
            if (currentBattleId > 0 && lastSettledBattleId != currentBattleId)
            {
                lastSettledBattleId = currentBattleId;
                completedRounds++;
                consecutiveDefeats = 0;
                CreditBattleRewards();
            }

            if (!Native.Ready(rightResult)) { reason = "settling"; return; }

            // Count artifacts acquired in this battle
            int acquiredArt = CountCurrentBattleArtifacts();
            int effCap = LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold);
            bool bagFull = LoopRules.NeedsBagDismantle(artifactCount, acquiredArt, effCap);

            // Check round limit
            if (LoopRules.ReachedRoundLimit(control, completedRounds))
            {
                Finish("round-limit", completedRounds.ToString());
                return;
            }

            // Check bag full
            if (bagFull)
            {
                if (LoopRules.CanDismantleAny(control))
                {
                    BeginDismantle(now);
                    rightResult.ClickExitButtonByGamePad();
                    nextUi = now + 0.70f;
                    return;
                }
                Finish("bag-full", (artifactCount + acquiredArt) + "/" + effCap);
                return;
            }

            // Switch character if user explicitly requested a different character
            if (control.CharacterId > 0 && selectedCharacterId != control.CharacterId)
            {
                rightResult.ClickExitButtonByGamePad();
                nextUi = now + 0.70f;
                reason = "returning-prep";
                return;
            }

            // Progression mode -> Boss 5 Set-7 detour OR Next Stage (returning to prep first whenever skills/gear can be upgraded!)
            if (control.Mode == "Progression")
            {
                if (staminaDetourReturnStage > 0)
                {
                    if (currentBattleId > 0 && lastDetourCreditBattleId != currentBattleId)
                    {
                        lastDetourCreditBattleId = currentBattleId;
                        staminaDetourRounds++;
                        staminaDetourBatchRounds++;
                        staminaDetourSinceMaintenance++;
                    }
                    int charId = control.CharacterId > 0 ? control.CharacterId : selectedCharacterId;
                    bool returnToBlocked;
                    if (staminaDetourPowerFarm)
                    {
                        returnToBlocked = LoopRules.ShouldReturnFromPowerFarmDetour(staminaDetourBatchRounds, staminaDetourRounds);
                    }
                    else
                    {
                        var combinedInv = BuildInventoryWithBattleRewards();
                        bool setComplete = LoopRules.HasCompleteStaminaSet(combinedInv, charId, staminaDetourMinGrade);
                        returnToBlocked = LoopRules.ShouldReturnFromStaminaSetDetour(setComplete, staminaDetourBatchRounds, staminaDetourRounds);
                    }
                    if (returnToBlocked)
                    {
                        bool returningToBoss5 = LoopRules.IsBoss5Stage(staminaDetourReturnStage);
                        progressionStageId = staminaDetourReturnStage;
                        staminaDetourReturnStage = 0;
                        staminaDetourPowerFarm = false;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        if (returningToBoss5)
                        {
                            var combinedInv2 = BuildInventoryWithBattleRewards();
                            if (LoopRules.HasCompleteStaminaSet(combinedInv2, charId, minGrade: 1))
                                progressionUseStaminaSet = true;
                        }
                        retriedAfterUpgradeThisStage = false;
                        progressionOpFailures = 0;
                        rightResult.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "returning-prep";
                        return;
                    }
                    bool clearingDetourField = LoopRules.ShouldClearFieldInBattle(control, inProgressionDetour: true);
                    bool detourHasUpgrade = HasProgressionMaintenanceWork(progressionStageId, includeGreenRecycle: true) || HasPendingHighGradeDrop(charId);
                    if (LoopRules.ShouldDoPeriodicDetourMaintenance(staminaDetourSinceMaintenance, clearingDetourField, detourHasUpgrade))
                    {
                        staminaDetourSinceMaintenance = 0;
                        progressionOpFailures = 0;
                        rightResult.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "returning-prep";
                        return;
                    }
                    rightResult.ClickRetryButtonByGamePad();
                    enteringBattleSince = now;
                    nextUi = now + 0.80f;
                    reason = staminaDetourPowerFarm ? "farming-boss5-gear" : "farming-stamina-set";
                    return;
                }

                retriedAfterUpgradeThisStage = false;
                progressionOpFailures = 0;
                maxedBoss5Defeats = 0;
                staminaDetourPowerFarm = false;
                staminaDetourRounds = 0;
                staminaDetourBatchRounds = 0;
                staminaDetourSinceMaintenance = 0;
                if (LoopRules.IsBoss5Stage(activeStageId))
                {
                    progressionUseStaminaSet = false;
                    staminaDetourMinGrade = 1;
                }
                else
                {
                    progressionRequireDpsGear = false;
                }
                if (completedRounds == 0 && !(control.StageId == 0 && activeStageId >= LoopRules.MaxStageId))
                {
                    int startStage = LoopRules.ResolveTargetStage(control, highestUnlockedStage, activeStageId);
                    if (HasProgressionMaintenanceWork(startStage))
                    {
                        progressionStageId = startStage;
                        rightResult.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "returning-prep";
                        return;
                    }
                    if (activeStageId > 0 && startStage == activeStageId)
                    {
                        rightResult.ClickRetryButtonByGamePad();
                        enteringBattleSince = now;
                        nextUi = now + 0.80f;
                        reason = "retrying";
                        return;
                    }
                    if (activeStageId > 0 && startStage != activeStageId + 1)
                    {
                        progressionStageId = startStage;
                        rightResult.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "switching-stage";
                        return;
                    }
                }
                int nextStage = LoopRules.NextStageForProgression(activeStageId > 0 ? activeStageId : progressionStageId);
                if (control.StageId == 0 && highestUnlockedStage > nextStage && nextStage > 0)
                    nextStage = Math.Min(LoopRules.MaxStageId, highestUnlockedStage);
                if (nextStage == 0)
                {
                    progressionExitCompletePending = true;
                    rightResult.ClickExitButtonByGamePad();
                    nextUi = now + 0.70f;
                    reason = "returning-prep";
                    return;
                }
                progressionStageId = nextStage;
                int progCharId = control.CharacterId > 0 ? control.CharacterId : selectedCharacterId;
                if (HasProgressionMaintenanceWork(nextStage, includeGreenRecycle: true) || HasPendingHighGradeDrop(progCharId))
                {
                    rightResult.ClickExitButtonByGamePad();
                    nextUi = now + 0.70f;
                    reason = "returning-prep";
                    return;
                }
                var nextBtn = Native.AsGo(Native.Field(rightResult, "_nextBtn"));
                if (nextBtn != null && nextBtn.activeInHierarchy && (activeStageId <= 0 || nextStage == activeStageId + 1))
                {
                    rightResult.ClickNextButtonByGamePad();
                    enteringBattleSince = now;
                    nextUi = now + 0.80f;
                    reason = "next-stage";
                }
                else
                {
                    rightResult.ClickExitButtonByGamePad();
                    nextUi = now + 0.70f;
                    reason = "returning-prep";
                }
                return;
            }

            // If user changed target stage (or FieldFarm TreasureHunt needs next stage), exit to prep/StageUI; otherwise fast in-place Retry!
            string resBlock, resDetail;
            int desiredStage = ResolveActiveTargetStage(out resBlock, out resDetail);
            if (!string.IsNullOrEmpty(resBlock))
            {
                if (resBlock == "stage-locked") Fail(resBlock, resDetail);
                else Finish(resBlock, resDetail);
                return;
            }
            if ((control.StageId > 0 || control.Mode == "Boss5Farm" || (control.Mode == "FieldFarm" && control.FieldTreasureHunt))
                && activeStageId > 0 && desiredStage != activeStageId)
            {
                rightResult.ClickExitButtonByGamePad();
                nextUi = now + 0.70f;
                reason = "switching-stage";
                return;
            }

            rightResult.ClickRetryButtonByGamePad();
            enteringBattleSince = now;
            nextUi = now + 0.80f;
            reason = "retrying";
        }

        void HandleDefeatPopup(float now, AvatarActionResultPopupUI resultPopup)
        {
            Release();
            if (currentBattleId > 0 && lastDefeatBattleId != currentBattleId)
            {
                lastDefeatBattleId = currentBattleId;
                consecutiveDefeats++;
            }

            if (control.Mode == "Progression" && consecutiveDefeats > 0)
            {
                if (staminaDetourReturnStage > 0)
                {
                    if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                    if (consecutiveDefeats >= 2)
                    {
                        int curFarm = activeStageId > 0 ? activeStageId : progressionStageId;
                        bool isDpsDetour = staminaDetourReturnStage > 0 && !LoopRules.IsBoss5Stage(staminaDetourReturnStage);
                        int lowerFarm = LoopRules.ResolveLowerProgressionFarmStage(curFarm, highestUnlockedStage, preferStaminaStage: !staminaDetourPowerFarm, preferDamageStage: isDpsDetour);
                        consecutiveDefeats = 0;
                        progressionOpFailures = 0;
                        if (lowerFarm != curFarm)
                        {
                            progressionStageId = lowerFarm;
                            staminaDetourSinceMaintenance = 0;
                            resultPopup.ClickExitButtonByGamePad();
                            nextUi = now + 0.70f;
                            reason = staminaDetourPowerFarm ? "farming-boss5-gear" : "farming-stamina-set";
                            return;
                        }
                    }
                    if (HasProgressionMaintenanceWork(progressionStageId))
                    {
                        resultPopup.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "returning-prep";
                        return;
                    }
                    resultPopup.ClickRetryButtonByGamePad();
                    enteringBattleSince = now;
                    nextUi = now + 0.80f;
                    reason = staminaDetourPowerFarm ? "farming-boss5-gear" : "farming-stamina-set";
                    return;
                }

                int retryStage = activeStageId > 0 ? activeStageId : progressionStageId;
                if (!retriedAfterUpgradeThisStage && HasProgressionMaintenanceWork(retryStage))
                {
                    if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                    retriedAfterUpgradeThisStage = true;
                    progressionOpFailures = 0;
                    consecutiveDefeats = 0;
                    progressionStageId = retryStage;
                    resultPopup.ClickExitButtonByGamePad();
                    nextUi = now + 0.70f;
                    reason = "returning-prep";
                    return;
                }

                if (LoopRules.IsBoss5Stage(retryStage))
                {
                    int charId = control.CharacterId > 0 ? control.CharacterId : selectedCharacterId;
                    var inv = Native.GetInventorySnapshots(false);
                    if (!progressionUseStaminaSet && LoopRules.HasCompleteStaminaSet(inv, charId, minGrade: 1))
                    {
                        if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                        progressionUseStaminaSet = true;
                        retriedAfterUpgradeThisStage = false;
                        progressionOpFailures = 0;
                        consecutiveDefeats = 0;
                        progressionStageId = retryStage;
                        resultPopup.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "returning-prep";
                        return;
                    }
                    int minGrade = LoopRules.ResolveStaminaDetourMinGrade(retryStage, highestUnlockedStage, inv, charId, progressionUseStaminaSet, staminaDetourRounds);
                    if (minGrade > 0)
                    {
                        if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                        staminaDetourReturnStage = retryStage;
                        staminaDetourPowerFarm = false;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        staminaDetourMinGrade = minGrade;
                        progressionStageId = LoopRules.ResolveStaminaFarmStage(highestUnlockedStage);
                        retriedAfterUpgradeThisStage = false;
                        progressionOpFailures = 0;
                        consecutiveDefeats = 0;
                        resultPopup.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "farming-stamina-set";
                        return;
                    }
                    var equippedB5 = Native.GetEquippedArtifacts(charId, false);
                    var readiness = LoopRules.EvaluateBoss5Readiness(Native.GetCharacterSkills(charId), equippedB5);
                    if (LoopRules.ShouldDetourForPowerFarm(retryStage, highestUnlockedStage, readiness, staminaDetourRounds))
                    {
                        if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                        staminaDetourReturnStage = retryStage;
                        staminaDetourPowerFarm = true;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        staminaDetourMinGrade = 2;
                        progressionStageId = LoopRules.ResolveStaminaFarmStage(highestUnlockedStage);
                        retriedAfterUpgradeThisStage = false;
                        progressionOpFailures = 0;
                        consecutiveDefeats = 0;
                        resultPopup.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "farming-boss5-gear";
                        return;
                    }
                    if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                    int stamFarm = LoopRules.ResolveStaminaFarmStage(highestUnlockedStage);
                    if (maxedBoss5Defeats >= 1 && stamFarm >= 8 && LoopRules.HasUnmaxedGradeStaminaSet(equippedB5))
                    {
                        staminaDetourReturnStage = retryStage;
                        staminaDetourPowerFarm = true;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        staminaDetourMinGrade = 3;
                        progressionStageId = stamFarm;
                        maxedBoss5Defeats = 0;
                        retriedAfterUpgradeThisStage = false;
                        progressionOpFailures = 0;
                        consecutiveDefeats = 0;
                        resultPopup.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "farming-boss5-gear";
                        return;
                    }
                    maxedBoss5Defeats++;
                    consecutiveDefeats = 0;
                    resultPopup.ClickRetryButtonByGamePad();
                    enteringBattleSince = now;
                    nextUi = now + 0.80f;
                    reason = "retrying";
                    return;
                }
                else
                {
                    int charId = control.CharacterId > 0 ? control.CharacterId : selectedCharacterId;
                    int attackType = ResolveCharAttackType(charId);
                    var inv = Native.GetInventorySnapshots(false);
                    if (!progressionRequireDpsGear)
                    {
                        progressionRequireDpsGear = true;
                        if (HasProgressionMaintenanceWork(retryStage, includeGreenRecycle: true))
                        {
                            if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                            retriedAfterUpgradeThisStage = false;
                            progressionOpFailures = 0;
                            consecutiveDefeats = 0;
                            progressionStageId = retryStage;
                            resultPopup.ClickExitButtonByGamePad();
                            nextUi = now + 0.70f;
                            reason = "returning-prep";
                            return;
                        }
                    }
                    var skills = Native.GetCharacterSkills(charId);
                    var equipped = Native.GetEquippedArtifacts(charId, false);
                    if (LoopRules.ShouldDetourForNonBoss5PowerFarm(retryStage, highestUnlockedStage, skills, equipped, staminaDetourRounds, charAttackType: attackType, inventory: inv))
                    {
                        if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                        staminaDetourReturnStage = retryStage;
                        staminaDetourPowerFarm = true;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        progressionStageId = LoopRules.ResolveProgressionFarmStage(retryStage, highestUnlockedStage, attackType, inv);
                        retriedAfterUpgradeThisStage = false;
                        progressionOpFailures = 0;
                        consecutiveDefeats = 0;
                        resultPopup.ClickExitButtonByGamePad();
                        nextUi = now + 0.70f;
                        reason = "farming-boss5-gear";
                        return;
                    }
                }

                // Stage 1-1 fallback: never block in Progression mode; return to prep if upgrades are ready, else retry directly.
                if (!Native.Ready(resultPopup)) { reason = "settling"; return; }
                consecutiveDefeats = 0;
                retriedAfterUpgradeThisStage = false;
                progressionOpFailures = 0;
                progressionStageId = retryStage > 0 ? retryStage : 1;
                if (HasProgressionMaintenanceWork(progressionStageId))
                {
                    resultPopup.ClickExitButtonByGamePad();
                    nextUi = now + 0.70f;
                    reason = "returning-prep";
                    return;
                }
                resultPopup.ClickRetryButtonByGamePad();
                enteringBattleSince = now;
                nextUi = now + 0.80f;
                reason = "retrying";
                return;
            }
            if (control.MaxConsecutiveDefeats > 0 && consecutiveDefeats >= control.MaxConsecutiveDefeats)
            {
                Finish("defeat-limit", consecutiveDefeats.ToString());
                return;
            }

            if (!Native.Ready(resultPopup)) { reason = "settling"; return; }

            int effCap = LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold);
            if (LoopRules.NeedsBagDismantle(artifactCount, 0, effCap))
            {
                if (LoopRules.CanDismantleAny(control))
                {
                    BeginDismantle(now);
                    resultPopup.ClickExitButtonByGamePad();
                    nextUi = now + 0.70f;
                    return;
                }
                Finish("bag-full", artifactCount + "/" + effCap);
                return;
            }

            if (control.CharacterId > 0 && selectedCharacterId != control.CharacterId)
            {
                resultPopup.ClickExitButtonByGamePad();
                nextUi = now + 0.70f;
                reason = "returning-prep";
                return;
            }

            string defBlock, defDetail;
            int desiredStage = ResolveActiveTargetStage(out defBlock, out defDetail);
            if (!string.IsNullOrEmpty(defBlock))
            {
                if (defBlock == "stage-locked") Fail(defBlock, defDetail);
                else Finish(defBlock, defDetail);
                return;
            }
            if ((control.StageId > 0 || control.Mode == "Boss5Farm" || (control.Mode == "FieldFarm" && control.FieldTreasureHunt))
                && activeStageId > 0 && desiredStage != activeStageId)
            {
                resultPopup.ClickExitButtonByGamePad();
                nextUi = now + 0.70f;
                reason = "switching-stage";
                return;
            }

            if (control.Mode == "Progression" && HasProgressionMaintenanceWork(desiredStage))
            {
                resultPopup.ClickExitButtonByGamePad();
                nextUi = now + 0.70f;
                reason = "returning-prep";
                return;
            }

            resultPopup.ClickRetryButtonByGamePad();
            enteringBattleSince = now;
            nextUi = now + 0.80f;
            reason = "retrying";
        }

        TreasureHuntPlan ComputeTreasureHuntPlan()
        {
            return LoopRules.PlanTreasureHunt(highestUnlockedStage, Native.GetStageGrade3Catalog(), Native.GetOwnedGrade3ArtifactIds());
        }

        int ResolveActiveTargetStage(out string blockReason, out string blockDetail)
        {
            blockReason = "";
            blockDetail = "";
            if (control.Mode == "FieldFarm" && control.FieldTreasureHunt)
            {
                treasurePlan = ComputeTreasureHuntPlan();
                if (treasurePlan.Status == "needs-difficulty-2")
                {
                    blockReason = "treasure-needs-diff2";
                    blockDetail = "Highest=" + highestUnlockedStage;
                    return 0;
                }
                if (treasurePlan.Status == "complete")
                {
                    blockReason = "treasure-complete";
                    blockDetail = treasurePlan.TotalOwnedUnlocked + "/" + treasurePlan.TotalExpectedUnlocked;
                    return 0;
                }
                return treasurePlan.NextStageId;
            }
            if (control.Mode == "Boss5Farm")
            {
                int b5 = LoopRules.ResolveBoss5Stage(control.StageId, highestUnlockedStage);
                if (b5 == 0)
                {
                    blockReason = "stage-locked";
                    blockDetail = "Stage 5";
                    return 0;
                }
                return b5;
            }
            if (control.Mode == "Progression")
            {
                if (control.StageId == 0 && allStagesCleared)
                {
                    blockReason = "progression-complete";
                    blockDetail = LoopRules.MaxStageId + "/" + LoopRules.MaxStageId;
                    return 0;
                }
                if (progressionStageId <= 0)
                    progressionStageId = LoopRules.ResolveTargetStage(control, highestUnlockedStage, activeStageId);
                return progressionStageId;
            }
            return LoopRules.ResolveTargetStage(control, highestUnlockedStage, activeStageId);
        }

        int ResolveCharAttackType(int charId)
        {
            for (int i = 0; i < characters.Length; i++)
                if (characters[i].Id == charId) return characters[i].AttackType;
            return charId == 102 ? 1 : 0;
        }

        List<ArtifactSnapshot> BuildInventoryWithBattleRewards()
        {
            var inv = Native.GetInventorySnapshots(false);
            var master = Native.GetMasterInfo(Native.GetRunner());
            if (master != null && master.Rewards != null)
            {
                for (int i = 0; i < master.Rewards.Count; i++)
                {
                    var r = master.Rewards[i];
                    if (r.ItemType != 74) continue;
                    var tbl = Native.GetArtifactTable(r.ItemId);
                    if (tbl == null) continue;
                    inv.Add(new ArtifactSnapshot
                    {
                        InstanceId = -(i + 1),
                        ArtifactId = tbl.Id,
                        Grade = tbl.Grade,
                        SetType = tbl.SetType,
                        PartsType = tbl.PartsType,
                        AttackType = tbl.AttackType,
                        Level = 0,
                        MaxLevel = tbl.MaxLevel > 0 ? tbl.MaxLevel : 10,
                        EquipCharacterId = 0,
                        IsActive = true
                    });
                }
            }
            return inv;
        }

        long PendingVictoryCrystals()
        {
            var master = Native.GetMasterInfo(Native.GetRunner());
            if (master == null || !master.IsClearStage) return 0L;
            long sum = 0L;
            if (master.Rewards != null)
            {
                for (int i = 0; i < master.Rewards.Count; i++)
                    if (master.Rewards[i].ItemType == 73) sum += master.Rewards[i].ItemCount;
            }
            // Also include first-clear stage reward crystals (LifeActionStageTable.ClearRewardCount), which the
            // server credits upon settling Victory rather than inside master.Rewards!
            int clearedId = activeStageId > 0 ? activeStageId : master.StageId;
            if (clearedId > 0 && !stages.Any(s => s.Id == clearedId && s.Cleared))
            {
                var stTbl = Native.FindStageTable(clearedId);
                if (stTbl != null && stTbl.ClearRewardType != null && stTbl.ClearRewardCount != null)
                {
                    int n = Math.Min(stTbl.ClearRewardType.Count, stTbl.ClearRewardCount.Count);
                    for (int i = 0; i < n; i++)
                        if (stTbl.ClearRewardType[i] == 73) sum += stTbl.ClearRewardCount[i];
                }
            }
            return sum;
        }

        bool HasPendingHighGradeDrop(int charId)
        {
            var master = Native.GetMasterInfo(Native.GetRunner());
            if (master == null || !master.IsClearStage || master.Rewards == null) return false;
            int attackType = ResolveCharAttackType(charId);
            var eq = Native.GetEquippedArtifacts(charId, false);
            int[] equippedGrade = new int[4];
            for (int i = 0; i < eq.Count; i++)
                if (eq[i].PartsType >= 1 && eq[i].PartsType <= 3) equippedGrade[eq[i].PartsType] = eq[i].Grade;
            for (int i = 0; i < master.Rewards.Count; i++)
            {
                var r = master.Rewards[i];
                if (r.ItemType != 74) continue;
                var tbl = Native.GetArtifactTable(r.ItemId);
                if (tbl == null || tbl.PartsType < 1 || tbl.PartsType > 3) continue;
                if (tbl.AttackType != 2 && tbl.AttackType != attackType) continue;
                if (tbl.Grade >= 2 && tbl.Grade > equippedGrade[tbl.PartsType]) return true;
            }
            return false;
        }

        bool ShouldPreferDpsGear(int nextStageId, int attackType, IList<ArtifactSnapshot> inv, bool preferStamina)
        {
            if (preferStamina) return false;
            if (progressionRequireDpsGear) return true;
            if (nextStageId >= 4 && nextStageId % 5 == 4 && LoopRules.HasCompleteOffensiveSet(inv, attackType, minGrade: 2))
                return true;
            if (staminaDetourReturnStage > 0 && !LoopRules.IsBoss5Stage(staminaDetourReturnStage)
                && LoopRules.HasCompleteOffensiveSet(inv, attackType, minGrade: 2))
                return true;
            return false;
        }

        bool HasProgressionMaintenanceWork(int nextStageId, bool includeGreenRecycle = false)
        {
            int charId = control.CharacterId > 0 ? control.CharacterId : selectedCharacterId;
            int attackType = ResolveCharAttackType(charId);
            var inv = Native.GetInventorySnapshots(false);
            bool targetingBoss5 = LoopRules.IsBoss5Stage(nextStageId) || LoopRules.IsBoss5Stage(staminaDetourReturnStage);
            bool autoStaminaBoss5 = (nextStageId >= 10 || staminaDetourReturnStage >= 10) && targetingBoss5 && LoopRules.HasCompleteStaminaSet(inv, charId, minGrade: 2);
            bool preferStamina = (progressionUseStaminaSet || autoStaminaBoss5) && targetingBoss5;
            bool preferDps = ShouldPreferDpsGear(nextStageId, attackType, inv, preferStamina);
            long pendingCrystals = PendingVictoryCrystals();
            long crystals = Native.GetManaCrystal() + pendingCrystals;
            if (GearPlanner.ChooseNextSkillUpgrade(Native.GetCharacterSkills(charId), crystals) != null)
                return true;
            var setBonuses = Native.GetSetBonuses();
            var loadout = GearPlanner.ChooseBestLoadout(charId, attackType, inv, setBonuses, preferStamina, preferDps);
            if (loadout.HasUpgrade)
                return true;
            if (includeGreenRecycle)
            {
                if (LoopRules.UsesMergeForExcess(control))
                {
                    var mergeTriple = GearPlanner.ChooseMergeTriple(charId, attackType, inv, control.DismantleGrade1, control.DismantleGrade2, proactiveProgression: true);
                    int mergePrice;
                    if (mergeTriple != null && Native.CanAffordArtifactCombine(mergeTriple, pendingCrystals, out mergePrice))
                        return true;
                }
                else if (GearPlanner.ChooseObsoleteGrade1ToDismantle(charId, attackType, inv).Count >= 4)
                {
                    return true;
                }
            }
            var invWithAfford = Native.GetInventorySnapshots(true, pendingCrystals);
            var upgradeTargets = GearPlanner.SelectUpgradeCandidates(charId, attackType, invWithAfford, setBonuses, preferStamina, preferDps);
            if (GearPlanner.ChooseArtifactToUpgrade(upgradeTargets, preferStamina, allowGrade1: true) != null)
                return true;
            return false;
        }

        bool TryProgressionMaintenance(float now, AvatarActionMonsterHuntUI prepUi, int nextStageId)
        {
            if (progressionOpInFlight)
            {
                if (progressionOpDone)
                {
                    progressionOpInFlight = false;
                    progressionOpDone = false;
                    if (!progressionOpOk) progressionOpFailures++;
                    else progressionOpFailures = 0;
                    try { prepUi.RefreshSelectedCharacter(); } catch { }
                    nextUi = now + 0.35f;
                    return true;
                }
                if (now - progressionOpSince > 6.5f)
                {
                    progressionOpInFlight = false;
                    progressionOpFailures++;
                    nextUi = now + 0.35f;
                    return true;
                }
                return true;
            }
            if (progressionOpFailures >= 3) return false;

            int charId = selectedCharacterId;
            int attackType = ResolveCharAttackType(charId);
            var inv = Native.GetInventorySnapshots(false);
            bool targetingBoss5 = LoopRules.IsBoss5Stage(nextStageId) || LoopRules.IsBoss5Stage(staminaDetourReturnStage);
            bool autoStaminaBoss5 = (nextStageId >= 10 || staminaDetourReturnStage >= 10) && targetingBoss5 && LoopRules.HasCompleteStaminaSet(inv, charId, minGrade: 2);
            bool preferStamina = (progressionUseStaminaSet || autoStaminaBoss5) && targetingBoss5;
            if (autoStaminaBoss5) progressionUseStaminaSet = true;
            bool preferDps = ShouldPreferDpsGear(nextStageId, attackType, inv, preferStamina);

            // 1. Equip strongest compatible artifacts FIRST so newly obtained blue/gold pieces replace old green ones
            var loadout = GearPlanner.ChooseBestLoadout(charId, attackType, inv, Native.GetSetBonuses(), preferStamina, preferDps);
            if (loadout.HasUpgrade)
            {
                var piece = loadout.PiecesToEquip[0];
                progressionOpInFlight = true;
                progressionOpDone = false;
                progressionOpOk = false;
                progressionOpSince = now;
                reason = "equipping-gear";
                bool unequipFromOther = piece.EquipCharacterId > 0 && piece.EquipCharacterId != charId;
                if (!Native.EquipArtifactAsync(piece.InstanceId, charId, unequipFromOther, ok =>
                {
                    progressionOpOk = ok;
                    progressionOpDone = true;
                    if (ok) sessionEquipChanges++;
                }))
                {
                    progressionOpInFlight = false;
                    progressionOpFailures++;
                }
                return true;
            }

            // 2. When using Dismantle (default), recycle obsolete unequipped unlocked Grade 1 (green) gear into ManaCrystals FIRST so upgrades can spend them
            bool useMerge = LoopRules.UsesMergeForExcess(control);
            if (!useMerge)
            {
                var obsoleteGreen = GearPlanner.ChooseObsoleteGrade1ToDismantle(charId, attackType, inv);
                if (obsoleteGreen.Count > 0)
                {
                    progressionOpInFlight = true;
                    progressionOpDone = false;
                    progressionOpOk = false;
                    progressionOpSince = now;
                    reason = "dismantling";
                    if (!Native.SplitArtifactsAsync(obsoleteGreen, ok =>
                    {
                        progressionOpOk = ok;
                        progressionOpDone = true;
                        if (ok) dismantleCount++;
                    }))
                    {
                        progressionOpInFlight = false;
                        progressionOpFailures++;
                    }
                    return true;
                }
            }

            // 3. Upgrade character skill levels using both battle crystals and freshly refunded dismantle crystals
            var nextSkill = GearPlanner.ChooseNextSkillUpgrade(Native.GetCharacterSkills(charId), Native.GetManaCrystal());
            if (nextSkill != null)
            {
                progressionOpInFlight = true;
                progressionOpDone = false;
                progressionOpOk = false;
                progressionOpSince = now;
                reason = "upgrading-skill";
                if (!Native.UpgradeSkillAsync(charId, nextSkill.SkillGroupId, ok =>
                {
                    progressionOpOk = ok;
                    progressionOpDone = true;
                    if (ok) sessionSkillUpgrades++;
                }))
                {
                    progressionOpInFlight = false;
                    progressionOpFailures++;
                }
                return true;
            }

            // 4. Upgrade target loadout artifacts evaluated at MaxLevel potential (so unenhanced Grade 3 Purples in the bag
            //    are upgraded directly until their live stats surpass an enhanced Grade 2 Blue, instead of being ignored!)
            var invWithAfford = Native.GetInventorySnapshots(true);
            var upgradeTargets = GearPlanner.SelectUpgradeCandidates(charId, attackType, invWithAfford, Native.GetSetBonuses(), preferStamina, preferDps);
            var nextArt = GearPlanner.ChooseArtifactToUpgrade(upgradeTargets, preferStamina, allowGrade1: true);
            if (nextArt != null)
            {
                progressionOpInFlight = true;
                progressionOpDone = false;
                progressionOpOk = false;
                progressionOpSince = now;
                reason = "upgrading-gear";
                if (!Native.UpgradeArtifactAsync(nextArt.InstanceId, 1, ok =>
                {
                    progressionOpOk = ok;
                    progressionOpDone = true;
                    if (ok) sessionArtifactUpgrades++;
                }))
                {
                    progressionOpInFlight = false;
                    progressionOpFailures++;
                }
                return true;
            }

            // 5. When user opted into Merge for excess gear, merge obsolete same-grade triples AFTER affordable skill/gear upgrades
            if (useMerge)
            {
                var mergeTriple = GearPlanner.ChooseMergeTriple(charId, attackType, inv, control.DismantleGrade1, control.DismantleGrade2, proactiveProgression: true);
                int mergePrice;
                if (mergeTriple != null && Native.CanAffordArtifactCombine(mergeTriple, 0L, out mergePrice))
                {
                    progressionOpInFlight = true;
                    progressionOpDone = false;
                    progressionOpOk = false;
                    progressionOpSince = now;
                    reason = "merging";
                    if (!Native.CombineArtifactsAsync(mergeTriple, ok =>
                    {
                        progressionOpOk = ok;
                        progressionOpDone = true;
                        if (ok) dismantleCount++;
                    }))
                    {
                        progressionOpInFlight = false;
                        progressionOpFailures++;
                    }
                    return true;
                }
            }

            return false;
        }

        void HandleFieldFarmGiveUp(float now, AvatarActionMonsterHuntUI prepUi, AvatarActionBattleGiveUpPopupUI giveUpPopup, AvatarActionPausePopupUI pausePopup, LifeActionGameFieldDefaultUI hud)
        {
            Release();
            if (prepUi != null)
            {
                fieldFarmGiveUpPending = false;
                if (currentBattleId > 0 && lastSettledBattleId != currentBattleId)
                {
                    lastSettledBattleId = currentBattleId;
                    completedRounds++;
                    consecutiveDefeats = 0;
                    CreditBattleRewards();
                }
                nextUi = now + 0.45f;
                reason = "preparing";
                return;
            }
            if (giveUpPopup != null)
            {
                if (Native.Ready(giveUpPopup))
                {
                    giveUpPopup.ClickOkButtonByGamePad();
                    nextUi = now + 0.75f;
                }
                reason = "restarting-farm";
                return;
            }
            if (pausePopup != null)
            {
                if (Native.Ready(pausePopup))
                {
                    pausePopup.ClickGiveUpButtonByGamePad();
                    nextUi = now + 0.45f;
                }
                reason = "restarting-farm";
                return;
            }
            if (hud != null)
            {
                hud.ClickPauseButtonByGamePad();
                nextUi = now + 0.45f;
                reason = "restarting-farm";
            }
        }

        void HandleFieldStallRestart(float now, AvatarActionMonsterHuntUI prepUi, AvatarActionBattleGiveUpPopupUI giveUpPopup, AvatarActionPausePopupUI pausePopup, LifeActionGameFieldDefaultUI hud)
        {
            Release();
            if (prepUi != null)
            {
                fieldStallRestartPending = false;
                nextUi = now + 0.45f;
                reason = "restarting-stage";
                return;
            }
            if (giveUpPopup != null)
            {
                if (Native.Ready(giveUpPopup))
                {
                    giveUpPopup.ClickOkButtonByGamePad();
                    nextUi = now + 0.75f;
                }
                reason = "restarting-stage";
                return;
            }
            if (pausePopup != null)
            {
                if (Native.Ready(pausePopup))
                {
                    pausePopup.ClickGiveUpButtonByGamePad();
                    nextUi = now + 0.45f;
                }
                reason = "restarting-stage";
                return;
            }
            if (hud != null)
            {
                hud.ClickPauseButtonByGamePad();
                nextUi = now + 0.45f;
                reason = "restarting-stage";
            }
        }

        void HandleBossStalemateGiveUp(float now, AvatarActionMonsterHuntUI prepUi, AvatarActionBattleGiveUpPopupUI giveUpPopup, AvatarActionPausePopupUI pausePopup, LifeActionGameFieldDefaultUI hud)
        {
            Release();
            if (prepUi != null)
            {
                bossStalemateGiveUpPending = false;
                bossStalemateBestHp = 0;
                bossStalemateBestAt = 0f;
                int retryStage = activeStageId > 0 ? activeStageId : progressionStageId;
                progressionOpFailures = 0;
                consecutiveDefeats = 0;
                if (staminaDetourReturnStage > 0)
                {
                    bool isDpsDetour = !LoopRules.IsBoss5Stage(staminaDetourReturnStage);
                    int lowerFarm = LoopRules.ResolveLowerProgressionFarmStage(retryStage, highestUnlockedStage, preferStaminaStage: !staminaDetourPowerFarm, preferDamageStage: isDpsDetour);
                    progressionStageId = lowerFarm;
                    staminaDetourSinceMaintenance = 0;
                    nextUi = now + 0.45f;
                    reason = staminaDetourPowerFarm ? "farming-boss5-gear" : "farming-stamina-set";
                    return;
                }
                if (HasProgressionMaintenanceWork(retryStage, includeGreenRecycle: true))
                {
                    progressionStageId = retryStage;
                    retriedAfterUpgradeThisStage = true;
                    nextUi = now + 0.45f;
                    reason = "returning-prep";
                    return;
                }
                int charId = control.CharacterId > 0 ? control.CharacterId : selectedCharacterId;
                if (LoopRules.IsBoss5Stage(retryStage))
                {
                    var inv = Native.GetInventorySnapshots(false);
                    if (!progressionUseStaminaSet && LoopRules.HasCompleteStaminaSet(inv, charId, minGrade: 1))
                    {
                        progressionUseStaminaSet = true;
                        retriedAfterUpgradeThisStage = false;
                        progressionStageId = retryStage;
                        nextUi = now + 0.45f;
                        reason = "returning-prep";
                        return;
                    }
                    int minGrade = LoopRules.ResolveStaminaDetourMinGrade(retryStage, highestUnlockedStage, inv, charId, progressionUseStaminaSet, staminaDetourRounds);
                    if (minGrade > 0)
                    {
                        staminaDetourReturnStage = retryStage;
                        staminaDetourPowerFarm = false;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        staminaDetourMinGrade = minGrade;
                        progressionStageId = LoopRules.ResolveStaminaFarmStage(highestUnlockedStage);
                        retriedAfterUpgradeThisStage = false;
                        nextUi = now + 0.45f;
                        reason = "farming-stamina-set";
                        return;
                    }
                    var equippedB5 = Native.GetEquippedArtifacts(charId, false);
                    var readiness = LoopRules.EvaluateBoss5Readiness(Native.GetCharacterSkills(charId), equippedB5);
                    if (LoopRules.ShouldDetourForPowerFarm(retryStage, highestUnlockedStage, readiness, staminaDetourRounds))
                    {
                        staminaDetourReturnStage = retryStage;
                        staminaDetourPowerFarm = true;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        staminaDetourMinGrade = 2;
                        progressionStageId = LoopRules.ResolveStaminaFarmStage(highestUnlockedStage);
                        retriedAfterUpgradeThisStage = false;
                        nextUi = now + 0.45f;
                        reason = "farming-boss5-gear";
                        return;
                    }
                    int stamFarm = LoopRules.ResolveStaminaFarmStage(highestUnlockedStage);
                    if (stamFarm >= 8 && LoopRules.HasUnmaxedGradeStaminaSet(equippedB5))
                    {
                        staminaDetourReturnStage = retryStage;
                        staminaDetourPowerFarm = true;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        staminaDetourMinGrade = 3;
                        progressionStageId = stamFarm;
                        retriedAfterUpgradeThisStage = false;
                        nextUi = now + 0.45f;
                        reason = "farming-boss5-gear";
                        return;
                    }
                }
                else
                {
                    int attackType = ResolveCharAttackType(charId);
                    var inv = Native.GetInventorySnapshots(false);
                    if (!progressionRequireDpsGear)
                    {
                        progressionRequireDpsGear = true;
                        if (HasProgressionMaintenanceWork(retryStage, includeGreenRecycle: true))
                        {
                            progressionStageId = retryStage;
                            retriedAfterUpgradeThisStage = false;
                            nextUi = now + 0.45f;
                            reason = "returning-prep";
                            return;
                        }
                    }
                    var skills = Native.GetCharacterSkills(charId);
                    var equipped = Native.GetEquippedArtifacts(charId, false);
                    if (LoopRules.ShouldDetourForNonBoss5PowerFarm(retryStage, highestUnlockedStage, skills, equipped, staminaDetourRounds, charAttackType: attackType, inventory: inv))
                    {
                        staminaDetourReturnStage = retryStage;
                        staminaDetourPowerFarm = true;
                        staminaDetourBatchRounds = 0;
                        staminaDetourSinceMaintenance = 0;
                        progressionStageId = LoopRules.ResolveProgressionFarmStage(retryStage, highestUnlockedStage, attackType, inv);
                        retriedAfterUpgradeThisStage = false;
                        nextUi = now + 0.45f;
                        reason = "farming-boss5-gear";
                        return;
                    }
                }
                // Never block in Progression mode: re-enter the frontier stage cleanly.
                progressionStageId = retryStage > 0 ? retryStage : 1;
                retriedAfterUpgradeThisStage = false;
                nextUi = now + 0.45f;
                reason = "returning-prep";
                return;
            }
            if (giveUpPopup != null)
            {
                if (Native.Ready(giveUpPopup))
                {
                    giveUpPopup.ClickOkButtonByGamePad();
                    nextUi = now + 0.75f;
                }
                reason = "returning-prep";
                return;
            }
            if (pausePopup != null)
            {
                if (Native.Ready(pausePopup))
                {
                    pausePopup.ClickGiveUpButtonByGamePad();
                    nextUi = now + 0.45f;
                }
                reason = "returning-prep";
                return;
            }
            if (hud != null)
            {
                hud.ClickPauseButtonByGamePad();
                nextUi = now + 0.45f;
                reason = "returning-prep";
            }
        }

        void BeginDismantle(float now)
        {
            dismantlePending = true;
            dismantleTogglesApplied = false;
            dismantleSubmitted = false;
            dismantleConfirmed = false;
            combineOpInFlight = false;
            combineOpDone = false;
            combineOpOk = false;
            combineBatchSuccesses = 0;
            combineBatchFailures = 0;
            dismantleCountBefore = artifactCount;
            dismantleStepSince = now;
            reason = LoopRules.UsesMergeForExcess(control) ? "merging" : "dismantling";
        }

        void HandleAutoDismantle(float now, RewardReceivePopupUI rewardPopup, AvatarActionDecompositionPopupUI decompPopup,
            AvatarActionMonsterHuntUI prepUi, AvatarActionStageUI stageUi, LifeActionRightResultUI rightResult,
            AvatarActionResultPopupUI resultPopup, AvatarActionPausePopupUI pausePopup, AvatarActionBattleGiveUpPopupUI giveUpPopup,
            LifeActionGameFieldDefaultUI hud)
        {
            Release();
            bool useMerge = LoopRules.UsesMergeForExcess(control);
            reason = useMerge ? "merging" : "dismantling";

            if (now - dismantleStepSince > 25f)
            {
                Fail("dismantle-timeout", topUiName);
                return;
            }

            // 1. Reward popup after successful dismantle
            if (rewardPopup != null)
            {
                if (Native.Ready(rewardPopup) && rewardPopup.CanCloseUI())
                {
                    rewardPopup.CloseUI();
                    dismantleStepSince = now;
                    nextUi = now + 0.45f;
                }
                return;
            }

            // 2. Confirmation popup (AvatarActionDecompositionPopupUI)
            if (decompPopup != null)
            {
                if (dismantleSubmitted && !dismantleConfirmed && Native.Ready(decompPopup))
                {
                    if (Native.ClickFieldOnUi(decompPopup, "_okBtn"))
                    {
                        dismantleConfirmed = true;
                        dismantleStepSince = now;
                        nextUi = now + 0.65f;
                    }
                }
                return;
            }

            // 3. Navigate back to AvatarActionMonsterHuntUI if not there yet
            if (rightResult != null) { if (Native.Ready(rightResult)) { rightResult.ClickExitButtonByGamePad(); nextUi = now + 0.70f; dismantleStepSince = now; } return; }
            if (resultPopup != null) { if (Native.Ready(resultPopup)) { resultPopup.ClickExitButtonByGamePad(); nextUi = now + 0.70f; dismantleStepSince = now; } return; }
            if (giveUpPopup != null) { if (Native.Ready(giveUpPopup)) { giveUpPopup.ClickOkButtonByGamePad(); nextUi = now + 0.70f; dismantleStepSince = now; } return; }
            if (pausePopup != null) { if (Native.Ready(pausePopup)) { pausePopup.ClickGiveUpButtonByGamePad(); nextUi = now + 0.45f; dismantleStepSince = now; } return; }
            if (stageUi != null) { if (Native.Ready(stageUi)) { stageUi.CloseUI(); nextUi = now + 0.45f; dismantleStepSince = now; } return; }
            if (hud != null && prepUi == null) { hud.ClickPauseButtonByGamePad(); nextUi = now + 0.45f; dismantleStepSince = now; return; }

            if (prepUi == null || !Native.Ready(prepUi)) return;

            // 3b. Merge mode: execute native 3-into-1 same-grade combines directly on PrepUi (no animation/UI lock)
            if (useMerge)
            {
                HandleAutoMergeBatch(now, prepUi);
                return;
            }

            // 4. Completion check after confirmation closed (wait up to 3.5s for server split response & reward popup)
            if (dismantleConfirmed)
            {
                int countNow = Native.GetArtifactCount();
                artifactCount = countNow;
                if (countNow >= dismantleCountBefore && now - dismantleStepSince < 3.5f)
                {
                    reason = "claiming";
                    return;
                }
                dismantlePending = false;
                dismantleTogglesApplied = false;
                dismantleSubmitted = false;
                dismantleConfirmed = false;
                combineOpInFlight = false;
                combineOpDone = false;
                combineOpOk = false;
                combineBatchSuccesses = 0;
                combineBatchFailures = 0;
                prepUi.SelectTabMenu(0);
                nextUi = now + 0.45f;

                int effCap = LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold);
                if (LoopRules.DismantleMadeNoProgress(dismantleCountBefore, countNow, effCap))
                {
                    Finish("bag-full-protected", countNow + "/" + effCap);
                    return;
                }
                dismantleCount++;
                reason = "preparing";
                return;
            }

            // 5. Switch to Artifact tab (index 2)
            var equipTab = Native.Field(prepUi, "_artifactTab") as Component;
            if (equipTab == null || !equipTab.gameObject.activeInHierarchy)
            {
                prepUi.SelectTabMenu(2);
                dismantleStepSince = now;
                nextUi = now + 0.35f;
                return;
            }

            // 6. Open Dismantle mode (CurrentMode == 2)
            int curMode = Native.I(equipTab, "CurrentMode");
            var dismantlePanel = Native.Field(equipTab, "_dismantlePanel") as Component;
            if (curMode != 2 || dismantlePanel == null || !dismantlePanel.gameObject.activeInHierarchy)
            {
                if (Native.ClickTab(equipTab, "_dismantleBtn"))
                {
                    dismantleTogglesApplied = false;
                    dismantleStepSince = now;
                    nextUi = now + 0.35f;
                }
                return;
            }

            // 7. Open the grade filter drawer (_optionRoot starts inactive in AvatarActionDismantlePanel.Open),
            //    then toggle ONLY configured unenhanced/unlocked/unequipped Grade 1 and/or Grade 2.
            //    NEVER touch _grade3All or _eforceInclude!
            if (!dismantleTogglesApplied)
            {
                var optionRoot = Native.AsGo(Native.Field(dismantlePanel, "_optionRoot"));
                if (optionRoot != null && !optionRoot.activeInHierarchy)
                {
                    if (Native.ClickTab(dismantlePanel, "_optionBtn"))
                    {
                        dismantleStepSince = now;
                        nextUi = now + 0.25f;
                    }
                    return;
                }
                bool clicked = true;
                if (control.DismantleGrade1) clicked &= Native.ClickTab(dismantlePanel, "_grade1All");
                if (control.DismantleGrade2) clicked &= Native.ClickTab(dismantlePanel, "_grade2All");
                if (!clicked) return;
                dismantleTogglesApplied = true;
                dismantleStepSince = now;
                nextUi = now + 0.30f;
                return;
            }

            // 8. Verify selected count via _equipListPanel.GetDismantleSet() (HashSet<long> implements ICollection<T>, NOT non-generic ICollection!)
            var listPanel = Native.Field(dismantlePanel, "_equipListPanel") as Component;
            var dismantleSet = listPanel == null ? null : Native.Invoke(listPanel, "GetDismantleSet");
            int selectedCount = dismantleSet == null ? 0 : Native.I(dismantleSet, "Count");
            if (selectedCount <= 0)
            {
                // All slots are protected (Grade 3 / enhanced / locked / equipped)! Stop cleanly!
                Native.ClickTab(dismantlePanel, "_cancelBtn");
                prepUi.SelectTabMenu(0);
                dismantlePending = false;
                Finish("bag-full-protected", artifactCount + "/" + LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold));
                return;
            }

            // 9. Snapshot exact pre-split bag count and click OK to open AvatarActionDecompositionPopupUI
            if (!dismantleSubmitted)
            {
                dismantleCountBefore = Native.GetArtifactCount();
                if (Native.ClickTab(dismantlePanel, "_okBtn"))
                {
                    dismantleSubmitted = true;
                    dismantleStepSince = now;
                    nextUi = now + 0.50f;
                }
            }
        }

        void HandleAutoMergeBatch(float now, AvatarActionMonsterHuntUI prepUi)
        {
            if (combineOpInFlight)
            {
                if (combineOpDone)
                {
                    combineOpInFlight = false;
                    combineOpDone = false;
                    dismantleStepSince = now;
                    if (combineOpOk)
                    {
                        combineBatchFailures = 0;
                        combineBatchSuccesses++;
                        dismantleCount++;
                    }
                    else
                    {
                        combineBatchFailures++;
                    }
                    try { prepUi.RefreshSelectedCharacter(); } catch { }
                    nextUi = now + 0.25f;
                    return;
                }
                if (now - combineOpSince > 6.5f)
                {
                    combineOpInFlight = false;
                    combineBatchFailures++;
                    dismantleStepSince = now;
                    nextUi = now + 0.35f;
                }
                return;
            }

            int countNow = Native.GetArtifactCount();
            artifactCount = countNow;
            int effCap = LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold);
            int charId = control.CharacterId > 0 ? control.CharacterId : selectedCharacterId;
            var inv = Native.GetInventorySnapshots(false);
            var triple = GearPlanner.ChooseMergeTriple(charId, ResolveCharAttackType(charId), inv, control.DismantleGrade1, control.DismantleGrade2, proactiveProgression: false);
            int combinePrice = LoopRules.DefaultCombineCrystalCost;
            bool affordable = triple != null && Native.CanAffordArtifactCombine(triple, 0L, out combinePrice);

            if (combineBatchSuccesses >= 80 || combineBatchFailures >= 3 || triple == null || !affordable)
            {
                dismantlePending = false;
                combineOpInFlight = false;
                combineOpDone = false;
                prepUi.SelectTabMenu(0);
                nextUi = now + 0.40f;

                if (effCap > 0 && countNow >= effCap)
                {
                    long curCrystals = Native.GetManaCrystal();
                    if (triple != null && !affordable && curCrystals < combinePrice)
                        Finish("bag-full-no-crystals", countNow + "/" + effCap + " (" + curCrystals + "/" + combinePrice + ")");
                    else
                        Finish("bag-full-protected", countNow + "/" + effCap);
                    return;
                }
                reason = "preparing";
                return;
            }

            combineOpInFlight = true;
            combineOpDone = false;
            combineOpOk = false;
            combineOpSince = now;
            dismantleStepSince = now;
            reason = "merging";
            if (!Native.CombineArtifactsAsync(triple, ok =>
            {
                combineOpOk = ok;
                combineOpDone = true;
            }))
            {
                combineOpInFlight = false;
                combineBatchFailures++;
            }
        }

        // --- Real-Time 20Hz Combat & Dungeon Navigation Engine (zero FindObjectsOfType, <= 24 NavMesh raycasts/tick) ---
        void TickCombat()
        {
            tickWatch.Restart();
            try
            {
                TickCombatCore();
            }
            finally
            {
                tickWatch.Stop();
                double ms = tickWatch.Elapsed.TotalMilliseconds;
                tickMsSum += ms;
                tickCount++;
                if (ms > maxTickMs) maxTickMs = ms;
            }
        }

        void TickCombatCore()
        {
            float now = Time.realtimeSinceStartup;
            var hud = cachedHud != null && cachedHud.gameObject.activeInHierarchy ? cachedHud : null;
            if (hud == null)
            {
                for (int i = 0; i < activeUis.Length; i++)
                    if (activeUis[i] is LifeActionGameFieldDefaultUI h && h.gameObject.activeInHierarchy) { hud = h; break; }
                cachedHud = hud;
            }
            if (hud == null) { Release(); return; }

            var runner = Native.GetRunner();
            var entities = Native.GetCombatEntities(runner);
            var controllers = Native.GetCombatControllers(runner);
            if (entities == null || controllers == null) { Release(); return; }

            // Cache ViewControllers & Boss Room geometry once per battle (eliminates 100% of FindObjectsOfType during combat!)
            if (cachedEntityView == null || !cachedEntityView.gameObject.activeInHierarchy)
                cachedEntityView = Native.FindActive<LifeActionEntityViewController>();
            if (!bossRoomResolved || bossRoomObj == null || bossTriggerCols.Count == 0)
                ResolveBossRoomGeometry();

            // Skip Boss intro cutscene cleanly
            if (Native.IsBossAlertPlaying(hud))
            {
                if (!skippedBossCutscene)
                {
                    skippedBossCutscene = true;
                    cachedEntityView?.SkipBossAppear();
                }
                bossRoomEntered = true;
                Release();
                combatAction = "boss-cutscene";
                return;
            }

            // Locate PlayerController & all live MonsterControllers directly from CombatCtx dictionary (zero scene scan!)
            LifeActionPlayerController playerCtrl = cachedPlayerCtrl != null && cachedPlayerCtrl.gameObject.activeInHierarchy ? cachedPlayerCtrl : null;
            enemySnapshots.Clear();
            EnemySnapshot bossSnap = null;
            foreach (var kv in controllers)
            {
                var ctrl = kv.Value;
                if (ctrl == null || !ctrl.gameObject.activeInHierarchy || !ctrl.enabled) continue;
                if (ctrl is LifeActionPlayerController pc)
                {
                    playerCtrl = pc;
                    cachedPlayerCtrl = pc;
                    continue;
                }
                var mc = ctrl as LifeActionMonsterController;
                if (mc == null || Native.CtrlIsDead(mc)) continue;
                int eid = Native.CtrlEntityIndex(mc);
                object ent = entities.Contains(eid) ? entities[eid] : null;
                int hp = ent != null ? Native.EntityHp(ent) : 1;
                if (hp <= 0) continue;
                int maxHp = ent != null ? Native.EntityMaxHp(ent) : 1;
                int et = ent != null ? Native.EntityType(ent) : 1;
                int spawnIdx = Native.MonsterSpawnIndex(mc);
                bool isBoss = et == 2 || spawnIdx == 9999;
                bool isElite = !isBoss && Native.IsMonsterElite(ent);
                Vector3 mp = mc.transform.position;
                Vector3 sp = Native.MonsterSpawnPos(mc);
                Vector3 mf = Native.MonsterForward(mc);
                bool inBossRoom = false;
                if (!isBoss && bossRoomResolved && !bossRoomEntered)
                {
                    inBossRoom = BossRoomGuard.IsEntityInBossRoom(
                        DistanceToBossRoomTriggerXZ(mp),
                        DistanceToBossRoomTriggerXZ(sp));
                    if (!inBossRoom && bossRoomObj != null)
                    {
                        var mcCol = mc.GetComponent<Collider>();
                        if (mcCol != null && (bossRoomObj.IsOverlapping(mcCol, mp) || bossRoomObj.IsOverlapping(mcCol, sp)))
                            inBossRoom = true;
                    }
                }

                SpawnDropMeta meta;
                spawnDropMeta.TryGetValue(spawnIdx, out meta);

                var snap = new EnemySnapshot
                {
                    Id = eid,
                    SpawnIndex = spawnIdx,
                    Position = new Point2(mp.x, mp.z),
                    SpawnPosition = new Point2(sp.x, sp.z),
                    Forward = new Point2(mf.x, mf.z).Normalized(),
                    Hp = hp,
                    MaxHp = maxHp,
                    IsBoss = isBoss,
                    IsElite = isElite,
                    InBossRoom = inBossRoom,
                    PatrolRange = 12.0,
                    HasLegendaryDrop = meta != null && meta.HasLegendary,
                    HasUniqueDrop = meta != null && meta.HasUnique,
                    CrystalDrop = meta != null ? meta.CrystalTotal : 0
                };
                enemySnapshots.Add(snap);
                if (isBoss) bossSnap = snap;
            }
            if (playerCtrl == null) { Release(); return; }

            int playerEntityId = Native.CtrlEntityIndex(playerCtrl);
            object playerEntity = entities.Contains(playerEntityId) ? entities[playerEntityId] : null;
            if (playerEntity == null)
            {
                foreach (DictionaryEntry kv in entities)
                    if (kv.Value != null && Native.EntityType(kv.Value) == 0) { playerEntity = kv.Value; playerEntityId = Native.EntityId(kv.Value); break; }
            }

            Vector3 playerPos3 = playerCtrl.transform.position;
            Point2 playerPos = new Point2(playerPos3.x, playerPos3.z);
            Vector3 pf3 = Native.PlayerForward(playerCtrl);
            Point2 playerFwd = new Point2(pf3.x, pf3.z).Normalized();

            // Detect Boss Room entry & Boss DPS stalemate watchdog (catches high-DEF regen stalls like Boss 3-4!)
            if (cachedPlayerCollider == null || cachedPlayerCollider.gameObject != playerCtrl.gameObject)
                cachedPlayerCollider = playerCtrl.GetComponent<Collider>();
            bool wallActive = bossOnEnterWallGo != null
                ? bossOnEnterWallGo.activeInHierarchy
                : (bossWallCol != null && bossWallCol.gameObject.activeInHierarchy && bossWallCol.enabled);
            bool inBossBounds = bossRoomResolved
                && (DistanceToBossRoomTriggerXZ(playerPos3) <= 0.01
                    || (bossRoomObj != null && cachedPlayerCollider != null && bossRoomObj.IsOverlapping(cachedPlayerCollider, playerPos3)));
            if (wallActive || inBossBounds) bossRoomEntered = true;

            // Field-clearing oscillation & zero-damage auto-restart watchdog (>30s back-and-forth without dealing damage).
            // Completely inert once inside the Boss Room.
            if (bossRoomEntered)
            {
                fieldOscillation.Reset();
            }
            else
            {
                bool dealtFieldDamage = TrackFieldEnemyDamage(entities, controllers);
                if (fieldOscillation.Update(now, playerPos, prevMove.LengthSq() > 0.01, false, dealtFieldDamage))
                {
                    fieldStallRestartPending = true;
                    fieldOscillation.Reset();
                    Release();
                    combatAction = "restarting-stage";
                    return;
                }
            }

            if (control.Mode == "Progression" && bossRoomEntered && bossSnap != null && bossSnap.MaxHp > 0 && bossSnap.Hp > 0)
            {
                if (bossStalemateBestHp <= 0)
                {
                    bossStalemateBestHp = bossSnap.Hp;
                    bossStalemateBestAt = now;
                }
                else
                {
                    int minDrop = LoopRules.BossStalemateProgressThreshold(activeStageId, bossSnap.MaxHp);
                    double stalemateTimeout = LoopRules.BossStalemateTimeoutSec(activeStageId);
                    if (bossSnap.Hp <= bossStalemateBestHp - minDrop)
                    {
                        bossStalemateBestHp = bossSnap.Hp;
                        bossStalemateBestAt = now;
                    }
                    else if (LoopRules.IsBossFightStalemated(now - bossStalemateBestAt, bossSnap.Hp, bossSnap.MaxHp, stalemateTimeout))
                    {
                        bossStalemateGiveUpPending = true;
                        Release();
                        combatAction = "returning-prep";
                        return;
                    }
                }
            }

            bool isFieldMode = LoopRules.ShouldClearFieldInBattle(control, staminaDetourReturnStage > 0);

            // Gather live ground drops directly from RewardItemViewController list ONLY in field modes (zero FindObjectsOfType!)
            lootSnapshots.Clear();
            if (isFieldMode && !bossRoomEntered)
            {
                if (cachedRewardView == null || !cachedRewardView.gameObject.activeInHierarchy)
                    cachedRewardView = Native.FindActive<LifeActionRewardItemViewController>();
                var rewardItems = Native.GetActiveRewardItems(cachedRewardView);
                if (rewardItems != null)
                {
                    for (int i = 0; i < rewardItems.Count; i++)
                    {
                        var ri = rewardItems[i];
                        if (ri == null || !ri.gameObject.activeInHierarchy || Native.RewardIsDone(ri)) continue;
                        int id = ri.GetInstanceID();
                        if (blacklistedLootIds.Contains(id)) continue;
                        int state = Native.RewardState(ri); // 0=Dropping,1=Idle,2=Looting,3=FlyToPlayer,4=Done
                        bool autoCollect = Native.RewardIsAutoCollect(ri);
                        var info = Native.RewardInfoOf(ri);
                        int itemType = info == null ? 0 : info.ItemType;
                        int itemId = info == null ? 0 : info.ItemId;
                        int grade = itemType == 74 ? Native.GetArtifactGrade(itemId) : 0;

                        // Respect built-in looting filter for artifacts (crystals itemType==73 always lootable!)
                        if (itemType == 74 && lootingType == 1 && grade < 2) continue;
                        if (itemType == 74 && lootingType == 2 && grade < 3) continue;

                        Vector3 gp = Native.RewardGroundPos(ri);
                        if (gp.sqrMagnitude <= 0.01f) gp = ri.transform.position;
                        bool lootInBossRoom = false;
                        if (bossRoomResolved)
                        {
                            lootInBossRoom = BossRoomGuard.IsLootInBossRoom(DistanceToBossRoomTriggerXZ(gp));
                            if (!lootInBossRoom && bossRoomObj != null)
                            {
                                var riCol = ri.GetComponent<Collider>();
                                if (riCol != null && bossRoomObj.IsOverlapping(riCol, gp))
                                    lootInBossRoom = true;
                            }
                        }
                        if (lootInBossRoom) continue;
                        lootSnapshots.Add(new LootSnapshot
                        {
                            Id = id,
                            Position = new Point2(gp.x, gp.z),
                            ItemType = itemType,
                            Grade = grade,
                            AutoCollect = autoCollect,
                            InFlight = state >= 2,
                            InBossRoom = false
                        });
                    }
                }
            }

            // Collect unified hazards (Indicators + ActiveRanges + Projectiles + SkillRunner predictive Target/Range/Projectile + Boss phase prediction)
            const double playerRadius = 0.35;
            double hpRatio = playerMaxHp > 0 ? (double)playerHp / playerMaxHp : 1.0;
            double incomingTargetHitEta;
            bool incomingTargetHitFromBoss;
            double targetChasingAuraRadius;
            double targetChasingAuraSpeed;
            bool hasChasingAuraLunge;
            Point2 targetChasingAuraLungeEnd;
            double upcomingChasingAuraEta;
            bool targetMovingChargeActive;
            Native.CollectHazards(
                runner, playerEntityId, playerPos3, hpRatio, playerRadius,
                controllers, entities, cachedEntityView, hazards,
                out incomingTargetHitEta, out incomingTargetHitFromBoss, out targetChasingAuraRadius, out targetChasingAuraSpeed,
                out hasChasingAuraLunge, out targetChasingAuraLungeEnd, out upcomingChasingAuraEta, out targetMovingChargeActive);
            lastUpcomingAuraEta = upcomingChasingAuraEta;
            lastPlayerX = playerPos3.x;
            lastPlayerZ = playerPos3.z;

            // Macro Objective Selection
            bool bossRushTransit = false;
            bool approachingLoot = false;
            EnemySnapshot target = null;
            Vector3? navDestination = null;
            bool targetBlockedByObstacle = false;

            // Filter out Boss, Boss-Room wild mobs (e.g. Stage 3-2 adds), permanently-unreachable mobs, and temporarily skipped mobs
            var eligibleFieldEnemies = new List<EnemySnapshot>(enemySnapshots.Count);
            var fallbackFieldEnemies = new List<EnemySnapshot>(enemySnapshots.Count);
            for (int i = 0; i < enemySnapshots.Count; i++)
            {
                var e = enemySnapshots[i];
                if (e.IsBoss || e.InBossRoom) continue;
                int failCnt;
                if (mobStallFailCounts.TryGetValue(e.Id, out failCnt) && failCnt >= 2) continue;
                fallbackFieldEnemies.Add(e);
                float skipUntil;
                if (tempSkippedMobUntil.TryGetValue(e.Id, out skipUntil) && now < skipUntil) continue;
                eligibleFieldEnemies.Add(e);
            }
            if (eligibleFieldEnemies.Count == 0 && fallbackFieldEnemies.Count > 0)
            {
                // All remaining field mobs were temporarily skipped; retry them now from our fresh position.
                tempSkippedMobUntil.Clear();
                eligibleFieldEnemies = fallbackFieldEnemies;
            }

            var camps = CampPlanner.GroupFieldCamps(eligibleFieldEnemies);
            int mobSum = 0;
            for (int i = 0; i < camps.Count; i++) mobSum += camps[i].AliveCount;
            fieldMobsRemaining = mobSum;
            if (lastFieldMobCount < 0 || mobSum < lastFieldMobCount || bossRoomEntered)
                lastFieldKillAt = now;
            lastFieldMobCount = mobSum;

            // Finish nearby camp mobs (<= 7.5m) before pausing to scoop drops so field clearing never ping-pongs mid-camp!
            // Prefer mobs with clear NavMesh + Physics line-of-sight over closer mobs separated by a fence/wall/pillar.
            EnemySnapshot closeThreat = null;
            double closeThreatDist = 7.5;
            bool closeThreatClearLos = false;
            for (int i = 0; i < eligibleFieldEnemies.Count; i++)
            {
                var e = eligibleFieldEnemies[i];
                double d = Point2.Distance(playerPos, e.Position);
                if (d >= 7.5) continue;
                var mp3 = new Vector3((float)e.Position.X, playerPos3.y, (float)e.Position.Z);
                bool clearLos = d <= 1.35 || !IsBlockedBetween(playerPos3, mp3, (float)d);
                bool better = closeThreat == null
                    || (clearLos && !closeThreatClearLos)
                    || (clearLos == closeThreatClearLos && d < closeThreatDist);
                if (better) { closeThreatDist = d; closeThreat = e; closeThreatClearLos = clearLos; }
            }

            if (bossRoomEntered)
            {
                // Inside Boss Room: focus Boss (or nearest remaining add in room)
                target = bossSnap;
                if (target == null && enemySnapshots.Count > 0)
                {
                    double bestD = double.PositiveInfinity;
                    for (int i = 0; i < enemySnapshots.Count; i++)
                    {
                        double d = Point2.DistanceSq(playerPos, enemySnapshots[i].Position);
                        if (d < bestD) { bestD = d; target = enemySnapshots[i]; }
                    }
                }
                if (target != null)
                {
                    double td = Point2.Distance(playerPos, target.Position);
                    var tp3 = new Vector3((float)target.Position.X, playerPos3.y, (float)target.Position.Z);
                    targetBlockedByObstacle = td > 1.35 && IsBlockedBetween(playerPos3, tp3, (float)td);
                    if (td > 5.0 || targetBlockedByObstacle)
                        navDestination = tp3;
                }
            }
            else if (!isFieldMode)
            {
                // BossRush / Progression: rush straight to BossRoom along NavMesh!
                bossRushTransit = true;
                navDestination = bossRoomCenter;
            }
            else
            {
                // FullClear / FieldFarm:
                // 1) If bag already hit cap in FieldFarm, stop & exit to settle/dismantle!
                int effCap = LoopRules.EffectiveSlotCap(slotCap, control.BagThreshold);
                if (control.Mode == "FieldFarm" && LoopRules.NeedsBagDismantle(artifactCount, CountCurrentBattleArtifacts(), effCap))
                {
                    fieldFarmGiveUpPending = true;
                    Release();
                    combatAction = "bag-full-exit";
                    return;
                }

                // 2) Scoop nearby ground drops (<= 6.5m) right after clearing the current camp, and sweep all drops once camps cleared.
                //    Keep currently-focused close drop (<= 3.2m) sticky unless a mob is directly on top of us (< 2.8m) to avoid loot/mob flicker.
                bool keepStickyLoot = focusedLootId != 0 && (closeThreat == null || closeThreatDist >= 2.8);
                double lootSearchRadius = camps.Count == 0 ? double.PositiveInfinity : (closeThreat == null ? 6.5 : (keepStickyLoot ? 3.2 : 0.0));
                var nextLoot = lootSearchRadius > 0 ? CampPlanner.ChooseNearestLoot(playerPos, lootSnapshots, lootSearchRadius) : null;
                if (nextLoot != null)
                {
                    if (focusedLootId != nextLoot.Id) { focusedLootId = nextLoot.Id; lootFocusSince = now; }
                    else if (now - lootFocusSince > 4.5f) { blacklistedLootIds.Add(nextLoot.Id); focusedLootId = 0; nextLoot = null; }
                }
                else focusedLootId = 0;

                if (nextLoot != null)
                {
                    double ld = Point2.Distance(playerPos, nextLoot.Position);
                    if (ld <= 4.8) approachingLoot = true;
                    if (ld > 0.85)
                        navDestination = new Vector3((float)nextLoot.Position.X, playerPos3.y, (float)nextLoot.Position.Z);
                    // Within 0.85m (< 2.0m SphereCollider radius): stand briefly so >= 0.1s dwell triggers FlyToPlayer
                    combatAction = "looting";
                }
                else if (camps.Count > 0)
                {
                    // Fight close aggro mob first, otherwise pick next camp using directional Legendary-aware non-skipping planner!
                    if (closeThreat != null)
                    {
                        target = closeThreat;
                    }
                    else
                    {
                        var camp = CampPlanner.ChooseNextCamp(playerPos, camps, preferLegendaryDirection: true);
                        EnemySnapshot bestMob = null;
                        double bestMobDistSq = double.PositiveInfinity;
                        for (int i = 0; i < camp.Enemies.Count; i++)
                        {
                            var m = camp.Enemies[i];
                            double dsq = Point2.DistanceSq(playerPos, m.Position);
                            bool better = bestMob == null
                                || (m.HasLegendaryDrop && !bestMob.HasLegendaryDrop)
                                || (m.HasLegendaryDrop == bestMob.HasLegendaryDrop && m.IsElite && !bestMob.IsElite)
                                || (m.HasLegendaryDrop == bestMob.HasLegendaryDrop && m.IsElite == bestMob.IsElite && dsq < bestMobDistSq);
                            if (better) { bestMob = m; bestMobDistSq = dsq; }
                        }
                        target = bestMob;
                    }
                    if (target != null)
                    {
                        double td = Point2.Distance(playerPos, target.Position);
                        var tp3 = new Vector3((float)target.Position.X, playerPos3.y, (float)target.Position.Z);
                        targetBlockedByObstacle = td > 1.35 && IsBlockedBetween(playerPos3, tp3, (float)td);

                        // Camp-level progress watchdog (immune to ping-ponging between 2 mobs in the same unreachable camp, even when SpawnIndex < 100!)
                        int campKey = target.SpawnIndex >= 100
                            ? (target.SpawnIndex / 100)
                            : (1000000 + ((int)Math.Floor(target.Position.X / 8.0) + 512) * 1024 + ((int)Math.Floor(target.Position.Z / 8.0) + 512));
                        bool damagedFocused = target.Id == focusedMobId && target.Hp < focusedMobHp;
                        if (campKey != focusedCampId)
                        {
                            focusedCampId = campKey;
                            focusedCampProgressAt = now;
                            focusedCampBestDist = td;
                            focusedCampUnsticks = 0;
                        }
                        else if (damagedFocused || td < focusedCampBestDist - 2.0)
                        {
                            focusedCampProgressAt = now;
                            if (td < focusedCampBestDist) focusedCampBestDist = td;
                            focusedCampUnsticks = 0;
                        }
                        focusedMobId = target.Id;
                        focusedMobHp = target.Hp;

                        float campStallSec = now - focusedCampProgressAt;
                        if (campStallSec > 3.0f)
                            targetBlockedByObstacle = true;
                        bool globalFieldStall = lastFieldKillAt > 0f && now - lastFieldKillAt > 45.0f;
                        if (campStallSec > 7.5f || focusedCampUnsticks >= 3 || globalFieldStall)
                        {
                            SkipStalledMobOrCamp(target, td, now, forcePermanent: globalFieldStall || focusedCampUnsticks >= 3);
                            focusedCampId = 0;
                            focusedMobId = 0;
                            focusedCampProgressAt = now;
                            focusedCampBestDist = double.PositiveInfinity;
                            focusedCampUnsticks = 0;
                            nextPath = 0;
                        }
                        if (td > 5.0 || targetBlockedByObstacle)
                            navDestination = tp3;
                    }
                }
                else
                {
                    // All field camps cleared and all eligible ground drops looted!
                    if (control.Mode == "FieldFarm")
                    {
                        fieldFarmGiveUpPending = true;
                        Release();
                        combatAction = "field-cleared";
                        return;
                    }
                    // FullClear: now rush into Boss Room!
                    bossRushTransit = true;
                    navDestination = bossRoomCenter;
                }
            }

            bool avoidBossRoom = isFieldMode && !bossRoomEntered && !bossRushTransit && bossRoomResolved && bossTriggerCols.Count > 0;
            float y = playerPos3.y;
            Func<Point2, double> distToBossRoom2D = avoidBossRoom
                ? (Func<Point2, double>)(p => DistanceToBossRoomTriggerXZ(new Vector3((float)p.X, y, (float)p.Z)))
                : null;

            // If a close field target's direct line crosses the Boss Room trigger, force NavMesh routing so we either go around or skip it!
            if (avoidBossRoom && target != null && !target.IsBoss && !navDestination.HasValue)
            {
                var directLine = new Vector3[] { playerPos3, new Vector3((float)target.Position.X, y, (float)target.Position.Z) };
                if (PathEntersBossRoom(directLine, y))
                {
                    targetBlockedByObstacle = true;
                    navDestination = directLine[1];
                }
            }

            // Compute NavMesh waypoint hint with corner edge push-off (0.65m arc around walls/pillars)
            Point2 navHint = new Point2(0, 0);
            bool hasNavHint = false;
            if (navDestination.HasValue)
            {
                Vector3 dest = navDestination.Value;
                if (now >= nextPath || navPath.corners == null || navPath.corners.Length < 2)
                {
                    nextPath = now + 0.25f;
                    Vector3 src = playerPos3;
                    if (NavMesh.SamplePosition(src, out var sHit, 4f, NavMesh.AllAreas)) src = sHit.position;
                    if (NavMesh.SamplePosition(dest, out var dHit, 5f, NavMesh.AllAreas)) dest = dHit.position;
                    NavMesh.CalculatePath(src, dest, NavMesh.AllAreas, navPath);
                }
                bool pathInvalid = navPath.status == NavMeshPathStatus.PathInvalid
                    || navPath.corners == null
                    || navPath.corners.Length < 2;
                bool pathCrossesBoss = avoidBossRoom && !pathInvalid && PathEntersBossRoom(navPath.corners, y);
                if (pathCrossesBoss)
                {
                    // Reaching this field mob/loot requires crossing the Boss Room trigger: skip it permanently without entering!
                    if (target != null && !target.IsBoss)
                    {
                        SkipStalledMobOrCamp(target, Point2.Distance(playerPos, target.Position), now, forcePermanent: true);
                        target = null;
                        focusedMobId = 0;
                        focusedCampId = 0;
                        nextPath = 0;
                    }
                    else if (focusedLootId != 0)
                    {
                        blacklistedLootIds.Add(focusedLootId);
                        focusedLootId = 0;
                        nextPath = 0;
                    }
                    navDestination = null;
                }
                else if (pathInvalid && Vector3.Distance(playerPos3, dest) > 2.8f)
                {
                    // Destination is not reachable via NavMesh: skip unreachable field mob/camp or loot immediately instead of headbutting a wall
                    if (target != null && !target.IsBoss)
                    {
                        SkipStalledMobOrCamp(target, Point2.Distance(playerPos, target.Position), now);
                        focusedMobId = 0;
                        nextPath = 0;
                    }
                    else if (focusedLootId != 0)
                    {
                        blacklistedLootIds.Add(focusedLootId);
                        focusedLootId = 0;
                    }
                }
                if (navDestination.HasValue)
                {
                    Vector3 wp = dest;
                    if (navPath.corners != null && navPath.corners.Length >= 2)
                    {
                        int chosenCorner = navPath.corners.Length - 1;
                        for (int k = 1; k < navPath.corners.Length; k++)
                        {
                            wp = navPath.corners[k];
                            chosenCorner = k;
                            Vector3 delta = wp - playerPos3; delta.y = 0f;
                            // Keep tight corner vertices (>= 0.45m) so we step cleanly around pillars/fences instead of cutting back into walls
                            if (delta.magnitude > 0.45f) break;
                        }
                        // Push intermediate corner waypoints 0.65m inward from NavMesh walls so CharacterController clears corner posts cleanly
                        if (chosenCorner < navPath.corners.Length - 1)
                        {
                            NavMeshHit edgeHit;
                            if (NavMesh.FindClosestEdge(wp, out edgeHit, NavMesh.AllAreas) && edgeHit.distance < 0.65f && edgeHit.normal.sqrMagnitude > 0.01f)
                            {
                                Vector3 pushed = wp + edgeHit.normal * (0.65f - edgeHit.distance);
                                NavMeshHit sampleHit;
                                if (NavMesh.SamplePosition(pushed, out sampleHit, 0.8f, NavMesh.AllAreas))
                                    wp = sampleHit.position;
                            }
                        }
                    }
                    navHint = new Point2(wp.x - playerPos3.x, wp.z - playerPos3.z);
                    if (navHint.LengthSq() > 0.0025) hasNavHint = true;
                }
            }

            bool isDashing = Native.CtrlIsDashing(playerCtrl);
            bool isSkillBusy = Native.CtrlIsSkillBusy(playerCtrl);
            bool canMove = Native.CtrlCanMove(playerCtrl);
            double activeTornadoRadius = selectedCharacterId == 102 ? Native.GetPlayerTornadoRadius(runner, playerEntityId) : 0.0;
            bool isTornado = activeTornadoRadius > 0.1;
            lastTornadoActive = isTornado;
            if (playerEntity != null)
            {
                playerStamina = Native.PlayerStamina(playerEntity);
                playerMaxStamina = Native.PlayerMaxStamina(playerEntity);
            }
            double liveMoveSpeed = Native.EntityMoveSpeed(playerEntity, playerHasStaminaSet ? 5.0 : 4.0);
            bool dashBlocked = !Native.CanPlayerDash(runner);

            const float maxRayDist = 6.5f;
            Func<Point2, double> rayClearance = dir =>
            {
                NavMeshHit hit;
                var end = new Vector3(playerPos3.x + (float)dir.X * maxRayDist, y, playerPos3.z + (float)dir.Z * maxRayDist);
                double navClr = NavMesh.Raycast(playerPos3, end, out hit, NavMesh.AllAreas) ? hit.distance : maxRayDist;
                double physClr = StaticPhysicsClearance(playerPos3, new Vector3((float)dir.X, 0f, (float)dir.Z), maxRayDist, 0.20f);
                double clr = navClr < physClr ? navClr : physClr;
                if (distToBossRoom2D != null)
                {
                    double bossClr = BossRoomGuard.RayClearance(playerPos, dir, clr, distToBossRoom2D);
                    if (bossClr < clr) clr = bossClr;
                }
                return clr;
            };

            // Persistent continuous stuck watchdog (works BOTH during NavMesh transit AND close-range obstacle combat!)
            float dt = lastCombatTickAt > 0f ? Math.Min(0.25f, Math.Max(0.01f, now - lastCombatTickAt)) : 0.05f;
            lastCombatTickAt = now;
            double targetDistNow = target != null ? Point2.Distance(playerPos, target.Position) : double.PositiveInfinity;
            lastTargetDist = targetDistNow;
            bool inActiveMeleeEngagement = target != null && !targetBlockedByObstacle && targetDistNow <= (selectedCharacterId == 102 ? 4.1 : 2.25);
            bool openBossArenaWeave = bossRoomEntered && !targetBlockedByObstacle && !hasNavHint;
            if (prevMove.LengthSq() > 0.25 && !isDashing && !isSkillBusy && canMove && !inActiveMeleeEngagement && !openBossArenaWeave)
                stuckWantedMoveDist += (float)(liveMoveSpeed * dt);

            if (stuckCheckAt <= 0f)
            {
                stuckCheckAt = now + 1.0f;
                stuckAnchor = playerPos3;
                stuckWantedMoveDist = 0f;
            }
            else if (now >= stuckCheckAt)
            {
                float moved = Vector3.Distance(playerPos3, stuckAnchor);
                if (stuckWantedMoveDist >= 1.8f && moved < 0.55f && now >= unstickUntil)
                {
                    unstickRetries++;
                    stuckRecoveryCount++;
                    if (focusedCampId != 0 && !bossRoomEntered) focusedCampUnsticks++;
                    double bestUnstickClr;
                    unstickDir = ChooseUnstickDirection(playerPos3, prevMove, unstickRetries, rayClearance, out bestUnstickClr);
                    unstickUntil = now + (unstickRetries >= 2 ? 1.15f : 0.85f);
                    unstickCooldownUntil = now + 2.5f;
                    nextPath = 0;
                    bool unstickDashSafe = distToBossRoom2D == null
                        || BossRoomGuard.RayClearance(playerPos, unstickDir, Math.Max(3.2, Native.GetDashSpeed() * Native.GetDashTime() + 0.2), distToBossRoom2D) >= 3.1;
                    if (!dashBlocked && !isTornado && unstickDashSafe && bestUnstickClr >= 2.3 && playerStamina >= Native.GetDashCost() && now - lastDashClick > 1.0f && now - lastMobUnstickAt > 1.5f)
                    {
                        var esc3 = new Vector3((float)unstickDir.X, 0f, (float)unstickDir.Z).normalized;
                        playerCtrl.SetInputDirection(esc3);
                        ownsMove = true;
                        hud.ClickDashButtonByGamePad();
                        lastDashClick = now;
                        lastMobUnstickAt = now;
                    }
                }
                else if (moved >= 1.5f && now >= unstickCooldownUntil)
                {
                    unstickRetries = 0;
                }
                stuckCheckAt = now + 1.0f;
                stuckAnchor = playerPos3;
                stuckWantedMoveDist = 0f;
            }

            bool inUnstick = now < unstickUntil && unstickDir.LengthSq() > 0.01;
            if (inUnstick)
            {
                navHint = unstickDir;
                hasNavHint = true;
                targetBlockedByObstacle = true;
            }

            combatInput.PlayerPos = playerPos;
            combatInput.PlayerForward = playerFwd;
            combatInput.Hp = playerHp > 0 ? playerHp : 12000;
            combatInput.MaxHp = playerMaxHp > 0 ? playerMaxHp : 12000;
            combatInput.Stamina = playerStamina;
            combatInput.MaxStamina = playerMaxStamina;
            combatInput.DashCost = Native.GetDashCost();
            combatInput.DashSpeed = Native.GetDashSpeed();
            combatInput.DashTime = Native.GetDashTime();
            combatInput.MoveSpeed = liveMoveSpeed;
            combatInput.CharacterId = selectedCharacterId;
            combatInput.IsDashing = isDashing;
            combatInput.DashBlocked = dashBlocked;
            combatInput.IsCastingLockedSkill = isSkillBusy && !canMove;
            combatInput.IsTornadoActive = isTornado;
            combatInput.ActiveTornadoRadius = activeTornadoRadius;
            combatInput.RangedSkill1Range = rangedSkill1Range;
            combatInput.RangedTornadoRadius = rangedTornadoRadius;
            combatInput.RangedSkill2AppliesVulnerable = rangedSkill2AppliesVulnerable;
            combatInput.Skill1Ready = Native.CanUseSkill(playerEntity, 1);
            combatInput.Skill2Ready = Native.CanUseSkill(playerEntity, 2);
            combatInput.Skill3Ready = Native.CanUseSkill(playerEntity, 3);
            combatInput.PlayerRadius = playerRadius;
            combatInput.Target = target;
            combatInput.NearbyEnemies = enemySnapshots;
            combatInput.Hazards = hazards;
            combatInput.PreviousMove = prevMove;
            combatInput.BossRushTransit = bossRushTransit;
            combatInput.FieldClearFast = isFieldMode && !bossRoomEntered && (target == null || !target.IsBoss);
            combatInput.NavHint = navHint;
            combatInput.HasNavHint = hasNavHint;
            combatInput.TargetBlockedByObstacle = targetBlockedByObstacle;
            combatInput.DisableSprintDash = inUnstick || now < unstickCooldownUntil || approachingLoot;
            combatInput.IncomingTargetHitEta = incomingTargetHitEta;
            combatInput.IncomingTargetHitFromBoss = incomingTargetHitFromBoss;
            combatInput.TargetChasingAuraRadius = targetChasingAuraRadius;
            combatInput.TargetChasingAuraSpeed = targetChasingAuraSpeed;
            combatInput.HasChasingAuraLunge = hasChasingAuraLunge;
            combatInput.TargetChasingAuraLungeEnd = targetChasingAuraLungeEnd;
            combatInput.UpcomingChasingAuraEta = upcomingChasingAuraEta;
            combatInput.TargetMovingChargeActive = targetMovingChargeActive;
            combatInput.HasArenaCenter = bossRoomEntered && bossRoomResolved && bossRoomCenter.sqrMagnitude > 0.01f;
            combatInput.ArenaCenter = new Point2(bossRoomCenter.x, bossRoomCenter.z);

            var decision = CombatPlanner.Decide(combatInput, rayClearance);
            if (distToBossRoom2D != null)
            {
                Point2 guardedMove = decision.MoveDir;
                bool guardedDash = decision.UseDash;
                int guardedSkill = decision.CastSkillSlot;
                BossRoomGuard.GuardExecution(
                    playerPos,
                    ref guardedMove,
                    ref guardedDash,
                    ref guardedSkill,
                    selectedCharacterId,
                    target != null ? (Point2?)target.Position : null,
                    combatInput.DashSpeed * combatInput.DashTime,
                    distToBossRoom2D);
                decision.MoveDir = guardedMove;
                decision.UseDash = guardedDash;
                decision.CastSkillSlot = guardedSkill;
            }
            combatAction = inUnstick && !decision.UseDash && decision.Reason != "dodge" ? "unstick" : decision.Reason;
            prevMove = decision.MoveDir;

            bool firingRangedDirectionalSkill = !decision.UseDash
                && decision.CastSkillSlot > 0
                && now - lastSkillClick >= 0.25f
                && selectedCharacterId == 102
                && (decision.CastSkillSlot == 1 || decision.CastSkillSlot == 2);

            if (firingRangedDirectionalSkill)
            {
                Release();
            }
            else if (decision.MoveDir.LengthSq() > 0.01)
            {
                var dir3 = new Vector3((float)decision.MoveDir.X, 0f, (float)decision.MoveDir.Z).normalized;
                playerCtrl.SetInputDirection(dir3);
                ownsMove = true;
            }
            else
            {
                Release();
            }

            if (decision.UseDash && now - lastDashClick >= 0.25f)
            {
                hud.ClickDashButtonByGamePad();
                lastDashClick = now;
                battleDashCount++;
            }
            else if (decision.CastSkillSlot > 0 && now - lastSkillClick >= 0.25f)
            {
                if (target != null)
                    playerCtrl.LookAtPosition(new Vector3((float)target.Position.X, y, (float)target.Position.Z));
                Native.ClickSkill(hud, decision.CastSkillSlot);
                lastSkillClick = now;
                if (decision.CastSkillSlot == 1) battleSkill1Casts++;
                else if (decision.CastSkillSlot == 2) battleSkill2Casts++;
                else if (decision.CastSkillSlot == 3) battleSkill3Casts++;
            }
        }

        void RefreshBattleCharacterMeta(int charId)
        {
            playerHasStaminaSet = Native.HasStaminaSetEquipped(charId);
            rangedSkill1Range = 4.8;
            rangedTornadoRadius = 3.0;
            rangedSkill2AppliesVulnerable = false;
            if (charId != 102) return;
            var skills = Native.GetCharacterSkills(charId);
            for (int i = 0; i < skills.Count; i++)
            {
                var s = skills[i];
                if (s == null) continue;
                if (s.SlotIndex == 1)
                    rangedSkill1Range = s.Level >= 10 ? 6.8 : (s.Level >= 5 ? 5.8 : 4.8);
                else if (s.SlotIndex == 2)
                    rangedSkill2AppliesVulnerable = s.Level >= 5;
                else if (s.SlotIndex == 3)
                    rangedTornadoRadius = s.Level >= 5 ? 4.0 : 3.0;
            }
        }

        bool TrackFieldEnemyDamage(IDictionary entities, Dictionary<int, LifeActionControllerBase> controllers)
        {
            bool dealtDamage = false;
            fieldSeenEnemyIds.Clear();
            for (int i = 0; i < enemySnapshots.Count; i++)
            {
                var e = enemySnapshots[i];
                fieldSeenEnemyIds.Add(e.Id);
                int prevHp;
                if (fieldEnemyLastHp.TryGetValue(e.Id, out prevHp))
                {
                    if (e.Hp < prevHp) dealtDamage = true;
                }
                else if (e.MaxHp > 0 && e.Hp < e.MaxHp)
                {
                    dealtDamage = true;
                }
                fieldEnemyLastHp[e.Id] = e.Hp;
            }

            fieldDeadEnemyIds.Clear();
            foreach (var kv in fieldEnemyLastHp)
            {
                if (fieldSeenEnemyIds.Contains(kv.Key)) continue;
                object ent = entities.Contains(kv.Key) ? entities[kv.Key] : null;
                LifeActionControllerBase ctrl;
                controllers.TryGetValue(kv.Key, out ctrl);
                var mc = ctrl as LifeActionMonsterController;
                bool confirmedDead = (ent != null && Native.EntityHp(ent) <= 0)
                    || (mc != null && Native.CtrlIsDead(mc))
                    || (ent == null && ctrl == null);
                if (confirmedDead)
                {
                    dealtDamage = true;
                    fieldDeadEnemyIds.Add(kv.Key);
                }
            }
            for (int i = 0; i < fieldDeadEnemyIds.Count; i++)
                fieldEnemyLastHp.Remove(fieldDeadEnemyIds[i]);

            return dealtDamage;
        }

        float StaticPhysicsClearance(Vector3 origin3, Vector3 unitDir3, float maxDist, float radius)
        {
            if (maxDist <= 0.05f || unitDir3.sqrMagnitude < 1e-6f) return maxDist;
            Vector3 dir = unitDir3.normalized;
            Vector3 start = new Vector3(origin3.x, origin3.y + 0.65f, origin3.z) + dir * 0.06f;
            float castDist = Math.Max(0.05f, maxDist - 0.06f);
            int count = Physics.SphereCastNonAlloc(start, radius, dir, physHits, castDist, Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore);
            float minDist = maxDist;
            for (int i = 0; i < count; i++)
            {
                var h = physHits[i];
                if (h.collider == null) continue;
                if (h.normal.y > 0.65f) continue; // Walkable floor/ramp slope
                if (Vector3.Dot(h.normal, dir) > -0.15f) continue; // Side graze or behind-us overlap
                if (h.collider.GetComponentInParent<LifeActionControllerBase>() != null) continue;
                if (h.collider.GetComponentInParent<LifeActionRewardItem>() != null) continue;
                float d = h.distance + 0.06f;
                if (d < minDist) minDist = d;
            }
            return minDist;
        }

        bool IsBlockedBetween(Vector3 from3, Vector3 to3, float dist)
        {
            if (NavMesh.Raycast(from3, to3, out _, NavMesh.AllAreas)) return true;
            if (dist <= 1.35f) return false;
            Vector3 d = to3 - from3; d.y = 0f;
            float len = d.magnitude;
            if (len < 1.35f) return false;
            float checkDist = Math.Max(0.5f, len - 0.55f);
            return StaticPhysicsClearance(from3, d / len, checkDist, 0.20f) < checkDist - 0.15f;
        }

        Point2 ChooseUnstickDirection(Vector3 playerPos3, Point2 failedDir, int retryIndex, Func<Point2, double> rayClearance, out double bestClear)
        {
            var failNorm = failedDir.LengthSq() > 0.01 ? failedDir.Normalized() : new Point2(0, 1);
            Point2 edgeNormal = new Point2(0, 0);
            NavMeshHit edgeHit;
            if (NavMesh.FindClosestEdge(playerPos3, out edgeHit, NavMesh.AllAreas) && edgeHit.distance < 1.2f && edgeHit.normal.sqrMagnitude > 0.01f)
                edgeNormal = new Point2(edgeHit.normal.x, edgeHit.normal.z).Normalized();

            bool preferRight = (retryIndex & 1) == 1;
            Point2 perpPref = preferRight ? new Point2(failNorm.Z, -failNorm.X) : new Point2(-failNorm.Z, failNorm.X);
            Point2 bestDir = new Point2(-failNorm.X, -failNorm.Z);
            bestClear = 0.0;
            double bestScore = double.NegativeInfinity;
            for (int i = 0; i < 24; i++)
            {
                double a = i * (2.0 * Math.PI / 24.0);
                var d = new Point2(Math.Cos(a), Math.Sin(a));
                double clr = rayClearance(d);
                double dotFail = Point2.Dot(d, failNorm);
                double sc = Math.Min(clr, 4.5) * 4.0;
                if (dotFail > 0.30) sc -= (dotFail - 0.30) * 18.0; // Avoid failed blocked direction
                if (retryIndex >= 2)
                    sc += (-dotFail) * 5.0; // Back cleanly out of tight pockets on retry 2+
                else
                    sc += Point2.Dot(d, perpPref) * 3.5; // Sidestep left/right on first snag
                if (edgeNormal.LengthSq() > 0.01)
                    sc += Point2.Dot(d, edgeNormal) * 4.5; // Push inward away from NavMesh edge
                if (sc > bestScore)
                {
                    bestScore = sc;
                    bestDir = d;
                    bestClear = clr;
                }
            }
            return bestDir;
        }

        void SkipStalledMobOrCamp(EnemySnapshot stalledTarget, double distToTarget, float now, bool forcePermanent = false)
        {
            if (stalledTarget == null || stalledTarget.IsBoss) return;
            int inc = forcePermanent ? 2 : 1;
            tempSkippedMobUntil[stalledTarget.Id] = now + 35.0f;
            int prevFails;
            mobStallFailCounts.TryGetValue(stalledTarget.Id, out prevFails);
            mobStallFailCounts[stalledTarget.Id] = prevFails + inc;
            if (distToTarget > 3.5)
            {
                int campId = stalledTarget.SpawnIndex >= 100 ? stalledTarget.SpawnIndex / 100 : -1;
                for (int i = 0; i < enemySnapshots.Count; i++)
                {
                    var m = enemySnapshots[i];
                    if (m.IsBoss || m.Id == stalledTarget.Id) continue;
                    bool sameCamp = (campId >= 0 && m.SpawnIndex / 100 == campId)
                        || Point2.DistanceSq(m.Position, stalledTarget.Position) <= 49.0;
                    if (sameCamp)
                    {
                        tempSkippedMobUntil[m.Id] = now + 35.0f;
                        int mFails;
                        mobStallFailCounts.TryGetValue(m.Id, out mFails);
                        mobStallFailCounts[m.Id] = mFails + inc;
                    }
                }
            }
        }

        int CountInFlightAutoCollectDrops()
        {
            int count = 0;
            IList<LifeActionRewardItem> items = Native.GetActiveRewardItems(cachedRewardView);
            if (items == null) items = UnityEngine.Object.FindObjectsOfType<LifeActionRewardItem>();
            if (items == null) return 0;
            for (int i = 0; i < items.Count; i++)
            {
                var ri = items[i];
                if (ri == null || !ri.gameObject.activeInHierarchy) continue;
                if (Native.RewardIsAutoCollect(ri) && !Native.RewardIsDone(ri)) count++;
            }
            return count;
        }

        int CountCurrentBattleArtifacts()
        {
            var master = Native.GetMasterInfo(Native.GetRunner());
            if (master == null || master.Rewards == null) return 0;
            int count = 0;
            for (int i = 0; i < master.Rewards.Count; i++)
                if (master.Rewards[i].ItemType == 74) count++;
            return count;
        }

        void CreditBattleRewards()
        {
            var master = Native.GetMasterInfo(Native.GetRunner());
            if (master != null && master.Rewards != null)
            {
                for (int i = 0; i < master.Rewards.Count; i++)
                {
                    var r = master.Rewards[i];
                    if (r.ItemType == 73) sessionCrystals += r.ItemCount;
                    else if (r.ItemType == 74) sessionArtifacts += Math.Max(1, r.ItemCount);
                }
            }
            else
            {
                if (startManaCrystal >= 0 && manaCrystal > startManaCrystal)
                    sessionCrystals = manaCrystal - startManaCrystal;
                if (startArtifactCount >= 0 && artifactCount > startArtifactCount)
                    sessionArtifacts = artifactCount - startArtifactCount;
            }
        }

        void Release()
        {
            if (!ownsMove) return;
            ownsMove = false;
            prevMove = new Point2(0, 0);
            try
            {
                var player = cachedPlayerCtrl != null && cachedPlayerCtrl.gameObject.activeInHierarchy
                    ? cachedPlayerCtrl
                    : Native.FindActive<LifeActionPlayerController>();
                if (player != null) player.SetInputDirection(Vector3.zero);
            }
            catch { }
        }

        void Finish(string finishReason, string finishDetail)
        {
            Release();
            finished = true;
            reason = finishReason;
            detail = finishDetail ?? "";
            nextWrite = 0;
        }

        void Fail(string failReason, string failDetail)
        {
            Release();
            faulted = true;
            reason = failReason;
            detail = failDetail ?? "";
            nextWrite = 0;
            try
            {
                var err = JsonConvert.SerializeObject(new { At = DateTime.UtcNow.ToString("O"), Reason = reason, Detail = detail });
                RuntimeFiles.Write(Path.Combine(Loader.Root, "error.json"), Encoding.UTF8.GetBytes(err));
            }
            catch { }
        }

        void WriteSnapshot()
        {
            var snapshot = new
            {
                At = DateTime.UtcNow.ToString("O"),
                Pid = System.Diagnostics.Process.GetCurrentProcess().Id,
                RunId = control.RunId,
                Running = Live,
                Finished = finished,
                Faulted = faulted,
                Reason = reason,
                Detail = detail,
                Mode = control.Mode,
                Ui = topUiName,
                EntryState = entryState,
                CanStart = string.IsNullOrEmpty(entryState),
                InBattle = inBattle,
                ActiveStageId = activeStageId,
                HighestUnlockedStage = highestUnlockedStage,
                AllStagesCleared = allStagesCleared,
                StaminaDetourActive = staminaDetourReturnStage > 0,
                StaminaDetourRounds = staminaDetourRounds,
                SelectedCharacterId = selectedCharacterId,
                CompletedRounds = completedRounds,
                ConsecutiveDefeats = consecutiveDefeats,
                DismantleCount = dismantleCount,
                SessionCrystals = sessionCrystals,
                SessionArtifacts = sessionArtifacts,
                ManaCrystal = manaCrystal,
                ArtifactCount = artifactCount,
                SlotCap = slotCap,
                LootingType = lootingType,
                Hp = playerHp,
                MaxHp = playerMaxHp,
                Stamina = Math.Round(playerStamina, 0),
                MaxStamina = Math.Round(playerMaxStamina, 0),
                BossHp = bossHp,
                BossMaxHp = bossMaxHp,
                FieldMobsRemaining = fieldMobsRemaining,
                CombatAction = combatAction,
                PlayerX = Math.Round(lastPlayerX, 2),
                PlayerZ = Math.Round(lastPlayerZ, 2),
                TargetDist = double.IsInfinity(lastTargetDist) ? -1.0 : Math.Round(lastTargetDist, 2),
                UpcomingAuraEta = double.IsInfinity(lastUpcomingAuraEta) ? -1.0 : Math.Round(lastUpcomingAuraEta, 2),
                StuckRecoveries = stuckRecoveryCount,
                AvgTickMs = tickCount > 0 ? Math.Round(tickMsSum / tickCount, 3) : 0.0,
                MaxTickMs = Math.Round(maxTickMs, 3),
                SessionSkillUpgrades = sessionSkillUpgrades,
                SessionEquipChanges = sessionEquipChanges,
                SessionArtifactUpgrades = sessionArtifactUpgrades,
                Skill1Casts = battleSkill1Casts,
                Skill2Casts = battleSkill2Casts,
                Skill3Casts = battleSkill3Casts,
                DashCount = battleDashCount,
                TornadoActive = lastTornadoActive,
                BagSetsSummary = bagSetsSummary,
                TreasureProgress = new
                {
                    treasurePlan.Status,
                    treasurePlan.NextStageId,
                    treasurePlan.CurrentSlotIndex,
                    treasurePlan.CurrentSlotHave,
                    treasurePlan.CurrentSlotTotal,
                    treasurePlan.UnlockedSlots,
                    treasurePlan.TotalOwnedUnlocked,
                    treasurePlan.TotalExpectedUnlocked,
                    treasurePlan.TotalOwnedAll,
                    treasurePlan.TotalExpectedAll
                },
                Stages = stages.Select(s => new { s.Id, s.Mode, s.Stage, s.Label, s.Unlocked, s.Cleared, s.BestMs }).ToArray(),
                Characters = characters.Select(c => new
                {
                    c.Id,
                    c.Index,
                    c.Selected,
                    c.Name,
                    c.SkillLevelSum,
                    c.SkillLevelMax,
                    c.SkillsMaxed,
                    c.StaminaSetCount,
                    c.StaminaMaxedCount,
                    c.StaminaGearMaxed,
                    c.Boss5Ready,
                    c.EquippedCount,
                    c.SkillLevels,
                    c.EquippedSummary
                }).ToArray()
            };
            RuntimeFiles.Write(Path.Combine(Loader.Root, "state.json"), Encoding.UTF8.GetBytes(JsonConvert.SerializeObject(snapshot)));
        }
    }
}
