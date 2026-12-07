#nullable disable
using System;
using System.Collections.Generic;

namespace Dustweave.TerritoryDefense
{
    public sealed class SkillSlotInfo
    {
        public int SlotIndex;
        public int SkillGroupId;
        public int Level;
        public int MaxLevel;
        public int NextUpgradeCost;
    }

    public sealed class ArtifactOptionSnapshot
    {
        public int StatsType;
        public int CalculationType;
        public double Value;
        public double GrowthValue;
    }

    public sealed class ArtifactSnapshot
    {
        public long InstanceId;
        public int ArtifactId;
        public int Grade;
        public int SetType;
        /// <summary>1 = Bra, 2 = Panties, 3 = Stockings.</summary>
        public int PartsType;
        /// <summary>0 = Physical, 1 = Magic, 2 = Universal.</summary>
        public int AttackType;
        public int Level;
        public int MaxLevel = 10;
        public int EquipCharacterId;
        public bool IsActive = true;
        public bool IsLock;
        public ArtifactOptionSnapshot MainOption;
        public List<ArtifactOptionSnapshot> SubOptions = new List<ArtifactOptionSnapshot>();
        public bool CanAffordNextUpgrade;
        public int NextUpgradeManaCost;
    }

    public sealed class SetBonusSnapshot
    {
        public int SetType;
        public int[] StatsTypes = new int[0];
        public int[] CalculationTypes = new int[0];
        public double[] Values = new double[0];
    }

    public sealed class LoadoutPlan
    {
        public ArtifactSnapshot DesiredBra;
        public ArtifactSnapshot DesiredPanties;
        public ArtifactSnapshot DesiredStockings;
        public List<ArtifactSnapshot> PiecesToEquip = new List<ArtifactSnapshot>();
        public double CurrentScore;
        public double BestScore;
        public bool HasUpgrade { get { return PiecesToEquip.Count > 0; } }
    }

    /// <summary>
    /// Pure C# offline planner for Progression auto skill leveling, strongest gear equipping,
    /// and non-blue (Grade >= 2) artifact enhancement.
    /// </summary>
    public static class GearPlanner
    {
        // StatsType enum values matching Life.LifeAction:
        // 1=Health, 2=PhysicalPower, 3=MagicPower, 4=PhysicalDefense, 5=MagicDefense,
        // 6=CriticalChance, 7=CriticalDamageRate, 8=MoveSpeed, 9=Stamina, 10=AttackSpeed,
        // 11=HpRegen, 12=HpAbsorb, 13=CoolDownReduction, 14=MonsterBonusDamage,
        // 15=BossBonusDamage, 16=PdefPenetration, 17=MdefPenetration, 18=StaminaRegen
        public static double ScoreStat(int statsType, int calculationType, double value, int charAttackType, bool preferStaminaSet, bool preferDpsGear = false)
        {
            if (value <= 0) return 0;
            // Ignore opposite offensive stats (charAttackType: 0 = Physical, 1 = Magic)
            if (charAttackType == 0 && (statsType == 3 || statsType == 17)) return 0;
            if (charAttackType == 1 && (statsType == 2 || statsType == 16)) return 0;

            bool isPct = calculationType == 1;
            double dmgBoost = (preferDpsGear && !preferStaminaSet) ? 1.45 : 1.0;
            switch (statsType)
            {
                case 1: return (isPct ? value * 55.0 : value * 0.005) * (preferDpsGear && !preferStaminaSet ? 0.25 : 1.0); // Health
                case 2:                                                        // PhysicalPower
                case 3: return (isPct ? value * 420.0 : value * 0.24) * dmgBoost; // MagicPower
                case 4:                                                        // PhysicalDefense
                case 5: return value * (preferDpsGear && !preferStaminaSet ? 12.0 : 45.0); // MagicDefense
                case 6: return value * 700.0 * dmgBoost;                       // CriticalChance
                case 7: return value * 65.0 * dmgBoost;                        // CriticalDamageRate
                case 8: return value * (preferStaminaSet ? 180.0 : (preferDpsGear ? 12.0 : 65.0)); // MoveSpeed
                case 9: return value * (preferStaminaSet ? 0.16 : (preferDpsGear ? 0.01 : 0.08));  // Stamina
                case 10: return value * 240.0 * dmgBoost;                      // AttackSpeed
                case 11: return value * (preferDpsGear && !preferStaminaSet ? 0.01 : 0.03); // HpRegen
                case 12: return value * (preferDpsGear && !preferStaminaSet ? 250.0 : 900.0); // HpAbsorb (Lifesteal)
                case 13: return value * 220.0 * dmgBoost;                      // CoolDownReduction
                case 14: return value * 60.0 * dmgBoost;                       // MonsterBonusDamage
                case 15: return value * 160.0 * dmgBoost;                      // BossBonusDamage
                case 16:                                                       // PdefPenetration
                case 17: return value * 1400.0 * dmgBoost;                     // MdefPenetration
                case 18: return value * (preferStaminaSet ? 1.00 : (preferDpsGear ? 0.04 : 0.45)); // StaminaRegen
                default: return 0;
            }
        }

