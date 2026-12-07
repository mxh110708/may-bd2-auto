#nullable disable
using System;
using System.Collections.Generic;

namespace Dustweave.TerritoryDefense
{
    public sealed class Control
    {
        public bool Enabled;
        public string RunId = "";
        /// <summary>BossRush | FullClear | FieldFarm | Boss5Farm | Progression</summary>
        public string Mode = "BossRush";
        /// <summary>Target stage ID 1..15, or 0 for current/highest unlocked stage.</summary>
        public int StageId;
        /// <summary>0 = keep current character on loadout screen, 101 = melee, 102 = ranged.</summary>
        public int CharacterId;
        /// <summary>0 = unlimited rounds.</summary>
        public int MaxRounds;
        /// <summary>-1 = keep game setting, 0 = All, 1 = Grade >= 2, 2 = Grade >= 3.</summary>
        public int LootingType = -1;
        /// <summary>In FieldFarm mode: sequentially sweep Stage X-1..X-5 until every Grade 3 artifact drops.</summary>
        public bool FieldTreasureHunt;
        /// <summary>Progression mode field clearing: 0 = OnDetour (default), 1 = Always, 2 = Never.</summary>
        public int ProgressionFieldClear;
        public bool AutoDismantle;
        /// <summary>Excess artifact action when AutoDismantle is enabled: 0 = Dismantle (for crystals), 1 = Merge (3-into-1 upgrade).</summary>
        public int ExcessAction;
        public bool DismantleGrade1 = true;
        public bool DismantleGrade2;
        public int MaxConsecutiveDefeats = 3;
        /// <summary>0 = use game's native SlotCap (500). Non-zero lowers trigger cap for bounded verification.</summary>
        public int BagThreshold;
        public long Expires;

        public bool Valid(long utcTicks)
        {
            return !string.IsNullOrEmpty(RunId) && Expires > utcTicks && Expires <= utcTicks + TimeSpan.FromSeconds(30).Ticks;
        }

        public bool ModeValid()
        {
            return Mode == "BossRush"
                || Mode == "FullClear"
                || Mode == "FieldFarm"
                || Mode == "Boss5Farm"
                || Mode == "Progression";
        }
    }

    public sealed class TreasureHuntPlan
    {
        /// <summary>active | complete | needs-difficulty-2</summary>
        public string Status = "needs-difficulty-2";
        public int NextStageId;
        public int CurrentSlotIndex;
        public int CurrentSlotHave;
        public int CurrentSlotTotal;
        public int UnlockedSlots;
        public int TotalOwnedUnlocked;
        public int TotalExpectedUnlocked;
        public int TotalOwnedAll;
        public int TotalExpectedAll;
    }

    public sealed class Boss5Readiness
    {
        public int SkillLevelSum;
        public int SkillLevelMax;
        public bool SkillsMaxed;
        public int StaminaSetCount;
        public int StaminaMaxedCount;
        public bool StaminaGearMaxed;
        public bool Ready;
    }

    public static class LoopRules
    {
        public const int MaxStageId = 15;
        /// <summary>Set 7 (纯白荷叶边): 3-piece +1.0 m/s MoveSpeed, +160 Stamina, +16/s StaminaRegen.</summary>
        public const int StaminaSetType = 7;
        /// <summary>Hard safety cap for X-3 / fallback farming rounds on a single blocked Progression stage (0 = unlimited).</summary>
        public const int MaxStaminaDetourRounds = 0;
        /// <summary>Re-challenge the blocked frontier stage after this many fallback farming rounds (unlimited cycles).</summary>
        public const int StaminaDetourRetryInterval = 10;
        /// <summary>Auto-restart current stage if field clearing oscillates back-and-forth without dealing damage for this long.</summary>
        public const double FieldOscillationRestartTimeoutSec = 30.0;
        public const int ProgressionClearOnDetour = 0;
        public const int ProgressionClearAlways = 1;
        public const int ProgressionClearNever = 2;
        public const int ExcessActionDismantle = 0;
        public const int ExcessActionMerge = 1;
        /// <summary>Default ManaCrystal cost per 3-into-1 artifact combine (overridden dynamically from LifeActionArtifactCombineTable).</summary>
        public const int DefaultCombineCrystalCost = 250;

        public static bool IsInsideTerritoryDefenseUi(string topUiName)
        {
            return topUiName == "AvatarActionMonsterHuntUI"
                || topUiName == "AvatarActionStageUI"
                || topUiName == "LifeActionGameFieldDefaultUI"
                || topUiName == "AvatarActionPausePopupUI"
                || topUiName == "LifeActionRightResultUI"
                || topUiName == "AvatarActionResultPopupUI"
                || topUiName == "AvatarActionBattleGiveUpPopupUI"
                || topUiName == "AvatarActionDecompositionPopupUI"
                || topUiName == "RewardReceivePopupUI";
        }

