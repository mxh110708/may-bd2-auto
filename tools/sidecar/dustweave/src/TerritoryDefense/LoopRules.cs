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
        /// <summary>Hard safety cap for X-3 / fallback farming rounds on a single blocked Progression stage.</summary>
        public const int MaxStaminaDetourRounds = 120;
        /// <summary>Re-challenge Boss 5 after this many stamina-set farming rounds even if the last RNG piece has not dropped yet.</summary>
        public const int StaminaDetourRetryInterval = 20;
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

        public static bool HasCompleteStaminaSet(IList<ArtifactSnapshot> inventory, int charId, int minGrade = 1)
        {
            if (inventory == null || inventory.Count == 0) return false;
            bool[] hasPart = new bool[4];
            for (int i = 0; i < inventory.Count; i++)
            {
                var a = inventory[i];
                if (a == null || !a.IsActive || a.SetType != StaminaSetType || a.Grade < minGrade) continue;
                if (a.PartsType >= 1 && a.PartsType <= 3) hasPart[a.PartsType] = true;
            }
            return hasPart[1] && hasPart[2] && hasPart[3];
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
            if (detourRoundsDone >= maxDetourRounds) return 0;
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
        /// allows bounded X-3 treasure/crystal farming (FullClear by default) while the character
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
            if (detourRoundsDone >= maxDetourRounds) return false;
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

        public static int ResolveProgressionFarmStage(int blockedStageId, int highestUnlockedStage)
        {
            if (IsBoss5Stage(blockedStageId))
                return ResolveStaminaFarmStage(highestUnlockedStage);
            if (blockedStageId <= 1) return 0;
            int prev = Math.Min(blockedStageId - 1, Math.Max(1, Math.Min(MaxStageId, highestUnlockedStage)));
            if (IsBoss5Stage(prev) && prev > 1) prev--;
            return prev >= 1 ? prev : 0;
        }

        public static bool HasGrowthRoom(IList<SkillSlotInfo> skills, IList<ArtifactSnapshot> equippedArtifacts)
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
                if (a != null && a.Level < (a.MaxLevel > 0 ? a.MaxLevel : 10)) return true;
            }
            return false;
        }

        public static bool ShouldDetourForNonBoss5PowerFarm(
            int blockedStageId,
            int highestUnlockedStage,
            IList<SkillSlotInfo> skills,
            IList<ArtifactSnapshot> equippedArtifacts,
            int detourRoundsDone,
            int maxDetourRounds = MaxStaminaDetourRounds)
        {
            if (IsBoss5Stage(blockedStageId)) return false;
            if (ResolveProgressionFarmStage(blockedStageId, highestUnlockedStage) <= 0) return false;
            if (detourRoundsDone >= maxDetourRounds) return false;
            return HasGrowthRoom(skills, equippedArtifacts);
        }

        /// <summary>
        /// Determines whether a Boss 5 Set-7 detour should return to PrepUi & re-challenge Boss 5:
        /// either Set 7 target is complete, the retry checkpoint interval (20 rounds) was reached
        /// (giving the strengthened character another shot instead of stalling), or the hard safety cap was hit.
        /// </summary>
        public static bool ShouldReturnFromStaminaSetDetour(
            bool setComplete,
            int batchRoundsDone,
            int totalDetourRoundsDone,
            int retryInterval = StaminaDetourRetryInterval,
            int maxDetourRounds = MaxStaminaDetourRounds)
        {
            return setComplete || batchRoundsDone >= retryInterval || totalDetourRoundsDone >= maxDetourRounds;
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
}