        public static double EvaluateOptionValue(ArtifactOptionSnapshot opt, int level)
        {
            if (opt == null) return 0;
            int lv = Math.Max(0, level);
            if (opt.CalculationType == 1)
                return opt.Value * (1.0 + opt.GrowthValue * lv);
            return opt.Value + opt.GrowthValue * lv;
        }

        public static double ScoreArtifact(ArtifactSnapshot art, int charAttackType, bool preferStaminaSet, bool preferDpsGear = false, bool evaluateAtMaxLevel = false)
        {
            if (art == null) return double.NegativeInfinity;
            double score = 0;
            int evalLevel = evaluateAtMaxLevel ? (art.MaxLevel > 0 ? art.MaxLevel : 10) : art.Level;
            if (art.MainOption != null)
            {
                double v = EvaluateOptionValue(art.MainOption, evalLevel);
                score += ScoreStat(art.MainOption.StatsType, art.MainOption.CalculationType, v, charAttackType, preferStaminaSet, preferDpsGear);
            }
            if (art.SubOptions != null)
            {
                for (int i = 0; i < art.SubOptions.Count; i++)
                {
                    var sub = art.SubOptions[i];
                    if (sub == null) continue;
                    // Suboptions do not grow on upgrade, evaluate at base value
                    double v = EvaluateOptionValue(sub, 0);
                    score += ScoreStat(sub.StatsType, sub.CalculationType, v, charAttackType, preferStaminaSet, preferDpsGear);
                }
            }
            // Grade weight reflects higher stat ceiling + extra suboptions without artificially double-counting
            // enhancement level (which is already reflected in MainOption growth), so an upgraded Grade 3 Purple
            // cleanly overtakes an enhanced Grade 2 Blue as soon as its real stats catch up (+2..+4).
            // Under forced DPS mode (e.g. Hell 3-4 regen check), reduce weights on zero-DPS utility gear so damage gear wins.
            if (preferDpsGear && !preferStaminaSet)
            {
                bool offensiveSet = LoopRules.IsOffensiveSet(art.SetType, charAttackType);
                score += art.Grade * (offensiveSet ? 12.0 : 4.0) + evalLevel * (offensiveSet ? 0.8 : 0.3);
            }
            else
            {
                score += art.Grade * 12.0 + evalLevel * 0.8;
            }
            if (preferStaminaSet && art.SetType == LoopRules.StaminaSetType)
                score += 18.0;
            return score;
        }

        public static double ScoreSetBonus(SetBonusSnapshot bonus, int charAttackType, bool preferStaminaSet, bool preferDpsGear = false)
        {
            if (bonus == null || bonus.StatsTypes == null || bonus.Values == null) return 0;
            // Completing a 3-piece set is much stronger than wearing broken mixed pieces:
            // offensive 3-piece sets outscore Set 7 on non-Boss-5 DPS stages, while complete enhanced Set 7 outscores broken mixed blues.
            double score;
            if (preferDpsGear && !preferStaminaSet)
                score = LoopRules.IsOffensiveSet(bonus.SetType, charAttackType) ? 240.0 : 0.0;
            else
                score = bonus.SetType == LoopRules.StaminaSetType ? 40.0 : 120.0;
            int n = Math.Min(bonus.StatsTypes.Length, bonus.Values.Length);
            for (int i = 0; i < n; i++)
            {
                int calc = bonus.CalculationTypes != null && i < bonus.CalculationTypes.Length ? bonus.CalculationTypes[i] : 0;
                score += ScoreStat(bonus.StatsTypes[i], calc, bonus.Values[i], charAttackType, preferStaminaSet, preferDpsGear);
            }
            if (preferStaminaSet && bonus.SetType == LoopRules.StaminaSetType)
                score += 110.0;
            return score;
        }