        /// <summary>
        /// Validates entry preconditions: user must already be inside Territory Defense (past first-time
        /// story/tutorial), avoiding launching from outside the mode.
        /// </summary>
        public static string CheckEntry(string topUiName, bool tutorialOrStoryActive, int artifactCount, int slotCap, bool autoDismantle, bool dismantleAnyGrade)
        {
            if (tutorialOrStoryActive || topUiName == "StoryPopupUI")
                return "tutorial-active";
            if (!IsInsideTerritoryDefenseUi(topUiName))
                return "needs-entry";
            if (slotCap > 0 && artifactCount >= slotCap && (!autoDismantle || !dismantleAnyGrade))
                return "bag-full";
            return "";
        }

        public static int EffectiveSlotCap(int nativeSlotCap, int bagThreshold)
        {
            if (nativeSlotCap <= 0) return 0;
            if (bagThreshold > 0 && bagThreshold < nativeSlotCap) return bagThreshold;
            return nativeSlotCap;
        }

        public static bool NeedsBagDismantle(int inventoryCount, int acquiredInBattle, int slotCap)
        {
            return slotCap > 0 && (inventoryCount + acquiredInBattle) >= slotCap;
        }

        public static bool CanDismantleAny(Control c)
        {
            return c != null && c.AutoDismantle && (c.DismantleGrade1 || c.DismantleGrade2);
        }

        public static bool UsesMergeForExcess(Control c)
        {
            return c != null && c.AutoDismantle && c.ExcessAction == ExcessActionMerge;
        }

        public static bool IsBoss5Stage(int stageId)
        {
            return stageId >= 5 && stageId <= MaxStageId && stageId % 5 == 0;
        }

        public static int ResolveBoss5Stage(int requestedStageId, int highestUnlockedStage)
        {
            int maxUnlocked = Math.Max(1, Math.Min(MaxStageId, highestUnlockedStage));
            if (IsBoss5Stage(requestedStageId) && requestedStageId <= maxUnlocked)
                return requestedStageId;
            if (maxUnlocked >= 15) return 15;
            if (maxUnlocked >= 10) return 10;
            if (maxUnlocked >= 5) return 5;
            return 0;
        }

        public static int ResolveStaminaFarmStage(int highestUnlockedStage)
        {
            if (highestUnlockedStage >= 13) return 13;
            if (highestUnlockedStage >= 8) return 8;
            if (highestUnlockedStage >= 3) return 3;
            return 0;
        }

        public static bool IsOffensiveSet(int setType, int charAttackType = -1)
        {
            if (setType == 6 || setType == 8) return true; // Universal Crit & CDR sets
            if (setType == 1 || setType == 2) return charAttackType == 0 || charAttackType < 0; // Physical Power / Pen+MobDmg
            if (setType == 3 || setType == 4) return charAttackType == 1 || charAttackType < 0; // Magic Power / MdefPen+BossDmg
            return false; // Set 5 (HP/Lifesteal) & Set 7 (Stamina/MoveSpeed) are non-offensive utility sets
        }

        public static bool HasCompleteSet(IList<ArtifactSnapshot> inventory, int setType, int minGrade = 1)
        {
            if (inventory == null || inventory.Count == 0 || setType <= 0) return false;
            bool[] hasPart = new bool[4];
            for (int i = 0; i < inventory.Count; i++)
            {
                var a = inventory[i];
                if (a == null || !a.IsActive || a.SetType != setType || a.Grade < minGrade) continue;
                if (a.PartsType >= 1 && a.PartsType <= 3) hasPart[a.PartsType] = true;
            }
            return hasPart[1] && hasPart[2] && hasPart[3];
        }

        public static bool HasCompleteOffensiveSet(IList<ArtifactSnapshot> inventory, int charAttackType, int minGrade = 2)
        {
            if (inventory == null || inventory.Count == 0) return false;
            for (int setType = 1; setType <= 8; setType++)
            {
                if (!IsOffensiveSet(setType, charAttackType)) continue;
                if (HasCompleteSet(inventory, setType, minGrade)) return true;
            }
            return false;
        }

        public static bool HasCompleteStaminaSet(IList<ArtifactSnapshot> inventory, int charId, int minGrade = 1)
        {
            return HasCompleteSet(inventory, StaminaSetType, minGrade);
        }

        /// <summary>
        /// Determines whether Progression mode should detour to X-3 (1-3 / 2-3 / 3-3) to farm Set 7
        /// after losing a Boss 5 stage despite available skill & gear upgrades.
        /// Returns required minimum Set 7 grade (1 or 2), or 0 if no detour should run.
        /// </summary>
        public static int ResolveStaminaDetourMinGrade(
            int blockedStageId,
            int highestUnlockedStage,
            IList<ArtifactSnapshot> inventory,
            int charId,
            bool alreadyTriedStaminaSet,
            int detourRoundsDone,
            int maxDetourRounds = MaxStaminaDetourRounds)
        {
            if (!IsBoss5Stage(blockedStageId)) return 0;
            if (ResolveStaminaFarmStage(highestUnlockedStage) <= 0) return 0;
            if (maxDetourRounds > 0 && detourRoundsDone >= maxDetourRounds) return 0;
            if (!HasCompleteStaminaSet(inventory, charId, minGrade: 1)) return 1;
            if (alreadyTriedStaminaSet && blockedStageId >= 10 && !HasCompleteStaminaSet(inventory, charId, minGrade: 2)) return 2;
            return 0;
        }