        public static double ScoreLoadout(
            ArtifactSnapshot bra,
            ArtifactSnapshot panties,
            ArtifactSnapshot stockings,
            int charAttackType,
            IDictionary<int, SetBonusSnapshot> setBonuses,
            bool preferStaminaSet,
            bool preferDpsGear = false,
            bool evaluateAtMaxLevel = false)
        {
            double total = 0;
            if (bra != null) total += ScoreArtifact(bra, charAttackType, preferStaminaSet, preferDpsGear, evaluateAtMaxLevel);
            if (panties != null) total += ScoreArtifact(panties, charAttackType, preferStaminaSet, preferDpsGear, evaluateAtMaxLevel);
            if (stockings != null) total += ScoreArtifact(stockings, charAttackType, preferStaminaSet, preferDpsGear, evaluateAtMaxLevel);
            if (bra != null && panties != null && stockings != null
                && bra.SetType > 0 && bra.SetType == panties.SetType && bra.SetType == stockings.SetType)
            {
                SetBonusSnapshot bonus = null;
                if (setBonuses != null) setBonuses.TryGetValue(bra.SetType, out bonus);
                total += bonus != null
                    ? ScoreSetBonus(bonus, charAttackType, preferStaminaSet, preferDpsGear)
                    : (preferStaminaSet && bra.SetType == LoopRules.StaminaSetType ? 180.0
                        : (preferDpsGear && !preferStaminaSet && LoopRules.IsOffensiveSet(bra.SetType, charAttackType) ? 240.0 : 35.0));
            }
            return total;
        }

        /// <summary>
        /// Selects the most cost-effective affordable skill upgrade (lowest ManaCrystal cost first;
        /// tie-breaker: Ultimate > NormalAttack > Skill1 > Skill2).
        /// Once all non-ultimate skills have passed their Lv 5 milestones, prioritizes an affordable
        /// Ultimate upgrade (e.g. Char 102 Tornado Lv2->3 8% MaxHP) whenever its cost is within 1.6x of the cheapest skill.
        /// </summary>
        public static SkillSlotInfo ChooseNextSkillUpgrade(IList<SkillSlotInfo> skills, long manaCrystal)
        {
            if (skills == null || skills.Count == 0 || manaCrystal <= 0) return null;
            SkillSlotInfo best = null;
            SkillSlotInfo affordableUlt = null;
            bool allNonUltAtMilestone = true;
            for (int i = 0; i < skills.Count; i++)
            {
                var s = skills[i];
                if (s == null) continue;
                if (s.SlotIndex != 3 && s.Level < 5 && s.Level < s.MaxLevel)
                    allNonUltAtMilestone = false;
                if (s.Level >= s.MaxLevel || s.NextUpgradeCost <= 0 || s.NextUpgradeCost > manaCrystal)
                    continue;
                if (s.SlotIndex == 3)
                    affordableUlt = s;
                if (best == null) { best = s; continue; }
                if (s.NextUpgradeCost < best.NextUpgradeCost) { best = s; continue; }
                if (s.NextUpgradeCost == best.NextUpgradeCost && SkillTiePriority(s.SlotIndex) < SkillTiePriority(best.SlotIndex))
                    best = s;
            }
            if (allNonUltAtMilestone && affordableUlt != null && best != null && best.SlotIndex != 3
                && affordableUlt.NextUpgradeCost <= (long)(best.NextUpgradeCost * 1.60))
                return affordableUlt;
            return best;
        }

        static int SkillTiePriority(int slotIndex)
        {
            if (slotIndex == 3) return 0; // Ultimate first on tie
            if (slotIndex == 0) return 1; // Normal attack (auto-cast constantly)
            if (slotIndex == 1) return 2;
            return 3;
        }

        /// <summary>
        /// Chooses the strongest compatible 3-piece loadout (Bra/Panties/Stockings) from active inventory,
        /// allowing compatible pieces currently worn by another character to be unequipped and swapped over.
        /// When evaluateAtMaxLevel is true, scores every piece at its MaxLevel ceiling to identify long-term
        /// upgrade targets (e.g. an unenhanced Grade 3 Purple in the bag that should replace an enhanced Grade 2 Blue).
        /// </summary>
        public static LoadoutPlan ChooseBestLoadout(
            int charId,
            int charAttackType,
            IList<ArtifactSnapshot> inventory,
            IDictionary<int, SetBonusSnapshot> setBonuses,
            bool preferStaminaSet,
            bool preferDpsGear = false,
            bool evaluateAtMaxLevel = false)
        {
            var plan = new LoadoutPlan();
            if (inventory == null || inventory.Count == 0) return plan;

            ArtifactSnapshot curBra = null, curPanties = null, curStockings = null;
            ArtifactSnapshot bestBra = null, bestPanties = null, bestStockings = null;
            double bestBraScore = double.NegativeInfinity, bestPantiesScore = double.NegativeInfinity, bestStockingsScore = double.NegativeInfinity;

            var bySet = new Dictionary<int, ArtifactSnapshot[]>();
            var bySetScore = new Dictionary<int, double[]>();

            for (int i = 0; i < inventory.Count; i++)
            {
                var a = inventory[i];
                if (a == null || !a.IsActive || a.PartsType < 1 || a.PartsType > 3) continue;
                if (a.AttackType != 2 && a.AttackType != charAttackType) continue;

                if (a.EquipCharacterId == charId)
                {
                    if (a.PartsType == 1) curBra = a;
                    else if (a.PartsType == 2) curPanties = a;
                    else if (a.PartsType == 3) curStockings = a;
                }

                double sc = ScoreArtifact(a, charAttackType, preferStaminaSet, preferDpsGear, evaluateAtMaxLevel);
                if (a.PartsType == 1 && IsBetterPiece(a, sc, bestBra, bestBraScore, charId)) { bestBra = a; bestBraScore = sc; }
                else if (a.PartsType == 2 && IsBetterPiece(a, sc, bestPanties, bestPantiesScore, charId)) { bestPanties = a; bestPantiesScore = sc; }
                else if (a.PartsType == 3 && IsBetterPiece(a, sc, bestStockings, bestStockingsScore, charId)) { bestStockings = a; bestStockingsScore = sc; }

                if (a.SetType > 0)
                {
                    if (!bySet.TryGetValue(a.SetType, out var arr))
                    {
                        arr = new ArtifactSnapshot[4];
                        bySet[a.SetType] = arr;
                        bySetScore[a.SetType] = new double[] { double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity };
                    }
                    var scores = bySetScore[a.SetType];
                    if (IsBetterPiece(a, sc, arr[a.PartsType], scores[a.PartsType], charId))
                    {
                        arr[a.PartsType] = a;
                        scores[a.PartsType] = sc;
                    }
                }
            }

            plan.CurrentScore = ScoreLoadout(curBra, curPanties, curStockings, charAttackType, setBonuses, preferStaminaSet, preferDpsGear, evaluateAtMaxLevel);

            // Candidate 1: Best mixed pieces per slot
            ArtifactSnapshot winBra = bestBra, winPanties = bestPanties, winStockings = bestStockings;
            double winScore = ScoreLoadout(winBra, winPanties, winStockings, charAttackType, setBonuses, preferStaminaSet, preferDpsGear, evaluateAtMaxLevel);

            // Candidate 2: Every complete 3-piece set in inventory
            foreach (var kv in bySet)
            {
                var arr = kv.Value;
                if (arr[1] == null || arr[2] == null || arr[3] == null) continue;
                double sc = ScoreLoadout(arr[1], arr[2], arr[3], charAttackType, setBonuses, preferStaminaSet, preferDpsGear, evaluateAtMaxLevel);
                if (sc > winScore + 1e-6)
                {
                    winScore = sc;
                    winBra = arr[1];
                    winPanties = arr[2];
                    winStockings = arr[3];
                }
            }

            // When explicitly preparing Set 7 for Boss 5 (after DPS gear failed), always equip the best
            // complete 3-piece Set 7 even if DPS pieces had higher raw stat scores — the +1.0 m/s MoveSpeed
            // set bonus is a binary speed threshold against Boss 5's 5.0 m/s chasing aura.
            bool mustSwitchToStamina = false;
            if (preferStaminaSet && bySet.TryGetValue(LoopRules.StaminaSetType, out var stamArr)
                && stamArr[1] != null && stamArr[2] != null && stamArr[3] != null)
            {
                winBra = stamArr[1];
                winPanties = stamArr[2];
                winStockings = stamArr[3];
                winScore = ScoreLoadout(winBra, winPanties, winStockings, charAttackType, setBonuses, preferStaminaSet: true, preferDpsGear: false, evaluateAtMaxLevel: evaluateAtMaxLevel);
                bool curIsStaminaSet = curBra != null && curPanties != null && curStockings != null
                    && curBra.SetType == LoopRules.StaminaSetType
                    && curPanties.SetType == LoopRules.StaminaSetType
                    && curStockings.SetType == LoopRules.StaminaSetType;
                if (!curIsStaminaSet) mustSwitchToStamina = true;
            }

            bool fillsEmpty = (curBra == null && winBra != null)
                || (curPanties == null && winPanties != null)
                || (curStockings == null && winStockings != null);

            if (!fillsEmpty && !mustSwitchToStamina && winScore <= plan.CurrentScore + 0.5)
            {
                plan.DesiredBra = curBra;
                plan.DesiredPanties = curPanties;
                plan.DesiredStockings = curStockings;
                plan.BestScore = plan.CurrentScore;
                return plan;
            }

            plan.DesiredBra = winBra;
            plan.DesiredPanties = winPanties;
            plan.DesiredStockings = winStockings;
            plan.BestScore = winScore;

            if (winBra != null && (curBra == null || winBra.InstanceId != curBra.InstanceId))
                plan.PiecesToEquip.Add(winBra);
            if (winPanties != null && (curPanties == null || winPanties.InstanceId != curPanties.InstanceId))
                plan.PiecesToEquip.Add(winPanties);
            if (winStockings != null && (curStockings == null || winStockings.InstanceId != curStockings.InstanceId))
                plan.PiecesToEquip.Add(winStockings);

            return plan;
        }