        public static bool ShouldClearFieldInBattle(Control c, bool inProgressionDetour)
        {
            if (c == null) return false;
            if (c.Mode == "FullClear" || c.Mode == "FieldFarm") return true;
            if (c.Mode == "Progression")
            {
                if (c.ProgressionFieldClear == ProgressionClearAlways) return true;
                if (c.ProgressionFieldClear == ProgressionClearOnDetour) return inProgressionDetour;
            }
            return false;
        }

        /// <summary>
        /// When already holding Set 7 (at target grade) yet still losing Boss 5 in Progression,
        /// allows unlimited X-3 treasure/crystal farming (FullClear by default) while the character
        /// still has room to grow (unmaxed skills or unmaxed Set 7 gear).
        /// </summary>
        public static bool ShouldDetourForPowerFarm(
            int blockedStageId,
            int highestUnlockedStage,
            Boss5Readiness readiness,
            int detourRoundsDone,
            int maxDetourRounds = MaxStaminaDetourRounds)
        {
            if (!IsBoss5Stage(blockedStageId)) return false;
            if (ResolveStaminaFarmStage(highestUnlockedStage) <= 0) return false;
            if (maxDetourRounds > 0 && detourRoundsDone >= maxDetourRounds) return false;
            if (readiness == null) return false;
            return !readiness.Ready;
        }

        /// <summary>
        /// During a multi-round Boss 5 farming detour on X-3, periodically returns to PrepUi to spend
        /// accumulated field/boss crystals on skills and equip/upgrade Grade 2/3 gear so subsequent
        /// clears run noticeably faster (every 2 rounds when clearing field, every 3 rounds when boss-rushing).
        /// </summary>
        public static bool ShouldDoPeriodicDetourMaintenance(int roundsSinceMaintenance, bool clearingField, bool hasMaintenanceWork)
        {
            if (!hasMaintenanceWork) return false;
            int interval = clearingField ? 2 : 3;
            return roundsSinceMaintenance >= interval;
        }

        public static int ResolveProgressionFarmStage(
            int blockedStageId,
            int highestUnlockedStage,
            int charAttackType = -1,
            IList<ArtifactSnapshot> inventory = null)
        {
            int maxUnlocked = Math.Max(1, Math.Min(MaxStageId, highestUnlockedStage));
            if (IsBoss5Stage(blockedStageId))
                return ResolveStaminaFarmStage(maxUnlocked);
            if (blockedStageId <= 1) return 1;
            // When stuck on a difficulty's Stage 1 (e.g. Hell 3-1 = 11, Hard 2-1 = 6),
            // drop directly to the previous difficulty's Stage 3 (Hard 2-3 = 8, Normal 1-3 = 3)
            // instead of Boss 4/5 so progression farms a fast, safe Set-7/Grade-3 stage.
            if (blockedStageId % 5 == 1)
                return Math.Max(1, Math.Min(blockedStageId - 3, maxUnlocked));
            // When stuck on a difficulty's Stage 4 (1-4 = 4, 2-4 = 9, 3-4 = 14 — high-DEF/high-regen DPS check):
            // NEVER farm X-3 (Set 7 Stamina, zero DPS) or X-2 (Set 5 HP/Lifesteal, zero DPS).
            // Farm the same-tier X-1 (Set 1 PhysPower / Set 3 MagicPower, 17.3% Boss G3 on Hell 3-1 + highest safe crystals!),
            // or if already holding a complete Grade 3 Power set on Hell 3-4, target Hard 2-5 (Magic Boss-Slayer Set 4, if Set 7 owned)
            // or Hard 2-4 (Universal Crit Set 6 / CDR Set 8).
            if (blockedStageId % 5 == 4)
            {
                int powerStage = Math.Max(1, Math.Min(blockedStageId - 3, maxUnlocked));
                if (blockedStageId >= 14 && inventory != null)
                {
                    int primaryPowerSet = charAttackType == 1 ? 3 : 1;
                    bool hasG3PowerSet = HasCompleteSet(inventory, primaryPowerSet, minGrade: 3);
                    if (hasG3PowerSet)
                    {
                        if (charAttackType == 1 && maxUnlocked >= 10
                            && !HasCompleteSet(inventory, 4, minGrade: 2)
                            && HasCompleteSet(inventory, StaminaSetType, minGrade: 2))
                            return 10; // Hard 2-5: Magic Set 4 (+46% BossBonusDmg + 3% MdefPen)
                        if (maxUnlocked >= 9
                            && !HasCompleteSet(inventory, 6, minGrade: 2)
                            && !HasCompleteSet(inventory, 8, minGrade: 2))
                            return 9;  // Hard 2-4: Universal Set 6 (Crit) & Set 8 (CDR)
                    }
                }
                return powerStage;
            }
            int prev = Math.Min(blockedStageId - 1, maxUnlocked);
            if (IsBoss5Stage(prev) && prev > 2) prev -= 2;
            return Math.Max(1, prev);
        }

        public static int ResolveLowerProgressionFarmStage(
            int currentFarmStage,
            int highestUnlockedStage,
            bool preferStaminaStage = false,
            bool preferDamageStage = false)
        {
            int maxUnlocked = Math.Max(1, Math.Min(MaxStageId, highestUnlockedStage));
            if (currentFarmStage <= 1) return 1;
            if (preferStaminaStage && currentFarmStage >= 8 && currentFarmStage % 5 == 3)
                return Math.Max(1, Math.Min(currentFarmStage - 5, maxUnlocked));
            if (preferDamageStage)
            {
                // Step down strictly across damage-gear stages: 3-1(11) -> 2-4(9) -> 2-1(6) -> 1-4(4) -> 1-1(1)
                if (currentFarmStage >= 11) return Math.Min(9, maxUnlocked);
                if (currentFarmStage >= 10) return Math.Min(9, maxUnlocked);
                if (currentFarmStage >= 9) return Math.Min(6, maxUnlocked);
                if (currentFarmStage >= 6) return Math.Min(4, maxUnlocked);
                return 1;
            }
            if (currentFarmStage % 5 == 1)
                return Math.Max(1, Math.Min(currentFarmStage - 3, maxUnlocked));
            int prev = Math.Min(currentFarmStage - 1, maxUnlocked);
            if (IsBoss5Stage(prev) && prev > 2) prev -= 2;
            return Math.Max(1, prev);
        }

        public static bool HasGrowthRoom(IList<SkillSlotInfo> skills, IList<ArtifactSnapshot> equippedArtifacts, int farmStageId = 0)
        {
            if (skills != null)
            {
                for (int i = 0; i < skills.Count; i++)
                {
                    var s = skills[i];
                    if (s != null && s.Level < Math.Max(1, s.MaxLevel)) return true;
                }
            }
            if (equippedArtifacts == null || equippedArtifacts.Count < 3) return true;
            for (int i = 0; i < equippedArtifacts.Count; i++)
            {
                var a = equippedArtifacts[i];
                if (a == null) continue;
                if (a.Level < (a.MaxLevel > 0 ? a.MaxLevel : 10)) return true;
                if (farmStageId >= 6 && a.Grade < 3) return true;
            }
            return false;
        }

        public static bool HasUnmaxedGradeStaminaSet(IList<ArtifactSnapshot> equippedArtifacts)
        {
            if (equippedArtifacts == null) return false;
            int stamCount = 0;
            for (int i = 0; i < equippedArtifacts.Count; i++)
            {
                var a = equippedArtifacts[i];
                if (a == null || a.SetType != StaminaSetType) continue;
                stamCount++;
                if (a.Grade < 3) return true;
            }
            return stamCount < 3;
        }

        public static bool ShouldDetourForNonBoss5PowerFarm(
            int blockedStageId,
            int highestUnlockedStage,
            IList<SkillSlotInfo> skills,
            IList<ArtifactSnapshot> equippedArtifacts,
            int detourRoundsDone,
            int maxDetourRounds = MaxStaminaDetourRounds,
            int charAttackType = -1,
            IList<ArtifactSnapshot> inventory = null)
        {
            if (IsBoss5Stage(blockedStageId)) return false;
            int farmStage = ResolveProgressionFarmStage(blockedStageId, highestUnlockedStage, charAttackType, inventory);
            if (farmStage <= 0 || farmStage == blockedStageId) return false;
            if (maxDetourRounds > 0 && detourRoundsDone >= maxDetourRounds) return false;
            return true;
        }

        /// <summary>
        /// Determines whether a power-farm detour should return to PrepUi &amp; re-challenge the blocked frontier stage:
        /// runs a full batch (default 10 rounds, doing periodic mid-farm maintenance in place every 2-3 rounds)
        /// before returning to re-challenge, with no total round cap (0 = unlimited).
        /// </summary>
        public static bool ShouldReturnFromPowerFarmDetour(
            int batchRoundsDone,
            int totalDetourRoundsDone = 0,
            int retryInterval = StaminaDetourRetryInterval,
            int maxDetourRounds = MaxStaminaDetourRounds)
        {
            return (retryInterval > 0 && batchRoundsDone >= retryInterval)
                || (maxDetourRounds > 0 && totalDetourRoundsDone >= maxDetourRounds);
        }