        /// <summary>
        /// Selects the 3 long-term loadout pieces (evaluated at MaxLevel potential) that Progression should upgrade.
        /// Ensures an unenhanced higher-grade piece in the bag (e.g. Grade 3 Purple +0) is upgraded directly in the bag
        /// instead of being ignored while Progression stays stuck on or wastes resources pushing an enhanced Grade 2 Blue.
        /// Once the Purple's live stats surpass the Blue (+2..+4), ChooseBestLoadout equips it with zero combat downtime.
        /// </summary>
        public static List<ArtifactSnapshot> SelectUpgradeCandidates(
            int charId,
            int charAttackType,
            IList<ArtifactSnapshot> inventory,
            IDictionary<int, SetBonusSnapshot> setBonuses,
            bool preferStaminaSet,
            bool preferDpsGear = false)
        {
            var candidates = new List<ArtifactSnapshot>(3);
            if (inventory == null || inventory.Count == 0) return candidates;
            var potential = ChooseBestLoadout(charId, charAttackType, inventory, setBonuses, preferStaminaSet, preferDpsGear, evaluateAtMaxLevel: true);
            if (potential.DesiredBra != null) candidates.Add(potential.DesiredBra);
            if (potential.DesiredPanties != null) candidates.Add(potential.DesiredPanties);
            if (potential.DesiredStockings != null) candidates.Add(potential.DesiredStockings);
            return candidates;
        }

        static bool IsBetterPiece(ArtifactSnapshot candidate, double candScore, ArtifactSnapshot current, double curScore, int charId)
        {
            if (current == null) return true;
            if (candScore > curScore + 1e-6) return true;
            if (Math.Abs(candScore - curScore) <= 1e-6)
            {
                // On score tie: prefer already-equipped on this char > unequipped > worn by another char, then higher grade/level, then lower InstanceId
                int candOwnerRank = candidate.EquipCharacterId == charId ? 0 : (candidate.EquipCharacterId == 0 ? 1 : 2);
                int curOwnerRank = current.EquipCharacterId == charId ? 0 : (current.EquipCharacterId == 0 ? 1 : 2);
                if (candOwnerRank != curOwnerRank) return candOwnerRank < curOwnerRank;
                if (candidate.Grade != current.Grade) return candidate.Grade > current.Grade;
                if (candidate.Level != current.Level) return candidate.Level > current.Level;
                return candidate.InstanceId < current.InstanceId;
            }
            return false;
        }

        /// <summary>
        /// Selects the next equipped artifact to upgrade in Progression mode.
        /// Prioritizes: (1) Set 7 Stamina pieces when facing Boss 5, (2) Grade 3 > Grade 2 > Grade 1,
        /// (3) lower enhancement level first, (4) lower ManaCrystal cost.
        /// </summary>
        public static ArtifactSnapshot ChooseArtifactToUpgrade(
            IList<ArtifactSnapshot> equippedArtifacts,
            bool preferStaminaSet,
            bool allowGrade1 = true)
        {
            if (equippedArtifacts == null || equippedArtifacts.Count == 0) return null;
            ArtifactSnapshot best = null;
            for (int i = 0; i < equippedArtifacts.Count; i++)
            {
                var a = equippedArtifacts[i];
                if (a == null || !a.IsActive || !a.CanAffordNextUpgrade) continue;
                int maxLv = a.MaxLevel > 0 ? a.MaxLevel : 10;
                if (a.Level >= maxLv) continue;
                if (!allowGrade1 && a.Grade <= 1) continue;

                if (best == null) { best = a; continue; }
                if (CompareUpgradePriority(a, best, preferStaminaSet) < 0)
                    best = a;
            }
            return best;
        }

        static int CompareUpgradePriority(ArtifactSnapshot a, ArtifactSnapshot b, bool preferStaminaSet)
        {
            if (preferStaminaSet)
            {
                bool aStam = a.SetType == LoopRules.StaminaSetType;
                bool bStam = b.SetType == LoopRules.StaminaSetType;
                if (aStam != bStam) return aStam ? -1 : 1;
            }
            // Grade 3 (Legendary) strictly before Grade 2 (Rare)
            if (a.Grade != b.Grade) return b.Grade.CompareTo(a.Grade);
            // Lower level first (higher power-per-cost)
            if (a.Level != b.Level) return a.Level.CompareTo(b.Level);
            // On Boss 5 stamina set, Panties (Stamina) & Stockings (StaminaRegen) before Bra (CDR)
            if (preferStaminaSet && a.SetType == LoopRules.StaminaSetType && b.SetType == LoopRules.StaminaSetType)
            {
                int pa = a.PartsType == 2 ? 0 : (a.PartsType == 3 ? 1 : 2);
                int pb = b.PartsType == 2 ? 0 : (b.PartsType == 3 ? 1 : 2);
                if (pa != pb) return pa.CompareTo(pb);
            }
            // On DPS loadouts, prioritize offensive main-stat pieces (Power/AtkSpd/Crit/CDR/Pen/BossDmg) before defense/regen
            if (!preferStaminaSet)
            {
                int oa = OffensiveMainStatRank(a.MainOption);
                int ob = OffensiveMainStatRank(b.MainOption);
                if (oa != ob) return oa.CompareTo(ob);
            }
            if (a.NextUpgradeManaCost != b.NextUpgradeManaCost)
                return a.NextUpgradeManaCost.CompareTo(b.NextUpgradeManaCost);
            return a.InstanceId.CompareTo(b.InstanceId);
        }

        static int OffensiveMainStatRank(ArtifactOptionSnapshot opt)
        {
            if (opt == null) return 3;
            switch (opt.StatsType)
            {
                case 2:
                case 3:
                case 15:
                case 16:
                case 17:
                    return 0; // Direct Attack Power / Boss Damage / Penetration first
                case 6:
                case 7:
                case 10:
                case 13:
                    return 1; // Crit / AttackSpeed / CDR second
                default:
                    return 2; // Defense / HP / Stamina / Regen last
            }
        }

        /// <summary>
        /// Selects obsolete unequipped, unlocked Grade 1 (★ green) artifacts that already have a
        /// Grade >= 2 (★★ blue / ★★★ legendary) replacement covering the same slot so Progression can
        /// automatically recycle them into ManaCrystals for skill and blue/gold gear upgrades.
        /// Set 7 (Stamina Set) green pieces are strictly protected until a Grade >= 2 Set 7 piece of the
        /// exact same part is owned. Never touches equipped, locked, inactive, or Grade >= 2 items.
        /// </summary>
        public static List<long> ChooseObsoleteGrade1ToDismantle(
            int charId,
            int charAttackType,
            IList<ArtifactSnapshot> inventory,
            int maxBatch = 50)
        {
            var ids = new List<long>();
            if (inventory == null || inventory.Count == 0 || maxBatch <= 0) return ids;

            bool[] hasBlueStaminaPart = new bool[4];
            bool[] hasBlueSlotForChar = new bool[4];
            bool[,] hasBlueForAtkPart = new bool[3, 4];

            for (int i = 0; i < inventory.Count; i++)
            {
                var b = inventory[i];
                if (b == null || !b.IsActive || b.Grade < 2 || b.PartsType < 1 || b.PartsType > 3) continue;
                if (b.SetType == LoopRules.StaminaSetType)
                    hasBlueStaminaPart[b.PartsType] = true;
                if (b.AttackType == 2 || b.AttackType == charAttackType)
                    hasBlueSlotForChar[b.PartsType] = true;
                if (b.AttackType == 2)
                {
                    hasBlueForAtkPart[0, b.PartsType] = true;
                    hasBlueForAtkPart[1, b.PartsType] = true;
                    hasBlueForAtkPart[2, b.PartsType] = true;
                }
                else if (b.AttackType >= 0 && b.AttackType <= 1)
                {
                    hasBlueForAtkPart[b.AttackType, b.PartsType] = true;
                }
            }

            for (int i = 0; i < inventory.Count; i++)
            {
                if (ids.Count >= maxBatch) break;
                var a = inventory[i];
                if (a == null || !a.IsActive || a.Grade != 1 || a.EquipCharacterId > 0 || a.IsLock) continue;
                if (a.PartsType < 1 || a.PartsType > 3 || a.InstanceId <= 0) continue;

                bool replacedByBlue;
                if (a.SetType == LoopRules.StaminaSetType)
                {
                    replacedByBlue = hasBlueStaminaPart[a.PartsType];
                }
                else if (a.AttackType == 2 || a.AttackType == charAttackType)
                {
                    replacedByBlue = hasBlueSlotForChar[a.PartsType];
                }
                else if (a.AttackType >= 0 && a.AttackType <= 1)
                {
                    replacedByBlue = hasBlueForAtkPart[a.AttackType, a.PartsType];
                }
                else
                {
                    replacedByBlue = false;
                }

                if (replacedByBlue)
                    ids.Add(a.InstanceId);
            }
            return ids;
        }