        /// <summary>
        /// Determines whether a Boss 5 Set-7 detour should return to PrepUi &amp; re-challenge Boss 5:
        /// either Set 7 target is complete, the retry checkpoint interval (10 rounds) was reached,
        /// or an explicit positive maxDetourRounds cap was reached (0 = unlimited).
        /// </summary>
        public static bool ShouldReturnFromStaminaSetDetour(
            bool setComplete,
            int batchRoundsDone,
            int totalDetourRoundsDone,
            int retryInterval = StaminaDetourRetryInterval,
            int maxDetourRounds = MaxStaminaDetourRounds)
        {
            return setComplete
                || (retryInterval > 0 && batchRoundsDone >= retryInterval)
                || (maxDetourRounds > 0 && totalDetourRoundsDone >= maxDetourRounds);
        }

        public static int ResolveTargetStage(Control c, int highestUnlockedStage, int activeBattleStage)
        {
            int maxUnlocked = Math.Max(1, Math.Min(MaxStageId, highestUnlockedStage));
            if (c == null) return maxUnlocked;
            if (c.Mode == "Boss5Farm")
                return ResolveBoss5Stage(c.StageId, maxUnlocked);
            if (c.StageId > 0 && c.StageId <= maxUnlocked) return c.StageId;
            if (activeBattleStage > 0 && activeBattleStage <= maxUnlocked) return activeBattleStage;
            return maxUnlocked;
        }

        public static int NextStageForProgression(int currentStageId, int maxStageId = MaxStageId)
        {
            if (currentStageId < 1 || currentStageId >= maxStageId) return 0;
            return currentStageId + 1;
        }

        public static bool ReachedRoundLimit(Control c, int completedRounds)
        {
            return c != null && c.Mode != "Progression" && c.MaxRounds > 0 && completedRounds >= c.MaxRounds;
        }

        public static bool ShouldWaitForAutoCollectDrops(int activeAutoCollectCount, double elapsedSinceClearSec, double maxWaitSec = 2.5)
        {
            return activeAutoCollectCount > 0 && elapsedSinceClearSec < maxWaitSec;
        }

        /// <summary>
        /// Minimum Boss HP drop required to reset the Boss DPS stalemate watchdog.
        /// Boss 5 has zero HP regen and a high-uptime Barrier Phase 4 (~150 DPS with Set 7),
        /// so any steady >= 0.5% HP drop proves real forward progress and must never false-retreat.
        /// High-regen stages (e.g. Hell 3-4) require a meaningful >= 3% drop to distinguish real burn from regen oscillation.
        /// </summary>
        public static int BossStalemateProgressThreshold(int stageId, int bossMaxHp)
        {
            if (bossMaxHp <= 0) return 1;
            double ratio = IsBoss5Stage(stageId) ? 0.005 : 0.03;
            return Math.Max(1, (int)(bossMaxHp * ratio));
        }

        public static double BossStalemateTimeoutSec(int stageId)
        {
            return IsBoss5Stage(stageId) ? 240.0 : 55.0;
        }

        /// <summary>
        /// Detects a Boss DPS stalemate (e.g., high-DEF regenerating Boss 3-4 healing faster than low-DPS gear can burn)
        /// when Boss HP fails to make meaningful net progress over a sustained window.
        /// </summary>
        public static bool IsBossFightStalemated(double secondsSinceProgress, int bossHp, int bossMaxHp, double stalemateTimeoutSec = 45.0)
        {
            return bossMaxHp > 0 && bossHp > 0 && secondsSinceProgress >= stalemateTimeoutSec;
        }

        /// <summary>
        /// Prevents infinite dismantle loops when all 500 slots are protected (Grade 3 / locked / enhanced / equipped).
        /// </summary>
        public static bool DismantleMadeNoProgress(int countBefore, int countAfter, int slotCap)
        {
            return countAfter >= slotCap && countAfter >= countBefore;
        }

        /// <summary>
        /// Canonical Grade 3 drop catalog per stage slot (Difficulty 2: stages 6..10, Difficulty 3: stages 11..15).
        /// Runtime reads this dynamically from LifeActionRewardPreviewTable and falls back here for offline tests.
        /// </summary>
        public static Dictionary<int, int[]> DefaultStageGrade3Catalog()
        {
            int[] slot1 = new[] { 113, 123, 133, 313, 323, 333 };
            int[] slot2 = new[] { 513, 523, 533 };
            int[] slot3 = new[] { 713, 723, 733 };
            int[] slot4 = new[] { 613, 623, 633, 813, 823, 833 };
            int[] slot5 = new[] { 213, 223, 233, 413, 423, 433 };
            return new Dictionary<int, int[]>
            {
                { 6, slot1 }, { 7, slot2 }, { 8, slot3 }, { 9, slot4 }, { 10, slot5 },
                { 11, slot1 }, { 12, slot2 }, { 13, slot3 }, { 14, slot4 }, { 15, slot5 }
            };
        }

        /// <summary>
        /// Plans sequential Grade 3 treasure hunting across stage slots 1..5 (X-1 -> X-2 -> X-3 -> X-4 -> X-5).
        /// For each slot, chooses Difficulty 3 (11..15) if unlocked, else Difficulty 2 (6..10) if unlocked.
        /// Stays on the first incomplete slot until every Grade 3 artifact of that stage is obtained.
        /// </summary>
        public static TreasureHuntPlan PlanTreasureHunt(
            int highestUnlockedStage,
            IDictionary<int, int[]> stageGrade3Catalog,
            HashSet<int> ownedGrade3Ids)
        {
            var plan = new TreasureHuntPlan();
            var catalog = stageGrade3Catalog != null && stageGrade3Catalog.Count > 0
                ? stageGrade3Catalog
                : DefaultStageGrade3Catalog();
            int maxUnlocked = Math.Max(0, Math.Min(MaxStageId, highestUnlockedStage));
            var allExpectedUnique = new HashSet<int>();
            var allOwnedUnique = new HashSet<int>();

            for (int slot = 1; slot <= 5; slot++)
            {
                int diff3Id = 10 + slot;
                int diff2Id = 5 + slot;
                int[] canonicalIds = null;
                if (!catalog.TryGetValue(diff3Id, out canonicalIds) || canonicalIds == null || canonicalIds.Length == 0)
                    catalog.TryGetValue(diff2Id, out canonicalIds);
                if (canonicalIds == null || canonicalIds.Length == 0) continue;

                for (int i = 0; i < canonicalIds.Length; i++)
                {
                    int aid = canonicalIds[i];
                    allExpectedUnique.Add(aid);
                    if (ownedGrade3Ids != null && ownedGrade3Ids.Contains(aid))
                        allOwnedUnique.Add(aid);
                }

                int chosenStage = 0;
                if (diff3Id <= maxUnlocked && catalog.ContainsKey(diff3Id) && catalog[diff3Id] != null && catalog[diff3Id].Length > 0)
                    chosenStage = diff3Id;
                else if (diff2Id <= maxUnlocked && catalog.ContainsKey(diff2Id) && catalog[diff2Id] != null && catalog[diff2Id].Length > 0)
                    chosenStage = diff2Id;

                if (chosenStage == 0) continue;

                plan.UnlockedSlots++;
                int[] stageIds = catalog[chosenStage];
                int have = 0;
                for (int i = 0; i < stageIds.Length; i++)
                {
                    if (ownedGrade3Ids != null && ownedGrade3Ids.Contains(stageIds[i]))
                        have++;
                }
                plan.TotalExpectedUnlocked += stageIds.Length;
                plan.TotalOwnedUnlocked += have;

                if (plan.NextStageId == 0 && have < stageIds.Length)
                {
                    plan.NextStageId = chosenStage;
                    plan.CurrentSlotIndex = slot;
                    plan.CurrentSlotHave = have;
                    plan.CurrentSlotTotal = stageIds.Length;
                }
            }

            plan.TotalExpectedAll = allExpectedUnique.Count;
            plan.TotalOwnedAll = allOwnedUnique.Count;

            if (plan.UnlockedSlots == 0)
                plan.Status = "needs-difficulty-2";
            else if (plan.NextStageId > 0)
                plan.Status = "active";
            else
                plan.Status = "complete";

            return plan;
        }

        /// <summary>
        /// Evaluates Boss 5 (1-5 / 2-5 / 3-5) readiness:
        /// 1) All character skills maxed (10/10/10/5 = 35/35), AND
        /// 2) Full 3-piece Stamina Set (Set 7, 纯白荷叶边) equipped with all 3 pieces upgraded to max level (+10).
        /// </summary>
        public static Boss5Readiness EvaluateBoss5Readiness(
            IList<SkillSlotInfo> skills,
            IList<ArtifactSnapshot> equippedArtifacts)
        {
            var r = new Boss5Readiness();
            if (skills != null && skills.Count > 0)
            {
                bool allMax = true;
                for (int i = 0; i < skills.Count; i++)
                {
                    var s = skills[i];
                    if (s == null) continue;
                    int maxLv = Math.Max(1, s.MaxLevel);
                    int lv = Math.Max(0, Math.Min(maxLv, s.Level));
                    r.SkillLevelSum += lv;
                    r.SkillLevelMax += maxLv;
                    if (lv < maxLv) allMax = false;
                }
                r.SkillsMaxed = r.SkillLevelMax > 0 && allMax;
            }

            bool[] hasPart = new bool[4];
            bool[] maxPart = new bool[4];
            if (equippedArtifacts != null)
            {
                for (int i = 0; i < equippedArtifacts.Count; i++)
                {
                    var a = equippedArtifacts[i];
                    if (a == null || a.SetType != StaminaSetType) continue;
                    int p = a.PartsType;
                    if (p < 1 || p > 3) continue;
                    hasPart[p] = true;
                    int maxLv = a.MaxLevel > 0 ? a.MaxLevel : 10;
                    if (a.Level >= maxLv) maxPart[p] = true;
                }
            }
            for (int p = 1; p <= 3; p++)
            {
                if (hasPart[p]) r.StaminaSetCount++;
                if (maxPart[p]) r.StaminaMaxedCount++;
            }
            r.StaminaGearMaxed = r.StaminaSetCount == 3 && r.StaminaMaxedCount == 3;
            r.Ready = r.SkillsMaxed && r.StaminaGearMaxed;
            return r;
        }
    }