        /// <summary>
        /// Selects 3 same-grade active, unequipped, unlocked, unenhanced (Level == 0) artifacts to merge via
        /// LifeActionArtifactCombine (pure [1,1,1] or [2,2,2] triples — never mixes grades so Grade 2 never
        /// downgrades, and never touches Grade 3 Legendary, equipped, locked, enhanced, or inactive items).
        /// Always protects at least one best copy of each Set 7 (Stamina Set) part unless a higher-grade or
        /// already-protected copy exists, and consumes the lowest-scoring duplicates first.
        /// In proactive Progression mode (not full bag), Grade 1 items are only merged once Grade 2+ covers
        /// the slot, and Grade 2 items are only merged when spare beyond the best copy per slot.
        /// </summary>
        public static List<long> ChooseMergeTriple(
            int charId,
            int charAttackType,
            IList<ArtifactSnapshot> inventory,
            bool allowGrade1,
            bool allowGrade2,
            bool proactiveProgression = false)
        {
            if (inventory == null || inventory.Count < 3 || (!allowGrade1 && !allowGrade2))
                return null;

            bool[] hasBlueStaminaPart = new bool[4];
            bool[] hasGoldStaminaPart = new bool[4];
            bool[] hasProtectedG1Stam = new bool[4];
            bool[] hasProtectedG2Stam = new bool[4];
            bool[] hasBlueSlotForChar = new bool[4];
            bool[,] hasBlueForAtkPart = new bool[3, 4];
            bool[] hasProtectedG2SlotForChar = new bool[4];
            bool[,] hasProtectedG2ForAtkPart = new bool[3, 4];

            // Pass 1: track already-protected coverage (equipped / locked / enhanced / Grade 3) and Grade >= 2 coverage
            for (int i = 0; i < inventory.Count; i++)
            {
                var b = inventory[i];
                if (b == null || !b.IsActive || b.PartsType < 1 || b.PartsType > 3) continue;
                bool isProtected = b.EquipCharacterId > 0 || b.IsLock || b.Level > 0 || b.Grade >= 3;

                if (b.SetType == LoopRules.StaminaSetType)
                {
                    if (b.Grade >= 2) hasBlueStaminaPart[b.PartsType] = true;
                    if (b.Grade >= 3) hasGoldStaminaPart[b.PartsType] = true;
                    if (isProtected && b.Grade >= 1) hasProtectedG1Stam[b.PartsType] = true;
                    if (isProtected && b.Grade >= 2) hasProtectedG2Stam[b.PartsType] = true;
                }

                if (b.Grade >= 2)
                {
                    if (b.AttackType == 2 || b.AttackType == charAttackType)
                        hasBlueSlotForChar[b.PartsType] = true;
                    if (b.AttackType == 2)
                    {
                        hasBlueForAtkPart[0, b.PartsType] = true;
                        hasBlueForAtkPart[1, b.PartsType] = true;
                        hasBlueForAtkPart[2, b.PartsType] = true;
                    }
                    else if (b.AttackType >= 0 && b.AttackType <= 1)
                    {
                        hasBlueForAtkPart[b.AttackType, b.PartsType] = true;
                    }

                    if (isProtected)
                    {
                        if (b.AttackType == 2 || b.AttackType == charAttackType)
                            hasProtectedG2SlotForChar[b.PartsType] = true;
                        if (b.AttackType == 2)
                        {
                            hasProtectedG2ForAtkPart[0, b.PartsType] = true;
                            hasProtectedG2ForAtkPart[1, b.PartsType] = true;
                            hasProtectedG2ForAtkPart[2, b.PartsType] = true;
                        }
                        else if (b.AttackType >= 0 && b.AttackType <= 1)
                        {
                            hasProtectedG2ForAtkPart[b.AttackType, b.PartsType] = true;
                        }
                    }
                }
            }

            // Pass 2: reserve the single best unequipped copy of any unguarded Set 7 part (and in proactive Progression,
            // reserve the single best Grade 2 copy per unguarded slot so we never eat a useful blue backup).
            var reservedIds = new HashSet<long>();
            var bestG1Stam = new ArtifactSnapshot[4];
            var bestG1StamScore = new double[] { double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity };
            var bestG2Stam = new ArtifactSnapshot[4];
            var bestG2StamScore = new double[] { double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity };
            var bestG2CharSlot = new ArtifactSnapshot[4];
            var bestG2CharSlotScore = new double[] { double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity, double.NegativeInfinity };

            for (int i = 0; i < inventory.Count; i++)
            {
                var a = inventory[i];
                if (a == null || !a.IsActive || a.EquipCharacterId > 0 || a.IsLock || a.Level > 0 || a.InstanceId <= 0) continue;
                if (a.PartsType < 1 || a.PartsType > 3 || (a.Grade != 1 && a.Grade != 2)) continue;

                double sc = ScoreArtifact(a, charAttackType, preferStaminaSet: a.SetType == LoopRules.StaminaSetType);
                if (a.SetType == LoopRules.StaminaSetType)
                {
                    if (a.Grade == 1 && !hasBlueStaminaPart[a.PartsType] && !hasProtectedG1Stam[a.PartsType] && sc > bestG1StamScore[a.PartsType])
                    {
                        bestG1Stam[a.PartsType] = a;
                        bestG1StamScore[a.PartsType] = sc;
                    }
                    else if (a.Grade == 2 && !hasGoldStaminaPart[a.PartsType] && !hasProtectedG2Stam[a.PartsType] && sc > bestG2StamScore[a.PartsType])
                    {
                        bestG2Stam[a.PartsType] = a;
                        bestG2StamScore[a.PartsType] = sc;
                    }
                }

                if (proactiveProgression && a.Grade == 2
                    && (a.AttackType == 2 || a.AttackType == charAttackType)
                    && !hasProtectedG2SlotForChar[a.PartsType]
                    && sc > bestG2CharSlotScore[a.PartsType])
                {
                    bestG2CharSlot[a.PartsType] = a;
                    bestG2CharSlotScore[a.PartsType] = sc;
                }
            }

            for (int p = 1; p <= 3; p++)
            {
                if (bestG1Stam[p] != null) reservedIds.Add(bestG1Stam[p].InstanceId);
                if (bestG2Stam[p] != null) reservedIds.Add(bestG2Stam[p].InstanceId);
                if (bestG2CharSlot[p] != null) reservedIds.Add(bestG2CharSlot[p].InstanceId);
            }

            // Pass 3: collect eligible Grade 1 and Grade 2 candidates separately (never mix grades!)
            var g1 = new List<ArtifactSnapshot>();
            var g2 = new List<ArtifactSnapshot>();
            for (int i = 0; i < inventory.Count; i++)
            {
                var a = inventory[i];
                if (a == null || !a.IsActive || a.EquipCharacterId > 0 || a.IsLock || a.Level > 0 || a.InstanceId <= 0) continue;
                if (a.PartsType < 1 || a.PartsType > 3) continue;
                if (reservedIds.Contains(a.InstanceId)) continue;

                if (a.Grade == 1 && allowGrade1)
                {
                    if (proactiveProgression)
                    {
                        bool replacedByBlue;
                        if (a.SetType == LoopRules.StaminaSetType)
                            replacedByBlue = hasBlueStaminaPart[a.PartsType];
                        else if (a.AttackType == 2 || a.AttackType == charAttackType)
                            replacedByBlue = hasBlueSlotForChar[a.PartsType];
                        else if (a.AttackType >= 0 && a.AttackType <= 1)
                            replacedByBlue = hasBlueForAtkPart[a.AttackType, a.PartsType];
                        else
                            replacedByBlue = false;
                        if (!replacedByBlue) continue;
                    }
                    g1.Add(a);
                }
                else if (a.Grade == 2 && allowGrade2)
                {
                    if (proactiveProgression)
                    {
                        // For the other character's attack-type-only Grade 2, keep if no protected/higher copy exists unless duplicated
                        if (a.AttackType != 2 && a.AttackType != charAttackType && a.AttackType >= 0 && a.AttackType <= 1)
                        {
                            if (!hasProtectedG2ForAtkPart[a.AttackType, a.PartsType] && !hasBlueSlotForChar[a.PartsType])
                                continue;
                        }
                    }
                    g2.Add(a);
                }
            }

            List<ArtifactSnapshot> pool = g1.Count >= 3 ? g1 : (g2.Count >= 3 ? g2 : null);
            if (pool == null) return null;

            // Consume weakest pieces first (ascending score, deterministic InstanceId tie-breaker)
            pool.Sort((x, y) =>
            {
                double sx = ScoreArtifact(x, charAttackType, preferStaminaSet: false);
                double sy = ScoreArtifact(y, charAttackType, preferStaminaSet: false);
                int cmp = sx.CompareTo(sy);
                return cmp != 0 ? cmp : x.InstanceId.CompareTo(y.InstanceId);
            });

            return new List<long>(3) { pool[0].InstanceId, pool[1].InstanceId, pool[2].InstanceId };
        }
    }
}