    /// <summary>
    /// Detects sustained small-range or large-range back-and-forth oscillation (repeated fold-backs / looping / snagging)
    /// during non-boss field clearing when zero damage is dealt for &gt;= 30 seconds, triggering a clean stage restart.
    /// Completely inert inside the Boss Room.
    /// </summary>
    public sealed class FieldOscillationWatchdog
    {
        struct Sample
        {
            public double Time;
            public Point2 Pos;
            public bool WantsMove;
        }

        readonly double timeoutSec;
        readonly List<Sample> samples = new List<Sample>(192);
        double lastDamageAt = -1.0;

        public FieldOscillationWatchdog(double timeoutSec = LoopRules.FieldOscillationRestartTimeoutSec)
        {
            this.timeoutSec = timeoutSec > 1.0 ? timeoutSec : LoopRules.FieldOscillationRestartTimeoutSec;
        }

        public void Reset()
        {
            samples.Clear();
            lastDamageAt = -1.0;
        }

        public void NotifyDamage(double nowSec, Point2 playerPos)
        {
            samples.Clear();
            lastDamageAt = nowSec;
            samples.Add(new Sample { Time = nowSec, Pos = playerPos, WantsMove = false });
        }

        public bool Update(double nowSec, Point2 playerPos, bool wantsMove, bool inBossRoom, bool dealtDamageOrKilled)
        {
            if (inBossRoom)
            {
                Reset();
                return false;
            }
            if (dealtDamageOrKilled || lastDamageAt < 0.0 || nowSec < lastDamageAt)
            {
                NotifyDamage(nowSec, playerPos);
                return false;
            }

            bool appended = false;
            if (samples.Count == 0
                || nowSec - samples[samples.Count - 1].Time >= 0.25
                || Point2.DistanceSq(samples[samples.Count - 1].Pos, playerPos) >= 0.25)
            {
                samples.Add(new Sample { Time = nowSec, Pos = playerPos, WantsMove = wantsMove });
                appended = true;
            }
            else if (wantsMove && !samples[samples.Count - 1].WantsMove)
            {
                var lastSample = samples[samples.Count - 1];
                lastSample.WantsMove = true;
                samples[samples.Count - 1] = lastSample;
            }

            double windowStart = nowSec - timeoutSec;
            double trimBefore = windowStart - 5.0;
            int removeCount = 0;
            while (removeCount + 2 < samples.Count && samples[removeCount + 1].Time < trimBefore)
                removeCount++;
            if (removeCount > 0)
                samples.RemoveRange(0, removeCount);

            if (!appended || nowSec - lastDamageAt < timeoutSec)
                return false;

            int firstIdx = 0;
            for (int i = 0; i < samples.Count; i++)
            {
                if (samples[i].Time <= windowStart) firstIdx = i;
                else break;
            }
            int lastIdx = samples.Count - 1;
            if (lastIdx - firstIdx < 4 || nowSec - samples[firstIdx].Time < timeoutSec - 0.5)
                return false;

            double totalPath = 0.0;
            double activeMoveSec = 0.0;
            double minX = samples[firstIdx].Pos.X, maxX = minX;
            double minZ = samples[firstIdx].Pos.Z, maxZ = minZ;
            for (int i = firstIdx + 1; i <= lastIdx; i++)
            {
                var prev = samples[i - 1];
                var cur = samples[i];
                double seg = Point2.Distance(prev.Pos, cur.Pos);
                totalPath += seg;
                double dt = Math.Max(0.0, cur.Time - prev.Time);
                if (prev.WantsMove || cur.WantsMove || seg >= 0.04)
                    activeMoveSec += dt;
                if (cur.Pos.X < minX) minX = cur.Pos.X;
                if (cur.Pos.X > maxX) maxX = cur.Pos.X;
                if (cur.Pos.Z < minZ) minZ = cur.Pos.Z;
                if (cur.Pos.Z > maxZ) maxZ = cur.Pos.Z;
            }

            double dx = maxX - minX;
            double dz = maxZ - minZ;
            double diag = Math.Sqrt(dx * dx + dz * dz);
            double netDisp = Point2.Distance(samples[firstIdx].Pos, samples[lastIdx].Pos);

            // 1. Small-range pinned / tight corner oscillation: actively trying to move for >= 70% of the 30s window
            // while remaining trapped inside a <= 3.5m diameter zone with zero damage dealt.
            if (activeMoveSec >= timeoutSec * 0.70 && diag <= 3.5)
                return true;

            // 2. Small-range OR large-range repeated back-and-forth / looping oscillation:
            // requires genuine fold-backs (at fine 0.7m or coarse 2.8m legs) or repeated spatial revisits,
            // starting by the window start (not trailing after a long straight run) and still active recently.
            double earlyEnd = windowStart + timeoutSec / 3.0;
            double lateCutoff = nowSec - (timeoutSec / 3.0 + 2.0);
            int fineReversals, coarseReversals;
            double fineFirstRev, coarseFirstRev;
            bool fineLateRev, coarseLateRev;
            CountReversals(firstIdx, lastIdx, 0.70, lateCutoff, out fineReversals, out fineFirstRev, out fineLateRev);
            CountReversals(firstIdx, lastIdx, 2.80, lateCutoff, out coarseReversals, out coarseFirstRev, out coarseLateRev);

            int revisits;
            double lastRevisitAt;
            CountRevisits(firstIdx, lastIdx, diag, out revisits, out lastRevisitAt);

            double minDistToStartAfterEarly = double.PositiveInfinity;
            var startPos = samples[firstIdx].Pos;
            for (int i = firstIdx + 1; i <= lastIdx; i++)
            {
                if (samples[i].Time < earlyEnd) continue;
                double d = Point2.Distance(startPos, samples[i].Pos);
                if (d < minDistToStartAfterEarly) minDistToStartAfterEarly = d;
            }

            bool startParticipated = minDistToStartAfterEarly <= Math.Max(2.0, diag * 0.22)
                || (fineFirstRev >= 0.0 && fineFirstRev <= windowStart + 2.5);
            bool hasRecentOscillation = fineLateRev || coarseLateRev || (lastRevisitAt >= lateCutoff);
            bool hasFoldBack = Math.Max(fineReversals, coarseReversals) >= 2 || revisits >= 2;
            bool lowEfficiency = netDisp < totalPath * 0.45 || totalPath >= Math.Max(8.0, diag * 2.0);

            return totalPath >= 6.0 && startParticipated && hasRecentOscillation && hasFoldBack && lowEfficiency;
        }

        void CountReversals(int firstIdx, int lastIdx, double minLeg, double lateCutoff, out int count, out double firstRevTime, out bool hasLateRev)
        {
            count = 0;
            firstRevTime = -1.0;
            hasLateRev = false;
            double minLegSq = minLeg * minLeg;
            Point2 anchor = samples[firstIdx].Pos;
            Point2 prevDir = new Point2(0, 0);
            bool hasPrev = false;

            for (int i = firstIdx + 1; i <= lastIdx; i++)
            {
                Point2 seg = samples[i].Pos - anchor;
                if (seg.LengthSq() < minLegSq) continue;
                Point2 dir = seg.Normalized();
                if (hasPrev && Point2.Dot(prevDir, dir) < -0.30)
                {
                    count++;
                    double t = samples[i].Time;
                    if (firstRevTime < 0.0) firstRevTime = t;
                    if (t >= lateCutoff) hasLateRev = true;
                }
                prevDir = dir;
                hasPrev = true;
                anchor = samples[i].Pos;
            }
        }

        void CountRevisits(int firstIdx, int lastIdx, double diag, out int revisits, out double lastRevisitAt)
        {
            revisits = 0;
            lastRevisitAt = -1.0;
            double revisitRadius = Math.Max(2.0, diag * 0.22);
            double revisitRadiusSq = revisitRadius * revisitRadius;
            double departDist = Math.Max(1.8, diag * 0.30);
            double departDistSq = departDist * departDist;
            int step = (lastIdx - firstIdx) > 80 ? 2 : 1;

            for (int j = firstIdx + step; j <= lastIdx; j += step)
            {
                double tj = samples[j].Time;
                if (lastRevisitAt >= 0.0 && tj - lastRevisitAt < 2.5) continue;
                var pj = samples[j].Pos;
                bool found = false;
                for (int i = firstIdx; i < j; i += step)
                {
                    if (tj - samples[i].Time < 2.5) break;
                    if (Point2.DistanceSq(samples[i].Pos, pj) > revisitRadiusSq) continue;
                    var pi = samples[i].Pos;
                    for (int k = i + step; k < j; k += step)
                    {
                        if (Point2.DistanceSq(pi, samples[k].Pos) >= departDistSq)
                        {
                            found = true;
                            break;
                        }
                    }
                    if (found) break;
                }
                if (found)
                {
                    revisits++;
                    lastRevisitAt = tj;
                }
            }
        }
    }
}
