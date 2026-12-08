#nullable disable
using System;
using System.Collections.Generic;

namespace Dustweave.TerritoryDefense
{
    public struct Point2
    {
        public double X, Z;
        public Point2(double x, double z) { X = x; Z = z; }
        public double LengthSq() { return X * X + Z * Z; }
        public double Length() { return Math.Sqrt(X * X + Z * Z); }
        public Point2 Normalized()
        {
            double l = Length();
            return l < 1e-8 ? new Point2(0, 0) : new Point2(X / l, Z / l);
        }
        public static Point2 operator +(Point2 a, Point2 b) { return new Point2(a.X + b.X, a.Z + b.Z); }
        public static Point2 operator -(Point2 a, Point2 b) { return new Point2(a.X - b.X, a.Z - b.Z); }
        public static Point2 operator *(Point2 a, double s) { return new Point2(a.X * s, a.Z * s); }
        public static double Dot(Point2 a, Point2 b) { return a.X * b.X + a.Z * b.Z; }
        public static double Distance(Point2 a, Point2 b) { return (a - b).Length(); }
        public static double DistanceSq(Point2 a, Point2 b) { return (a - b).LengthSq(); }
    }

    public enum HazardKind
    {
        Sector = 0,
        Rectangle = 1,
        SweptCircle = 2
    }

    public sealed class Hazard
    {
        public HazardKind Kind;
        public Point2 Origin;
        public Point2 Forward = new Point2(0, 1);
        public Point2 Velocity;
        public double Radius;
        public double InflateRadius;
        public double HalfAngleRad = Math.PI;
        public double HalfLength;
        public double HalfWidth;
        /// <summary>Seconds until damage activates. &lt;= 0 means hitbox is already live.</summary>
        public double Eta;
        /// <summary>Seconds from now until hazard fully ends.</summary>
        public double ActiveUntil = 1.0;
        public double Weight = 1.0;
        public string Tag = "";

        public double Clearance(Point2 p, double time = 0)
        {
            if (time > ActiveUntil) return double.PositiveInfinity;
            if (Kind == HazardKind.SweptCircle)
            {
                double moveT = Math.Max(0, time - Math.Max(0, Eta));
                double cx = Origin.X + Velocity.X * moveT;
                double cz = Origin.Z + Velocity.Z * moveT;
                return Math.Sqrt((p.X - cx) * (p.X - cx) + (p.Z - cz) * (p.Z - cz)) - Radius;
            }
            var fwd = Forward.LengthSq() > 1e-8 ? Forward.Normalized() : new Point2(0, 1);
            var right = new Point2(fwd.Z, -fwd.X);
            var rel = p - Origin;
            if (Kind == HazardKind.Rectangle)
            {
                double lf = Math.Abs(Point2.Dot(rel, fwd)) - HalfLength;
                double lr = Math.Abs(Point2.Dot(rel, right)) - HalfWidth;
                if (lf > 0 && lr > 0) return Math.Sqrt(lf * lf + lr * lr);
                return Math.Max(lf, lr);
            }
            // Sector (circle when HalfAngleRad >= ~PI); Minkowski-inflated uniformly by InflateRadius
            // across arc, both side rays, and apex to match the game's exact sector-vs-circle hit test.
            double dist = rel.Length();
            if (HalfAngleRad >= Math.PI - 0.02)
                return dist - (Radius + InflateRadius);

            double fwdProj = Point2.Dot(rel, fwd);
            double sideProj = Math.Abs(Point2.Dot(rel, right));
            double cosH = Math.Cos(HalfAngleRad);
            double sinH = Math.Sin(HalfAngleRad);
            // Project onto the positive side boundary ray of length Radius (clamped at 0 = apex)
            double rayProj = fwdProj * cosH + sideProj * sinH;
            double clampedRay = Math.Max(0, Math.Min(Radius, rayProj));
            double dx = fwdProj - cosH * clampedRay;
            double dy = sideProj - sinH * clampedRay;
            double distToRay = Math.Sqrt(dx * dx + dy * dy);
            bool insideAngle = dist < 1e-6 || (fwdProj / dist) >= cosH;
            double baseDist;
            if (insideAngle && dist <= Radius)
            {
                double distToArc = Radius - dist;
                baseDist = -Math.Min(distToArc, distToRay);
            }
            else if (insideAngle) baseDist = dist - Radius;
            else baseDist = distToRay;
            return baseDist - InflateRadius;
        }

        /// <summary>
        /// Closed-form earliest impact check for stationary player against a moving SweptCircle
        /// (projectiles and moving Boss charges). Returns min clearance over [0, ActiveUntil]
        /// and exact predicted time of entry into the danger radius.
        /// </summary>
        public double SweepClearance(Point2 p, out double impactEta)
        {
            if (Kind != HazardKind.SweptCircle)
            {
                impactEta = Eta;
                return Clearance(p, 0);
            }
            double t0 = Math.Max(0, Eta);
            double maxMoveT = Math.Max(0, ActiveUntil - t0);
            double ux = p.X - Origin.X;
            double uz = p.Z - Origin.Z;
            double vSq = Velocity.X * Velocity.X + Velocity.Z * Velocity.Z;
            if (vSq < 1e-6 || maxMoveT <= 1e-6)
            {
                impactEta = t0;
                return Math.Sqrt(ux * ux + uz * uz) - Radius;
            }
            double tStar = (ux * Velocity.X + uz * Velocity.Z) / vSq;
            if (tStar < 0) tStar = 0;
            else if (tStar > maxMoveT) tStar = maxMoveT;
            double dx = Origin.X + Velocity.X * tStar - p.X;
            double dz = Origin.Z + Velocity.Z * tStar - p.Z;
            double minDistSq = dx * dx + dz * dz;
            double clearance = Math.Sqrt(minDistSq) - Radius;
            if (clearance < 0.10)
            {
                double effR = Radius + 0.10;
                double halfChord = Math.Sqrt(Math.Max(0, effR * effR - minDistSq));
                double entryMoveT = Math.Max(0, tStar - halfChord / Math.Sqrt(vSq));
                impactEta = t0 + entryMoveT;
            }
            else
            {
                impactEta = t0 + tStar;
            }
            return clearance;
        }
    }

    public sealed class EnemySnapshot
    {
        public int Id;
        public int SpawnIndex;
        public Point2 Position;
        public Point2 SpawnPosition;
        public Point2 Forward = new Point2(0, 1);
        public int Hp;
        public int MaxHp;
        public bool IsBoss;
        public bool IsElite;
        /// <summary>True when a non-Boss mob spawns or stands inside/touching the Boss Room trigger (e.g., Stage 3-2 Boss Room adds).</summary>
        public bool InBossRoom;
        public double AttackRange = 2.0;
        public double DetectRange = 6.0;
        public double PatrolRange = 12.0;
        public bool HasLegendaryDrop;
        public bool HasUniqueDrop;
        public int CrystalDrop;
    }

    public sealed class LootSnapshot
    {
        public int Id;
        public Point2 Position;
        public int ItemType;
        public int Grade;
        public bool AutoCollect;
        public bool InFlight;
        /// <summary>True when a ground drop landed inside/touching the Boss Room trigger.</summary>
        public bool InBossRoom;
    }

    public sealed class CampCluster
    {
        public int CampId;
        public Point2 Center;
        public int AliveCount;
        public int EliteCount;
        public bool HasLegendaryDrop;
        public bool HasUniqueDrop;
        public int CrystalTotal;
        public List<EnemySnapshot> Enemies = new List<EnemySnapshot>();
    }

    public sealed class CombatInput
    {
        public Point2 PlayerPos;
        public Point2 PlayerForward = new Point2(0, 1);
        public int Hp = 12000;
        public int MaxHp = 12000;
        public double Stamina = 300;
        public double MaxStamina = 300;
        public double DashCost = 100;
        public double MoveSpeed = 4.0;
        public double DashSpeed = 10.0;
        public double DashTime = 0.30;
        public int CharacterId = 101;
        public bool IsDashing;
        public bool IsCastingLockedSkill;
        public bool IsTornadoActive;
        /// <summary>Live radius of Char 102's active Tornado (3.0m at Lv1-4, 4.0m at Lv5; 0 when inactive).</summary>
        public double ActiveTornadoRadius;
        /// <summary>Safe cast range of Char 102's Skill 1 projectile (4.8m Lv1-4, 5.8m Lv5-9, 6.8m Lv10).</summary>
        public double RangedSkill1Range = 4.8;
        /// <summary>Configured radius of Char 102's Tornado Ultimate (3.0m Lv1-4, 4.0m Lv5).</summary>
        public double RangedTornadoRadius = 3.0;
        /// <summary>True when Char 102's Skill 2 (Lv5+) applies the +50% Vulnerable debuff (prefer casting before Tornado).</summary>
        public bool RangedSkill2AppliesVulnerable;
        public bool Skill1Ready;
        public bool Skill2Ready;
        public bool Skill3Ready;
        public double PlayerRadius = 0.35;
        public EnemySnapshot Target;
        public IList<EnemySnapshot> NearbyEnemies = new EnemySnapshot[0];
        public IList<Hazard> Hazards = new Hazard[0];
        public Point2 PreviousMove;
        public bool BossRushTransit;
        /// <summary>True when clearing non-Boss field camps (FullClear / FieldFarm / Progression detour) for maximum efficiency while HP is healthy.</summary>
        public bool FieldClearFast;
        public Point2 NavHint;
        public bool HasNavHint;
        /// <summary>Seconds until an enemy's untelegraphed locked-on TargetSkill hits the player (only avoidable via Dash i-frames).</summary>
        public double IncomingTargetHitEta = double.PositiveInfinity;
        /// <summary>True if the imminent TargetSkill is from a Boss (always worth spending Dash stamina to i-frame).</summary>
        public bool IncomingTargetHitFromBoss;
        /// <summary>Non-zero when target is actively channeling a repeating caster-centered aura (e.g., Boss 5 53123 whirlwind) so melee kites outside until it ends instead of walking back in between pulses.</summary>
        public double TargetChasingAuraRadius;
        /// <summary>Live chase movement speed (m/s) of the enemy channeling TargetChasingAuraRadius (e.g. 5.0 Normal, 6.0 Hard, 7.8 Hard+53111).</summary>
        public double TargetChasingAuraSpeed;
        /// <summary>True while Boss 5 53123's 0-damage 5m opening lunge (id=1) is imminent or mid-flight before Pulse #1 activates.</summary>
        public bool HasChasingAuraLunge;
        /// <summary>Predicted world XZ endpoint of Boss 5 53123's opening 5m lunge so the player moves/dashes opposite to it for a 6-8m head start.</summary>
        public Point2 TargetChasingAuraLungeEnd;
        /// <summary>Deterministic countdown (seconds) until Target's next phase-table skill is a chasing whirlwind aura (e.g. Boss 5 53123).</summary>
        public double UpcomingChasingAuraEta = double.PositiveInfinity;
        /// <summary>True while Boss is actively channeling a multi-segment moving charge/zigzag (e.g. Boss 5 53124) so melee kites outside the zigzag box instead of diving back in between legs.</summary>
        public bool TargetMovingChargeActive;
        /// <summary>Center of the Boss Room arena when inside Boss Room so chasing-aura/zigzag kiting stays in open space instead of backing into corners.</summary>
        public Point2 ArenaCenter;
        public bool HasArenaCenter;
        /// <summary>True when the game's CanPlayerDash check is false (hit-stagger, stun, knockdown, paused) so Dash won't be falsely assumed available.</summary>
        public bool DashBlocked;
        /// <summary>True when NavMesh/Physics raycast to Target is blocked by a wall/pillar/fence so planner routes around via NavHint even at close range.</summary>
        public bool TargetBlockedByObstacle;
        /// <summary>True during persistent unstick recovery so planner suppresses dash-sprint into obstacles.</summary>
        public bool DisableSprintDash;
    }

    /// <summary>
    /// Pure C# Boss/enemy hazard timing & movement helpers shared by runtime hazard collection and unit tests.
    /// </summary>
    public static class HazardRules
    {
        /// <summary>
        /// Converts LifeActionIndicator animation-time elapsed/duration into real wall-clock ETA & expiry seconds
        /// using the indicator's AttackSpeed multiplier (e.g. 1.25x Hard, 1.875x Hard+53111).
        /// </summary>
        public static void ComputeIndicatorTiming(double duration, double elapsed, double speedMult, out double eta, out double activeUntil)
        {
            double spd = Math.Max(0.25, speedMult);
            eta = Math.Max(0.0, (duration + 0.15 - elapsed) / spd);
            activeUntil = Math.Max(0.20, (duration + 0.55 - elapsed) / spd);
        }

        /// <summary>
        /// Returns true when an ActiveRange can no longer execute any future hit checks:
        /// - Periodic (RangeHitPeriod &gt; 0, stationary OR moving such as 23122/33121/33122/53124):
        ///   client ActiveRange only hits at t = hitCount * (RangeHitPeriod / speedMult) &lt;= actualDuration;
        ///   once the next scheduled hit exceeds actualDuration, no further hit check can ever fire.
        /// - Stationary single-hit (RangeHitPeriod &lt;= 0, not moving): spent once hitCount &gt; 0.
        /// - Moving single-hit (RangeHitPeriod &lt;= 0, e.g. 23123/52121): continuous sweep while moving -> never spent here.
        /// </summary>
        public static bool IsSpentStationaryActiveRange(int hitCount, double rangeHitPeriod, double moveSpeed, double moveX, double moveZ, double actualDuration, double speedMult)
        {
            if (rangeHitPeriod > 0.0)
            {
                double spd = Math.Max(0.25, speedMult);
                double nextHitAt = hitCount * (rangeHitPeriod / spd);
                return nextHitAt > actualDuration + 1e-5;
            }
            bool isMoving = moveSpeed > 0.1 && (moveX * moveX + moveZ * moveZ) > 0.01;
            if (isMoving) return false;
            return hitCount > 0;
        }

        /// <summary>
        /// Computes exact distance a periodic moving RangeSkill (e.g. Boss 5 53124 / Boss 3 33122) travels
        /// between elapsedSec and hitTimeSec, clamped to the leg's total displacement.
        /// </summary>
        public static double ComputePeriodicHitTravelDist(double legDist, double moveSpeed, double speedMult, double elapsedSec, double hitTimeSec)
        {
            if (legDist <= 1e-4 || moveSpeed <= 0.1) return 0.0;
            double actualSpeed = moveSpeed * Math.Max(0.25, speedMult);
            double legTravelDur = legDist / actualSpeed;
            double clampedElapsed = Math.Max(0.0, Math.Min(elapsedSec, legTravelDur));
            double clampedHit = Math.Max(clampedElapsed, Math.Min(hitTimeSec, legTravelDur));
            return Math.Min(legDist, actualSpeed * (clampedHit - clampedElapsed));
        }

        /// <summary>
        /// Computes world-XZ displacement (MoveX right, MoveZ forward) matching LifeActionEntityViewController:
        /// right = Cross(up, fwd) = (fwd.Z, -fwd.X).
        /// </summary>
        public static Point2 LocalMoveToWorld(Point2 forward, double moveX, double moveZ)
        {
            var fwd = forward.LengthSq() > 1e-8 ? forward.Normalized() : new Point2(0, 1);
            var right = new Point2(fwd.Z, -fwd.X);
            return new Point2(fwd.X * moveZ + right.X * moveX, fwd.Z * moveZ + right.Z * moveX);
        }

        /// <summary>
        /// Computes remaining displacement of an already-started moving skill segment so subsequent predicted
        /// segments (e.g. Boss 5 53124 8-leg zigzag) start from the true chained endpoint instead of current pos.
        /// </summary>
        public static Point2 RemainingSegmentDisplacement(Point2 forward, double moveX, double moveZ, double moveSpeed, double speedMult, double realSecondsSinceStart)
        {
            if (moveSpeed <= 0.1 || (moveX * moveX + moveZ * moveZ) <= 0.01)
                return new Point2(0, 0);
            var delta = LocalMoveToWorld(forward, moveX, moveZ);
            double dist = delta.Length();
            double actualSpeed = moveSpeed * Math.Max(0.25, speedMult);
            double totalDur = dist / Math.Max(0.1, actualSpeed);
            if (realSecondsSinceStart <= 0.0) return delta;
            if (realSecondsSinceStart >= totalDur) return new Point2(0, 0);
            double remFrac = (totalDur - realSecondsSinceStart) / totalDur;
            return delta * remFrac;
        }

        /// <summary>
        /// Classifies whether a Boss phase slot's LifeActionRangeSkillTable rows represent either:
        /// - a chasing full-circle whirlwind aura (IsMoveActive == 0 with >= 2 caster-centered 360-deg pulses, e.g. Boss 5 53123), or
        /// - a multi-segment moving charge/zigzag special (Skill_Special with >= 2 moving 360-deg segments, e.g. Boss 3 33122 / Boss 5 53124).
        /// Rejects normal stationary cone/AoE specials such as Boss 4 43122 (single 130-deg cone) so they never trigger phantom AuraEta kiting.
        /// </summary>
        public static bool IsChasingAuraOrMultiChargeSlot(
            bool isMoveActiveZero,
            bool isSpecialAction,
            int repeatingSelfCircleCount,
            int movingFullCircleCount)
        {
            if (isMoveActiveZero && repeatingSelfCircleCount >= 2)
                return true;
            if (isSpecialAction && movingFullCircleCount >= 2)
                return true;
            return false;
        }

        /// <summary>
        /// Deterministic phase-rotation predictor mirroring MonsterEntity (LifeActionPhaseTable):
        /// returns seconds until the Boss's next skill is a chasing whirlwind (IsMoveActive == 0 &amp;&amp; RangeSkillGroupId &gt; 0),
        /// or PositiveInfinity if the upcoming skill is not a chasing aura.
        /// </summary>
        public static double ComputeUpcomingChasingAuraEta(
            bool nextSlotIsChasingAura,
            double nextSequenceDelaySec,
            double currentSkillRemainingSec,
            bool currentSkillIsChasingAura)
        {
            if (currentSkillIsChasingAura || !nextSlotIsChasingAura)
                return double.PositiveInfinity;
            return Math.Max(0.0, currentSkillRemainingSec) + Math.Max(0.0, nextSequenceDelaySec);
        }
    }

    public sealed class CombatDecision
    {
        public Point2 MoveDir;
        public bool UseDash;
        public int CastSkillSlot; // 0 = none, 1..3
        public string Reason = "";
        public double MinClearance = double.PositiveInfinity;
    }

    public static class HazardField
    {
        public static double RouteCost(Point2 start, Point2 dir, double speed, double horizon, IList<Hazard> hazards, Func<Point2, bool> passable, out double exitSeconds)
        {
            return RouteCost(start, dir, speed, horizon, hazards, passable, double.PositiveInfinity, out exitSeconds);
        }

        public static double RouteCost(Point2 start, Point2 dir, double speed, double horizon, IList<Hazard> hazards, Func<Point2, bool> passable, double maxClearDist, out double exitSeconds)
        {
            exitSeconds = 0;
            if (hazards == null || hazards.Count == 0) return 0;
            double moveDist = Math.Min(speed * horizon, maxClearDist);
            var end = start + dir * moveDist;
            double exposure = Exposure(start, end, horizon, hazards);
            bool insideNow = false;
            for (int h = 0; h < hazards.Count; h++)
            {
                double dummyEta;
                if (hazards[h].SweepClearance(start, out dummyEta) < 0.05) { insideNow = true; break; }
            }
            if (!insideNow) return exposure;

            // Currently inside danger (or in the path of a moving projectile/charge): search along this ray for earliest clear point.
            for (int i = 1; i <= 36; i++)
            {
                double t = i * 0.045;
                double dist = speed * t;
                if (dist > maxClearDist) break;
                var p = start + dir * dist;
                if (passable != null && !passable(p)) break;
                bool clear = true;
                for (int h = 0; h < hazards.Count; h++)
                {
                    var hz = hazards[h];
                    if (hz.Kind == HazardKind.SweptCircle)
                    {
                        double checkT = Math.Min(t, Math.Max(0, hz.ActiveUntil));
                        if (hz.Clearance(p, checkT) < 0.15) { clear = false; break; }
                        // Also confirm the swept circle won't immediately run into p right after t
                        double futureT = Math.Min(t + 0.18, Math.Max(0, hz.ActiveUntil));
                        if (hz.Clearance(p, futureT) < 0.10) { clear = false; break; }
                        // Confirm an upcoming moving charge (Eta > t + 0.18, e.g. Boss 5 53124 zigzag leg)
                        // will not sweep straight through p at any future time >= t!
                        double sweepEta;
                        if (hz.SweepClearance(p, out sweepEta) < 0.15 && sweepEta >= t - 0.08)
                        {
                            clear = false;
                            break;
                        }
                    }
                    else
                    {
                        if (hz.Clearance(p, Math.Min(t, Math.Max(0, hz.ActiveUntil))) < 0.15)
                        {
                            clear = false;
                            break;
                        }
                    }
                }
                if (clear)
                {
                    exitSeconds = t;
                    return t * 12.0 + exposure * 0.10;
                }
            }
            // Dead-end wall trap guard: never prefer walking into a wall (< 2.5m room) while still trapped inside a hazard
            // over open tangent/inward lanes with room to escape or dash around!
            double wallTrapPenalty = maxClearDist < 2.5 ? (2.5 - maxClearDist) * 250.0 : 0.0;
            exitSeconds = 9.9;
            return 1000.0 + wallTrapPenalty + exposure;
        }

        public static double Exposure(Point2 start, Point2 end, double horizon, IList<Hazard> hazards)
        {
            double cost = 0;
            if (hazards == null || hazards.Count == 0) return 0;
            double travel = Point2.Distance(start, end);
            for (int h = 0; h < hazards.Count; h++)
            {
                var hz = hazards[h];
                double vLen = hz.Kind == HazardKind.SweptCircle ? hz.Velocity.Length() : 0.0;
                // Fast bounding-sphere reject for distant hazards
                double boundR = hz.Kind == HazardKind.Rectangle
                    ? Math.Sqrt(hz.HalfLength * hz.HalfLength + hz.HalfWidth * hz.HalfWidth)
                    : (hz.Radius + hz.InflateRadius);
                double maxReach = boundR + travel + vLen * horizon + 0.5;
                if (Point2.DistanceSq(start, hz.Origin) > maxReach * maxReach) continue;

                double effTravel = travel + vLen * horizon;
                int steps = Math.Max(6, Math.Min(20, (int)Math.Ceiling(effTravel / 0.35)));
                double urgency = hz.Eta <= 0.15 ? 2.5 : hz.Eta <= 0.50 ? 1.8 : 1.0;
                for (int i = 1; i <= steps; i++)
                {
                    double f = (i - 0.5) / steps;
                    double t = horizon * f;
                    if (t > hz.ActiveUntil) continue;
                    var p = new Point2(start.X + (end.X - start.X) * f, start.Z + (end.Z - start.Z) * f);
                    double depth = -hz.Clearance(p, t);
                    if (depth > 0)
                        cost += hz.Weight * urgency * (1.0 + depth) * (horizon / steps);
                }
            }
            return cost;
        }
    }

    /// <summary>
    /// Pure C# boundary guard preventing field-clearing modes (FieldFarm, FullClear pre-Boss,
    /// Progression field clear) from targeting mobs/loot inside the Boss Room or stepping/dashing/lunging
    /// across the Boss Room trigger boundary (e.g., Stage 3-2 where field mobs spawn inside the Boss Room).
    /// </summary>
    public static class BossRoomGuard
    {
        public const double EntityExclusionMargin = 1.05;
        public const double MoveBoundaryMargin = 0.90;
        public const double PathBoundaryMargin = 0.75;

        public static bool IsEntityInBossRoom(double posDistToTrigger, double spawnDistToTrigger, double margin = EntityExclusionMargin)
        {
            return posDistToTrigger <= margin || spawnDistToTrigger <= margin;
        }

        public static bool IsLootInBossRoom(double posDistToTrigger, double margin = EntityExclusionMargin)
        {
            return posDistToTrigger <= margin;
        }

        /// <summary>
        /// Computes safe forward travel clearance along unitDir before entering within margin of the Boss Room trigger.
        /// If start is already grazing inside the soft margin (&lt;= margin), rays actively moving away remain open.
        /// </summary>
        public static double RayClearance(
            Point2 start,
            Point2 unitDir,
            double maxDist,
            Func<Point2, double> distToTrigger,
            double margin = MoveBoundaryMargin)
        {
            if (maxDist <= 0.05 || distToTrigger == null || unitDir.LengthSq() < 1e-6)
                return maxDist;
            var dir = unitDir.Normalized();
            double startDist = distToTrigger(start);
            if (double.IsPositiveInfinity(startDist)) return maxDist;
            if (startDist > margin + maxDist + 0.25) return maxDist;

            const double step = 0.25;
            double prevT = 0.0;
            for (double t = step; t <= maxDist + 0.001; t += step)
            {
                double clampedT = Math.Min(t, maxDist);
                var p = start + dir * clampedT;
                double d = distToTrigger(p);
                if (startDist > margin)
                {
                    if (d <= margin) return prevT;
                }
                else
                {
                    if (d <= startDist + 0.03) return 0.0;
                    if (d <= margin && d < startDist + clampedT * 0.25) return prevT;
                }
                prevT = clampedT;
                if (clampedT >= maxDist) break;
            }
            return maxDist;
        }

        /// <summary>
        /// Returns true if any waypoint or sampled point along a polyline path enters within margin of the Boss Room trigger.
        /// </summary>
        public static bool PathEntersBossRoom(
            IList<Point2> corners,
            Func<Point2, double> distToTrigger,
            double margin = PathBoundaryMargin)
        {
            if (corners == null || corners.Count == 0 || distToTrigger == null) return false;
            double startDist = distToTrigger(corners[0]);
            for (int i = 0; i < corners.Count; i++)
            {
                if (i == 0 && startDist <= margin)
                {
                    // Allow starting inside the soft buffer only if the first segment immediately exits outward
                }
                else if (distToTrigger(corners[i]) <= margin)
                {
                    return true;
                }
                if (i + 1 < corners.Count)
                {
                    var a = corners[i];
                    var b = corners[i + 1];
                    double segLen = Point2.Distance(a, b);
                    int steps = Math.Max(1, (int)Math.Ceiling(segLen / 0.5));
                    for (int s = 1; s < steps; s++)
                    {
                        double f = (double)s / steps;
                        var p = new Point2(a.X + (b.X - a.X) * f, a.Z + (b.Z - a.Z) * f);
                        double d = distToTrigger(p);
                        if (i == 0 && startDist <= margin && d > startDist + 0.05) continue;
                        if (d <= margin) return true;
                    }
                }
            }
            return false;
        }

        /// <summary>
        /// Final execution guard right before applying movement/dash/lunge-skill input while avoiding the Boss Room.
        /// Suppresses Char 101 Skill 2 lunges and Dash bursts that would cross the trigger buffer, and slides or stops walking.
        /// </summary>
        public static void GuardExecution(
            Point2 playerPos,
            ref Point2 moveDir,
            ref bool useDash,
            ref int castSkillSlot,
            int characterId,
            Point2? targetPos,
            double dashBurst,
            Func<Point2, double> distToTrigger,
            double margin = MoveBoundaryMargin)
        {
            if (distToTrigger == null) return;
            double curDist = distToTrigger(playerPos);
            if (double.IsPositiveInfinity(curDist)) return;

            if (castSkillSlot == 2 && characterId == 101 && targetPos.HasValue)
            {
                var toTarget = (targetPos.Value - playerPos).Normalized();
                if (toTarget.LengthSq() > 0.01)
                {
                    double lungeClr = RayClearance(playerPos, toTarget, 3.4, distToTrigger, margin);
                    if (lungeClr < 3.1)
                        castSkillSlot = 0;
                }
            }

            if (moveDir.LengthSq() <= 0.0025)
            {
                if (useDash && curDist <= margin + 0.5) useDash = false;
                return;
            }

            var unit = moveDir.Normalized();
            if (useDash)
            {
                double burst = Math.Max(1.0, dashBurst);
                double dashClr = RayClearance(playerPos, unit, burst + 0.2, distToTrigger, margin);
                if (dashClr < burst)
                    useDash = false;
            }

            double walkClr = RayClearance(playerPos, unit, 0.75, distToTrigger, margin);
            if (walkClr < 0.30)
            {
                double bestScore = double.NegativeInfinity;
                Point2 bestDir = new Point2(0, 0);
                for (int i = 0; i < 16; i++)
                {
                    double a = i * (2.0 * Math.PI / 16.0);
                    var cand = new Point2(Math.Cos(a), Math.Sin(a));
                    double cClr = RayClearance(playerPos, cand, 1.0, distToTrigger, margin);
                    if (cClr < 0.95) continue;
                    double align = Point2.Dot(cand, unit);
                    double nextD = distToTrigger(playerPos + cand * 0.5);
                    if (curDist <= margin ? (nextD <= curDist + 0.08) : (nextD < curDist - 0.05)) continue;
                    double sc = align * 2.0 + Math.Min(nextD - curDist, 0.6) * 3.0;
                    if (sc > bestScore)
                    {
                        bestScore = sc;
                        bestDir = cand;
                    }
                }
                moveDir = bestDir;
                if (moveDir.LengthSq() <= 0.0025) useDash = false;
            }
        }
    }

    public static class CampPlanner
    {
        public static List<CampCluster> GroupFieldCamps(IList<EnemySnapshot> enemies)
        {
            var byZone = new Dictionary<int, CampCluster>();
            if (enemies == null) return new List<CampCluster>();
            for (int i = 0; i < enemies.Count; i++)
            {
                var e = enemies[i];
                if (e == null || e.IsBoss || e.InBossRoom || e.Hp <= 0) continue;
                int cid = e.SpawnIndex >= 100 ? e.SpawnIndex / 100 : -1;
                if (cid < 0) cid = 900 + i;
                CampCluster camp;
                if (!byZone.TryGetValue(cid, out camp))
                {
                    camp = new CampCluster { CampId = cid };
                    byZone[cid] = camp;
                }
                camp.Enemies.Add(e);
                camp.AliveCount++;
                if (e.IsElite) camp.EliteCount++;
                if (e.HasLegendaryDrop) camp.HasLegendaryDrop = true;
                if (e.HasUniqueDrop) camp.HasUniqueDrop = true;
                camp.CrystalTotal += e.CrystalDrop;
            }
            var result = new List<CampCluster>(byZone.Values);
            for (int i = 0; i < result.Count; i++)
            {
                var c = result[i];
                double sx = 0, sz = 0;
                for (int j = 0; j < c.Enemies.Count; j++) { sx += c.Enemies[j].Position.X; sz += c.Enemies[j].Position.Z; }
                c.Center = new Point2(sx / c.Enemies.Count, sz / c.Enemies.Count);
            }
            return result;
        }

        /// <summary>
        /// Directional non-skipping camp ordering: advances naturally toward Legendary-bearing
        /// camps first without skipping closer intervening camps along the corridor.
        /// </summary>
        public static CampCluster ChooseNextCamp(Point2 playerPos, IList<CampCluster> camps, bool preferLegendaryDirection = true)
        {
            if (camps == null || camps.Count == 0) return null;
            CampCluster nearestLegendary = null;
            double bestLegDist = double.PositiveInfinity;
            if (preferLegendaryDirection)
            {
                for (int i = 0; i < camps.Count; i++)
                {
                    var c = camps[i];
                    if (c.AliveCount <= 0 || !c.HasLegendaryDrop) continue;
                    double d = Point2.Distance(playerPos, c.Center);
                    if (d < bestLegDist) { bestLegDist = d; nearestLegendary = c; }
                }
            }

            CampCluster best = null;
            double bestScore = double.PositiveInfinity;
            for (int i = 0; i < camps.Count; i++)
            {
                var c = camps[i];
                if (c.AliveCount <= 0) continue;
                double d = Point2.Distance(playerPos, c.Center);
                double score = d;
                if (nearestLegendary != null)
                {
                    if (c.CampId == nearestLegendary.CampId)
                    {
                        score -= 14.0;
                    }
                    else
                    {
                        // Favor camps lying roughly on the corridor toward the nearest Legendary camp
                        // so we naturally fight through them on the way without skipping mobs.
                        double detour = d + Point2.Distance(c.Center, nearestLegendary.Center) - bestLegDist;
                        if (detour <= 10.0) score -= 12.0; // On the path to Legendary camp!
                        else score += 16.0;                // Off-axis branch away from Legendary camp
                    }
                }
                else if (c.HasUniqueDrop)
                {
                    score -= 4.0;
                }
                if (score < bestScore) { bestScore = score; best = c; }
            }
            return best;
        }

        public static LootSnapshot ChooseNearestLoot(Point2 playerPos, IList<LootSnapshot> drops, double maxRadius = double.PositiveInfinity)
        {
            if (drops == null || drops.Count == 0) return null;
            LootSnapshot best = null;
            double bestDist = maxRadius;
            for (int i = 0; i < drops.Count; i++)
            {
                var l = drops[i];
                if (l == null || l.AutoCollect || l.InFlight || l.InBossRoom) continue;
                double d = Point2.Distance(playerPos, l.Position);
                if (d < bestDist) { bestDist = d; best = l; }
            }
            return best;
        }
    }

    public static class CombatPlanner
    {
        const int DirCount = 24;
        static readonly Point2[] CandidateDirs = BuildCandidateDirs();

        static Point2[] BuildCandidateDirs()
        {
            var dirs = new Point2[DirCount + 1];
            for (int i = 0; i < DirCount; i++)
            {
                double a = i * (2.0 * Math.PI / DirCount);
                dirs[i] = new Point2(Math.Cos(a), Math.Sin(a));
            }
            dirs[DirCount] = new Point2(0, 0);
            return dirs;
        }

        public static CombatDecision Decide(CombatInput input, Func<Point2, bool> passable = null)
        {
            return DecideCore(input, passable, null);
        }

        /// <summary>
        /// High-performance single-ray clearance overload: invokes rayClearance(unitDir) at most once per
        /// candidate direction (&lt;= 24 raycasts total instead of 1,300+ per tick).
        /// </summary>
        public static CombatDecision Decide(CombatInput input, Func<Point2, double> rayClearance)
        {
            return DecideCore(input, null, rayClearance);
        }

        static CombatDecision DecideCore(CombatInput input, Func<Point2, bool> passable, Func<Point2, double> rayClearance)
        {
            var result = new CombatDecision();
            if (input == null) return result;
            double speed = Math.Max(0.5, input.MoveSpeed);
            const double horizon = 0.65;

            // 1. Inspect current danger at player position (including closed-form SweptCircle arrival check)
            double minClearance = double.PositiveInfinity;
            double soonestInsideEta = double.PositiveInfinity;
            double soonestAnyEta = double.PositiveInfinity;
            double soonestThreatEta = double.PositiveInfinity;
            bool insideDanger = false;
            if (input.Hazards != null)
            {
                for (int i = 0; i < input.Hazards.Count; i++)
                {
                    var hz = input.Hazards[i];
                    double impactEta;
                    double c = hz.SweepClearance(input.PlayerPos, out impactEta);
                    if (c < minClearance) minClearance = c;
                    if (impactEta < soonestAnyEta) soonestAnyEta = impactEta;
                    if (c < 0.75 && impactEta < soonestThreatEta) soonestThreatEta = impactEta;
                    if (c < 0.10)
                    {
                        insideDanger = true;
                        if (impactEta < soonestInsideEta) soonestInsideEta = impactEta;
                    }
                }
            }
            result.MinClearance = minClearance;

            // 2. Determine desired ideal spacing & direction objective
            bool isRanged = input.CharacterId == 102;
            bool tornadoActive = isRanged && (input.IsTornadoActive || input.ActiveTornadoRadius > 0.1);
            double activeTornadoRadius = input.ActiveTornadoRadius > 0.1
                ? input.ActiveTornadoRadius
                : (input.RangedTornadoRadius > 0.1 ? input.RangedTornadoRadius : 3.0);
            bool chasingAura = input.TargetChasingAuraRadius > 0.1;
            bool chasingLunge = chasingAura && input.HasChasingAuraLunge;
            bool movingCharge = input.TargetMovingChargeActive && !chasingAura;
            double tornadoCastRange = Math.Max(3.0, activeTornadoRadius - 0.15);
            const double tornadoAuraHoldLead = 4.5;
            bool holdTornadoForBossPhase = input.Target != null && input.Target.IsBoss
                && (chasingAura || movingCharge || input.UpcomingChasingAuraEta <= tornadoAuraHoldLead);
            bool wantTornadoWindow = isRanged && input.Skill3Ready && !tornadoActive
                && input.Target != null && input.Target.Hp > 0
                && !holdTornadoForBossPhase;
            double prepLead = tornadoActive && !(input.MaxStamina > 0 && input.Stamina < input.MaxStamina * 0.65)
                ? 1.45
                : (input.MaxStamina > 0 && input.Stamina < input.MaxStamina * 0.65 ? 2.20 : 1.75);
            bool preppingChasingAura = !chasingAura && !movingCharge && input.UpcomingChasingAuraEta <= prepLead;
            double hpRatio = input.MaxHp > 0 ? (double)input.Hp / input.MaxHp : 1.0;
            bool aggressiveField = input.FieldClearFast && hpRatio >= (isRanged ? 0.72 : 0.55) && !chasingAura && !movingCharge && (input.Target == null || !input.Target.IsBoss);
            double tornadoIdealRange = activeTornadoRadius >= 3.8 ? 3.25 : 2.15;
            double tornadoApproachRange = activeTornadoRadius >= 3.8 ? 3.25 : 2.55;
            double tornadoAttackRange = activeTornadoRadius >= 3.8 ? 3.75 : 2.65;
            double idealRange = isRanged
                ? (tornadoActive
                    ? tornadoIdealRange
                    : (wantTornadoWindow && !preppingChasingAura && !insideDanger
                        ? tornadoApproachRange
                        : (aggressiveField ? 2.75 : 3.35)))
                : (aggressiveField ? 1.25 : 1.55);
            if (chasingAura) idealRange = Math.Max(idealRange, input.TargetChasingAuraRadius + 4.2);
            else if (movingCharge) idealRange = Math.Max(idealRange, 8.2);
            else if (preppingChasingAura) idealRange = Math.Max(idealRange, 8.0);
            double attackRange = isRanged ? (tornadoActive ? tornadoAttackRange : 3.95) : 2.05;

            bool hasHeavyInsideHazard = false;
            if (insideDanger && input.Hazards != null)
            {
                for (int i = 0; i < input.Hazards.Count; i++)
                {
                    double dummyEta;
                    if (input.Hazards[i].Weight >= 2.2 && input.Hazards[i].SweepClearance(input.PlayerPos, out dummyEta) < 0.10)
                    {
                        hasHeavyInsideHazard = true;
                        break;
                    }
                }
            }

            Point2 bestDir = new Point2(0, 0);
            double bestWarning = double.PositiveInfinity;
            double bestScore = double.NegativeInfinity;
            double bestExitSeconds = 0;
            double bestDirClear = double.PositiveInfinity;
            bool foundPassable = false;
            double[] dirClearances = new double[DirCount + 1];
            for (int i = 0; i <= DirCount; i++) dirClearances[i] = double.PositiveInfinity;

            for (int i = 0; i <= DirCount; i++)
            {
                var dir = CandidateDirs[i];
                double clearDist = double.PositiveInfinity;
                double minHardClear = (insideDanger || input.HasNavHint) ? 0.45 : 0.65;
                if (i != DirCount)
                {
                    if (rayClearance != null)
                    {
                        clearDist = rayClearance(dir);
                        dirClearances[i] = clearDist;
                        if (clearDist < minHardClear) continue;
                        if (clearDist < 1.30 && !insideDanger && !input.HasNavHint) continue;
                    }
                    else if (passable != null)
                    {
                        var probe1 = input.PlayerPos + dir * 0.65;
                        var probe2 = input.PlayerPos + dir * 1.30;
                        if (!passable(probe1)) { dirClearances[i] = 0.0; continue; }
                        if (!passable(probe2))
                        {
                            dirClearances[i] = 0.85;
                            if (!insideDanger && !input.HasNavHint) continue;
                        }
                    }
                }
                foundPassable = true;

                // Walking rays cannot pass straight through a Boss's solid CharacterController capsule (~0.60m),
                // whereas Dash (using dirClearances[i]) DOES phase through the Boss cleanly!
                double walkClearDist = clearDist;
                if (i != DirCount && input.Target != null && input.Target.Hp > 0 && input.Target.IsBoss)
                {
                    const double bossBodyR = 0.56;
                    var toBoss = input.Target.Position - input.PlayerPos;
                    double dBoss = toBoss.Length();
                    double proj = Point2.Dot(toBoss, dir);
                    if (dBoss <= bossBodyR + 0.08)
                    {
                        if (proj > 0.12) walkClearDist = Math.Min(walkClearDist, 0.05);
                    }
                    else if (proj > 0.0)
                    {
                        double perpSq = dBoss * dBoss - proj * proj;
                        if (perpSq < bossBodyR * bossBodyR)
                        {
                            double tHit = proj - Math.Sqrt(bossBodyR * bossBodyR - perpSq);
                            if (tHit >= 0.0) walkClearDist = Math.Min(walkClearDist, Math.Max(0.05, tHit));
                        }
                    }
                }

                double exitSec;
                double warnCost = HazardField.RouteCost(input.PlayerPos, dir, speed, horizon, input.Hazards, rayClearance != null ? null : passable, walkClearDist, out exitSec);
                var end = input.PlayerPos + dir * Math.Min(speed * horizon, walkClearDist);
                // Use a local steering step (<= 1.25m) for spacing/flanking/crowding so high MoveSpeed (5+ m/s Set 7)
                // never chords 3.25m straight past a Boss's flank to land behind it and pull ranged/melee into 0.8m!
                double steerStep = Math.Min(Math.Min(speed * 0.24, 1.25), walkClearDist);
                var steerPos = input.PlayerPos + dir * steerStep;

                double score = 0;
                // Smoothness tie-breaker
                score += 0.6 * Point2.Dot(dir, input.PreviousMove);
                if (i == DirCount) score -= 0.25;
                if (input.HasNavHint && !insideDanger && clearDist < 1.15)
                    score -= (1.15 - clearDist) * 3.5;

                // Soft enemy body crowding penalty (stronger skirting when rushing past field mobs; tight clustering when AOE-clearing healthy)
                if (input.NearbyEnemies != null)
                {
                    for (int e = 0; e < input.NearbyEnemies.Count; e++)
                    {
                        var en = input.NearbyEnemies[e];
                        if (en == null || en.Hp <= 0) continue;
                        double dEnd = Point2.Distance(steerPos, en.Position);
                        if (input.BossRushTransit && !en.IsBoss)
                            dEnd = Math.Min(dEnd, Point2.Distance(end, en.Position));
                        double minGap = input.BossRushTransit && !en.IsBoss
                            ? 2.65
                            : (aggressiveField && !en.IsBoss
                                ? (isRanged ? 1.45 : 0.65)
                                : (isRanged && !tornadoActive ? 2.25 : 0.95));
                        double penalty = input.BossRushTransit && !en.IsBoss
                            ? 11.0
                            : (aggressiveField && !en.IsBoss ? 2.5 : (en.IsBoss ? 6.0 : 8.0));
                        if (dEnd < minGap) score -= (minGap - dEnd) * penalty;
                    }
                }

                if (input.BossRushTransit && input.HasNavHint)
                {
                    score += Point2.Dot(dir, input.NavHint.Normalized()) * 25.0;
                }
                else if (input.Target != null && input.Target.Hp > 0)
                {
                    var target = input.Target;
                    double curDist = Point2.Distance(input.PlayerPos, target.Position);
                    double endDist = Point2.Distance(steerPos, target.Position);

                    if (chasingLunge)
                    {
                        // Boss 5 53123 id=1 (0-damage 5m forward lunge) is imminent/in-flight:
                        // move OPPOSITE to the lunge endpoint (past Boss's flank into open arena behind Boss!)
                        // instead of backing along the lunge vector where Boss would land on top of us!
                        double endDistFromLunge = Point2.Distance(steerPos, input.TargetChasingAuraLungeEnd);
                        score += endDistFromLunge * 22.0;
                        if (!double.IsPositiveInfinity(clearDist))
                            score += Math.Min(clearDist, 4.5) * 3.5;
                    }
                    else if (!chasingAura && !movingCharge && !preppingChasingAura && (curDist > attackRange + 0.25 || input.TargetBlockedByObstacle) && input.HasNavHint)
                    {
                        score += Point2.Dot(dir, input.NavHint.Normalized()) * 24.0;
                    }
                    else
                    {
                        double rangeErr = Math.Abs(endDist - idealRange);
                        score -= rangeErr * 13.5;
                        // Prefer flanking/back of Boss to dodge frontal cones naturally (stronger for ranged vs wide cones)
                        var toPlayer = (steerPos - target.Position).Normalized();
                        double facingDot = Point2.Dot(target.Forward.Normalized(), toPlayer);
                        if (target.IsBoss && !chasingAura && !movingCharge && !preppingChasingAura)
                            score -= facingDot * (isRanged ? 6.0 : 4.5);
                        // Gentle consistent orbit so melee keeps moving & dodges target windups
                        var tangent = new Point2(-toPlayer.Z, toPlayer.X);
                        score += Point2.Dot(dir, tangent) * ((chasingAura || movingCharge || preppingChasingAura) ? 5.2 : 2.2);
                        // While fighting Bosses (and especially during chasing whirlwind / zigzag charge), prefer open NavMesh lanes
                        // and pull back toward ArenaCenter when drifting near the rim so we never get pinned at a dead-end wall!
                        if (!double.IsPositiveInfinity(clearDist))
                        {
                            if (chasingAura || preppingChasingAura || movingCharge)
                                score += Math.Min(clearDist, 4.5) * (chasingAura ? 3.8 : 4.5);
                            else if (target.IsBoss)
                            {
                                score += Math.Min(clearDist, 4.5) * 1.2;
                                if (clearDist < 2.0) score -= (2.0 - clearDist) * 5.0;
                            }
                        }
                        if (insideDanger && !double.IsPositiveInfinity(clearDist))
                            score += Math.Min(clearDist, 6.0) * 2.0;
                        if (input.HasArenaCenter && (chasingAura || preppingChasingAura || movingCharge || target.IsBoss || insideDanger))
                        {
                            double curCenterDist = Point2.Distance(input.PlayerPos, input.ArenaCenter);
                            // During multi-segment moving zigzags (Boss 5 53124), the 8-leg box covers ArenaCenter:
                            // stay safely on the outer ring (up to 6.8m) instead of yanking the player into the center box!
                            double centerThreshold = movingCharge ? 6.8 : 4.5;
                            if (curCenterDist > centerThreshold)
                            {
                                double endCenterDist = Point2.Distance(steerPos, input.ArenaCenter);
                                bool highUrgency = chasingAura || preppingChasingAura || insideDanger;
                                double centerWeight = movingCharge
                                    ? 3.8
                                    : (curCenterDist > 6.5
                                        ? (highUrgency ? 9.5 : 7.5)
                                        : (highUrgency ? 5.5 : 3.8));
                                score += (curCenterDist - endCenterDist) * centerWeight;
                            }
                        }
                    }

                    // Anti-leash pull-in: while actively fighting an aggroed field mob, never drag it past PatrolRange - 3.5m
                    double antiLeashRange = isRanged ? 8.0 : 6.0;
                    double antiLeashMargin = isRanged ? 4.0 : 3.5;
                    if (!target.IsBoss && curDist <= antiLeashRange && target.PatrolRange > 3.0)
                    {
                        double mobDrift = Point2.Distance(target.Position, target.SpawnPosition);
                        if (mobDrift > target.PatrolRange - antiLeashMargin)
                        {
                            double playerToSpawnBefore = Point2.Distance(input.PlayerPos, target.SpawnPosition);
                            double playerToSpawnAfter = Point2.Distance(steerPos, target.SpawnPosition);
                            score += (playerToSpawnBefore - playerToSpawnAfter) * 22.0;
                        }
                    }
                }
                else if (input.HasNavHint)
                {
                    score += Point2.Dot(dir, input.NavHint.Normalized()) * 22.0;
                }

                double effectiveWarn = warnCost;
                if (aggressiveField && !hasHeavyInsideHazard && warnCost <= 1.8)
                {
                    // During healthy field clearing, don't kite away from soft trash-mob telegraphs;
                    // apply a gentle penalty and stay glued to the mob pack to cleave them down fast.
                    score -= warnCost * 4.5;
                    effectiveWarn = 0;
                }

                bool better = false;
                if (Math.Abs(effectiveWarn - bestWarning) > 0.005)
                    better = effectiveWarn < bestWarning;
                else
                    better = score > bestScore;

                if (better)
                {
                    bestWarning = effectiveWarn;
                    bestScore = score;
                    bestDir = dir;
                    bestExitSeconds = exitSec;
                    bestDirClear = clearDist;
                }
            }

            if (!foundPassable && input.HasNavHint) bestDir = input.NavHint.Normalized();
            result.MoveDir = bestDir;

            // 3. Dash decision (0.30s full i-frames + 3.0m burst + phase-through + cancels locked skill!)
            // IMPORTANT for Char 102: Tornado (1024) has RangeCancel=Remove, so ANY Dash destroys active Tornado!
            // While Tornado is active (movable + Super Armor), only Dash for unavoidable lethal/Boss threats.
            bool canDash = !input.IsDashing && !input.DashBlocked && input.Stamina >= input.DashCost;
            bool imminentTargetHit = input.IncomingTargetHitEta <= 0.23 && input.IncomingTargetHitEta >= -0.04;
            bool worthIframeTarget = imminentTargetHit && (tornadoActive
                ? (input.IncomingTargetHitFromBoss && hpRatio < 0.70)
                : (input.IncomingTargetHitFromBoss || input.BossRushTransit || (!aggressiveField && input.Stamina >= input.DashCost + 50)));
            if (canDash)
            {
                bool chasingAuraDash = false;
                if (chasingLunge && input.Target != null)
                {
                    // Opening 53123 lunge-counter Dash: if Boss's 5m lunge lands near us (< 4.8m), spend ONE dash
                    // opposite to TargetChasingAuraLungeEnd into open space for an instant 6-8m head start that
                    // burns 35-60% of 53123 while Boss chases across the room (saving 2-3 dashes + preventing lifesteal)!
                    double distToLungeEnd = Point2.Distance(input.PlayerPos, input.TargetChasingAuraLungeEnd);
                    double bossChaseSpd = input.TargetChasingAuraSpeed > 0.1 ? input.TargetChasingAuraSpeed : 5.0;
                    bool worthLungeDash = distToLungeEnd < 4.8 && (input.Stamina >= input.DashCost + 60 || bossChaseSpd >= 5.5);
                    if (worthLungeDash)
                    {
                        double dashBurst = Math.Max(1.0, input.DashSpeed * input.DashTime);
                        double bestDashScore = double.NegativeInfinity;
                        Point2 bestDashDir = new Point2(0, 0);
                        for (int i = 0; i < DirCount; i++)
                        {
                            double clr = dirClearances[i];
                            if (clr < 1.8) continue;
                            var d = CandidateDirs[i];
                            double travel = Math.Min(dashBurst, clr);
                            var dashEnd = input.PlayerPos + d * travel;
                            double dScore = Point2.Distance(dashEnd, input.TargetChasingAuraLungeEnd) * 3.6
                                + Math.Min(clr, 4.5) * 1.6
                                + 0.25 * Point2.Dot(d, input.PreviousMove);
                            if (input.HasArenaCenter)
                                dScore -= Math.Max(0.0, Point2.Distance(dashEnd, input.ArenaCenter) - 6.5) * 1.2;
                            if (dScore > bestDashScore)
                            {
                                bestDashScore = dScore;
                                bestDashDir = d;
                            }
                        }
                        if (bestDashDir.LengthSq() > 0.01)
                        {
                            chasingAuraDash = true;
                            result.UseDash = true;
                            result.MoveDir = bestDashDir;
                            result.Reason = "dash-lunge-counter";
                        }
                    }
                }
                if (!chasingAuraDash && chasingAura && input.Target != null)
                {
                    // Predict Boss closing over the upcoming pulse ETA (e.g. Hard Boss 5 at 6.0 m/s or 7.8 m/s under 53111):
                    // hold Dash until inside the 0.30s i-frame window (eta <= 0.18s) AND predicted Boss distance at impact
                    // enters the real hitbox (or player is locked in a skill animation).
                    double bossChaseSpd = input.TargetChasingAuraSpeed > 0.1 ? input.TargetChasingAuraSpeed : 5.0;
                    double soonestAuraEta = double.PositiveInfinity;
                    if (input.Hazards != null)
                    {
                        for (int i = 0; i < input.Hazards.Count; i++)
                        {
                            var hz = input.Hazards[i];
                            if (hz.Kind == HazardKind.Sector && hz.HalfAngleRad >= Math.PI - 0.05 && hz.Radius >= input.TargetChasingAuraRadius)
                            {
                                if (hz.Eta < soonestAuraEta) soonestAuraEta = hz.Eta;
                            }
                        }
                    }
                    if (double.IsPositiveInfinity(soonestAuraEta)) soonestAuraEta = soonestAnyEta;
                    // Exact source-verified collision boundary (RangeRadius + playerColliderRadius):
                    // hold Dash until eta <= 0.13s AND predicted impact distance actually enters the real hitbox,
                    // so we walk & regen stamina through 3.5-4.6m gaps instead of burning 900 stamina in 3.7s!
                    double hitR = input.TargetChasingAuraRadius + input.PlayerRadius + 0.05;
                    double walkDist = Math.Min(speed * Math.Max(0.0, soonestAuraEta), bestDirClear);
                    var walkEnd = input.PlayerPos + bestDir * walkDist;
                    double bossStep = bossChaseSpd * Math.Max(0.0, soonestAuraEta + 0.02);
                    double predictedDistAtHit = Point2.Distance(walkEnd, input.Target.Position) - bossStep;
                    double curDistToBoss = Point2.Distance(input.PlayerPos, input.Target.Position);
                    bool auraHitImminent = soonestAuraEta <= 0.13 && (predictedDistAtHit <= hitR || (soonestAuraEta <= 0.04 && curDistToBoss <= hitR + 0.10));
                    bool lockedCancel = input.IsCastingLockedSkill && soonestAuraEta <= 0.38 && (predictedDistAtHit <= hitR + 0.70 || curDistToBoss <= hitR + 0.25);
                    if (auraHitImminent || lockedCancel)
                    {
                        chasingAuraDash = true;
                        result.UseDash = true;
                        result.Reason = "dash-dodge";
                        // Choose optimal Dash escape lane: full 3.0m burst maximizing post-dash separation + open NavMesh space
                        // so a player cornered against the Boss Room wall dashes tangentially into open arena instead of into the wall!
                        double dashBurst = Math.Max(1.0, input.DashSpeed * input.DashTime);
                        double dNow = Point2.Distance(input.PlayerPos, input.Target.Position);
                        var chaseDir = (input.PlayerPos - input.Target.Position).Normalized();
                        var bossEnd = input.Target.Position + chaseDir * Math.Min(dNow, bossChaseSpd * input.DashTime * 0.65);
                        double bestDashScore = double.NegativeInfinity;
                        Point2 bestDashDir = result.MoveDir;
                        for (int pass = 0; pass < 2 && bestDashScore <= double.NegativeInfinity; pass++)
                        {
                            double minClr = pass == 0 ? 1.85 : 1.15;
                            for (int i = 0; i < DirCount; i++)
                            {
                                double clr = dirClearances[i];
                                if (clr < minClr) continue;
                                var d = CandidateDirs[i];
                                double travel = Math.Min(dashBurst, clr);
                                var dashEnd = input.PlayerPos + d * travel;
                                double dScore = Point2.Distance(dashEnd, bossEnd) * 3.2
                                    + Point2.Distance(dashEnd, input.Target.Position) * 1.2
                                    + Math.Min(clr, 4.5) * 1.8
                                    + 0.30 * Point2.Dot(d, input.PreviousMove);
                                if (input.HasArenaCenter)
                                    dScore -= Math.Max(0.0, Point2.Distance(dashEnd, input.ArenaCenter) - 6.5) * 1.2;
                                if (dScore > bestDashScore)
                                {
                                    bestDashScore = dScore;
                                    bestDashDir = d;
                                }
                            }
                        }
                        if (bestDashDir.LengthSq() > 0.01)
                            result.MoveDir = bestDashDir;
                    }
                }

                if (chasingAuraDash)
                {
                    // Handled above with predictive closing distance & wall-escape dash direction.
                }
                else if (insideDanger && (!aggressiveField || hasHeavyInsideHazard || (hpRatio < 0.70 && soonestInsideEta <= 0.18 && minClearance < -0.25)))
                {
                    // Dash when walking won't clear in time, OR deep inside an imminent/live hitbox, OR canceling a locked skill!
                    // Do NOT waste 100 stamina if barely grazing the outer safety margin and 1 step clears before impact.
                    // During Char 102 Tornado (movable + Super Armor, destroyed by Dash), only Dash if walking truly fails
                    // or a heavy lethal hitbox is unavoidable.
                    bool walkFails = bestExitSeconds > Math.Max(0.02, soonestInsideEta - 0.10);
                    bool deepImminent = movingCharge
                        ? (soonestInsideEta <= 0.24 && minClearance < 0.05)
                        : (soonestInsideEta <= 0.20 && minClearance < -0.10);
                    bool lockedCancel = input.IsCastingLockedSkill && soonestInsideEta <= 0.45;
                    bool wantDash;
                    Point2 escapeDashDir = bestDir;
                    if (movingCharge)
                    {
                        // Against 53124/33122 zigzag charges: NEVER burn Dash > 0.24s early unless the Dash landing spot
                        // completely exits ALL immediate hazards (within 0.42s); otherwise walk first and trigger Dash inside
                        // the 0.30s i-frame window (soonestInsideEta <= 0.24s) so i-frames cover the exact impact!
                        double dashEndClr;
                        escapeDashDir = ChooseEscapeDashDir(input, dirClearances, bestDir, bestDirClear, out dashEndClr);
                        bool iframeWindowDash = soonestInsideEta <= 0.24 && (walkFails || deepImminent);
                        bool cleanEarlyEscape = walkFails && soonestInsideEta <= 0.42
                            && (double.IsPositiveInfinity(dashEndClr) || dashEndClr >= 0.15);
                        wantDash = iframeWindowDash || cleanEarlyEscape || lockedCancel;
                    }
                    else
                    {
                        bool tornadoNeedsDash = walkFails && (hasHeavyInsideHazard || hpRatio < 0.75 || deepImminent);
                        wantDash = tornadoActive ? tornadoNeedsDash : (walkFails || deepImminent || lockedCancel);
                    }
                    if (!chasingAura && wantDash)
                    {
                        result.UseDash = true;
                        result.Reason = "dash-dodge";
                        if (movingCharge)
                            result.MoveDir = escapeDashDir;
                        else
                        {
                            double ignoredClr;
                            result.MoveDir = ChooseEscapeDashDir(input, dirClearances, bestDir, bestDirClear, out ignoredClr);
                        }
                    }
                }
                else if (worthIframeTarget)
                {
                    // Untelegraphed locked-on TargetSkill (e.g., Boss 1 13111 / Boss 4 43111 / Elites) cannot be out-walked;
                    // trigger Dash right inside the 0.30s invulnerability window to completely negate damage!
                    if (result.MoveDir.LengthSq() < 0.04 && input.Target != null)
                    {
                        var away = (input.PlayerPos - input.Target.Position).Normalized();
                        if (away.LengthSq() < 0.04) away = new Point2(1, 0);
                        result.MoveDir = new Point2(-away.Z, away.X);
                    }
                    result.UseDash = true;
                    result.Reason = "dash-iframe";
                }
                else if (input.BossRushTransit)
                {
                    // During BossRush corridor transit, phase-through Dash immediately when body-blocked by a dense
                    // elite/mob pack (2+ mobs < 1.85m, or a direct front blocker < 1.25m) instead of getting pinned!
                    int rushCloseCount = 0;
                    bool rushFrontBlocker = false;
                    Point2 navDir = input.HasNavHint && input.NavHint.LengthSq() > 0.01 ? input.NavHint.Normalized() : bestDir.Normalized();
                    if (input.NearbyEnemies != null)
                    {
                        for (int e = 0; e < input.NearbyEnemies.Count; e++)
                        {
                            var en = input.NearbyEnemies[e];
                            if (en == null || en.Hp <= 0 || en.IsBoss) continue;
                            var rel = en.Position - input.PlayerPos;
                            double d = rel.Length();
                            if (d < 1.85) rushCloseCount++;
                            if (d < 1.25 && navDir.LengthSq() > 0.01 && (d < 0.35 || Point2.Dot(rel * (1.0 / d), navDir) > 0.35))
                                rushFrontBlocker = true;
                        }
                    }
                    if (rushCloseCount >= 2 || rushFrontBlocker)
                    {
                        if (navDir.LengthSq() > 0.01) result.MoveDir = navDir;
                        result.UseDash = true;
                        result.Reason = "dash-uncrowd";
                    }
                    else
                    {
                        // Sprint dash ONLY while keeping healthy stamina reserved for emergency dodges / elite chokepoints
                        double rushReserve = Math.Max(180.0, input.MaxStamina * 0.60);
                        if (!input.DisableSprintDash && bestDir.LengthSq() > 0.25 && bestDirClear >= 2.2 && input.Stamina >= input.DashCost + rushReserve)
                        {
                            result.UseDash = true;
                            result.Reason = "dash-sprint";
                        }
                    }
                }
                else if (aggressiveField && !tornadoActive && !input.DisableSprintDash && bestDir.LengthSq() > 0.25 && !hasHeavyInsideHazard)
                {
                    // High-efficiency field clearing: dash-sprint between distant camps/loot or closing 3m+ gaps while healthy!
                    double distToGoal = input.Target != null && input.Target.Hp > 0
                        ? Point2.Distance(input.PlayerPos, input.Target.Position)
                        : (input.HasNavHint ? input.NavHint.Length() : 0.0);
                    bool distantTransit = (input.Target == null && input.HasNavHint && distToGoal > 3.2)
                        || (input.Target != null && distToGoal > attackRange + 2.8);
                    double staminaReserve = hpRatio >= 0.80 ? 50.0 : 100.0;
                    bool alignedWithNav = !input.HasNavHint || Point2.Dot(bestDir.Normalized(), input.NavHint.Normalized()) > 0.50;
                    double dashLaneClear = rayClearance != null ? rayClearance(bestDir.Normalized()) : 4.5;
                    if (distantTransit && alignedWithNav && dashLaneClear >= 2.2 && input.Stamina >= input.DashCost + staminaReserve)
                    {
                        result.UseDash = true;
                        result.Reason = "dash-sprint";
                    }
                }
                else if (!aggressiveField && !tornadoActive && input.NearbyEnemies != null)
                {
                    int closeCount = 0;
                    for (int e = 0; e < input.NearbyEnemies.Count; e++)
                        if (input.NearbyEnemies[e].Hp > 0 && Point2.Distance(input.PlayerPos, input.NearbyEnemies[e].Position) < 1.35)
                            closeCount++;
                    if (closeCount >= 3 && input.Stamina >= input.DashCost + 80)
                    {
                        result.UseDash = true;
                        result.Reason = "dash-uncrowd";
                    }
                }
            }

            // 4. Active skill dispatch (Normal attack is automatic in-engine!)
            if (!result.UseDash && !input.BossRushTransit && !input.IsDashing && !input.IsCastingLockedSkill && !input.TargetBlockedByObstacle && input.Target != null && input.Target.Hp > 0)
            {
                double distToTarget = Point2.Distance(input.PlayerPos, input.Target.Position);
                // Keep ranged auraHoldLead strictly above prepLead so a 1.33s-rooted Skill 1/2 is NEVER started
                // once disengage prep for Boss 5 53123/53124 has begun (or is within 0.15s of starting)!
                double auraHoldLead = isRanged ? Math.Max(prepLead + 0.15, 1.95) : Math.Max(prepLead * 0.65, 0.95);
                double threatHoldEta = isRanged ? 1.10 : 0.65;
                double targetHitHoldEta = isRanged ? 1.00 : 0.60;
                bool holdForAura = (chasingAura && distToTarget < input.TargetChasingAuraRadius + 2.2)
                    || movingCharge
                    || input.UpcomingChasingAuraEta <= auraHoldLead;
                bool holdForTargetHit = input.IncomingTargetHitEta <= targetHitHoldEta && (input.IncomingTargetHitFromBoss || (!aggressiveField && canDash));
                bool safeToLockMove = aggressiveField
                    ? !hasHeavyInsideHazard
                    : (!insideDanger && !holdForAura && soonestThreatEta > threatHoldEta && !holdForTargetHit);
                if (isRanged)
                {
                    // Char 102 optimal rotation:
                    // 1) Skill 2 (High Tide, 5.0x2.8m) applies 5-10s +50% Vulnerable at Lv5+ -> cast BEFORE Tornado on Bosses/Elites!
                    // 2) Skill 3 (Tornado, movable + Super Armor, 3.0m Lv1-4 / 4.0m Lv5, 30s CD, cancelled by Dash) ->
                    //    always hold when Boss 5 whirlwind/zigzag is active or imminent (<= 4.5s) or inside danger so Tornado
                    //    never carries into 53124 (1.0s knockdown zigzag)!
                    // 3) Skill 1 (Aqua Blast, piercing projectile, 1.33s windup, 4.8m / 5.8m / 6.8m by level + %CurrentHP).
                    double skill1Range = Math.Max(4.7, input.RangedSkill1Range);
                    bool bossOrElite = input.Target.IsBoss || input.Target.IsElite;
                    bool safeToCastTornado = aggressiveField
                        ? !hasHeavyInsideHazard
                        : (!insideDanger && !holdTornadoForBossPhase);
                    bool preferSkill2BeforeTornado = bossOrElite
                        && input.RangedSkill2AppliesVulnerable
                        && input.Skill2Ready
                        && safeToLockMove
                        && distToTarget <= 4.7;

                    if (preferSkill2BeforeTornado)
                        result.CastSkillSlot = 2;
                    else if (input.Skill3Ready && distToTarget <= tornadoCastRange && safeToCastTornado)
                        result.CastSkillSlot = 3;
                    else if (safeToLockMove && input.Skill2Ready && distToTarget <= 4.7)
                        result.CastSkillSlot = 2;
                    else if (safeToLockMove && input.Skill1Ready && distToTarget <= skill1Range)
                        result.CastSkillSlot = 1;
                }
                else
                {
                    // Char 101: Melee skills
                    if (safeToLockMove && input.Skill3Ready && distToTarget <= 3.2)
                        result.CastSkillSlot = 3;
                    else if (safeToLockMove && input.Skill2Ready && distToTarget <= 3.0)
                        result.CastSkillSlot = 2;
                    else if (safeToLockMove && input.Skill1Ready && distToTarget <= 2.8)
                        result.CastSkillSlot = 1;
                }
            }

            if (string.IsNullOrEmpty(result.Reason))
            {
                if (insideDanger && (!aggressiveField || hasHeavyInsideHazard)) result.Reason = "dodge";
                else if (result.CastSkillSlot > 0) result.Reason = "skill-" + result.CastSkillSlot;
                else if (input.BossRushTransit) result.Reason = "rush-boss";
                else if (input.Target != null) result.Reason = input.Target.IsBoss ? "fight-boss" : "fight-mob";
                else result.Reason = "move";
            }
            return result;
        }

        /// <summary>
        /// Selects a safe Dash escape lane across all 24 directions using full Dash clearance (phases through Bosses/mobs
        /// with 0.30s i-frames). Strongly rejects dead-end arena walls so a cornered player dashes tangentially or through
        /// the Boss into open ArenaCenter space instead of dashing face-first into the rim.
        /// </summary>
        static Point2 ChooseEscapeDashDir(CombatInput input, double[] dirClearances, Point2 fallbackDir, double fallbackClr, out double chosenImmediateClr)
        {
            double dashBurst = Math.Max(1.0, input.DashSpeed * input.DashTime);
            double dashTime = Math.Max(0.15, input.DashTime);
            double curCenterDist = input.HasArenaCenter ? Point2.Distance(input.PlayerPos, input.ArenaCenter) : 0.0;
            bool hasBossTarget = input.Target != null && input.Target.Hp > 0 && input.Target.IsBoss;
            bool movingCharge = input.TargetMovingChargeActive;
            var bossFwd = hasBossTarget && input.Target.Forward.LengthSq() > 1e-6 ? input.Target.Forward.Normalized() : new Point2(0, 1);

            Action<Point2, double[], double[]> evalLanding = (dashEnd, immOut, futOut) =>
            {
                double minImm = double.PositiveInfinity;
                double minFut = double.PositiveInfinity;
                if (input.Hazards != null)
                {
                    for (int h = 0; h < input.Hazards.Count; h++)
                    {
                        var hz = input.Hazards[h];
                        if (hz.ActiveUntil <= dashTime * 0.90) continue;
                        double checkT = Math.Min(dashTime, Math.Max(0.0, hz.ActiveUntil));
                        double c = hz.Clearance(dashEnd, checkT);
                        if (hz.Kind == HazardKind.SweptCircle)
                        {
                            double cMid = hz.Clearance(dashEnd, Math.Min(dashTime + 0.15, Math.Max(0.0, hz.ActiveUntil)));
                            double cLate = hz.Clearance(dashEnd, Math.Min(dashTime + 0.30, Math.Max(0.0, hz.ActiveUntil)));
                            if (cMid < c) c = cMid;
                            if (cLate < c) c = cLate;
                            double dummyEta;
                            double cs = hz.SweepClearance(dashEnd, out dummyEta);
                            if (cs < c && dummyEta >= dashTime * 0.85) c = cs;
                        }
                        if (hz.Eta <= dashTime + 0.48)
                        {
                            if (c < minImm) minImm = c;
                        }
                        else if (hz.Eta <= dashTime + 1.25)
                        {
                            if (c < minFut) minFut = c;
                        }
                    }
                }
                immOut[0] = minImm;
                futOut[0] = minFut;
            };

            double[] immBuf = new double[1];
            double[] futBuf = new double[1];

            // If fallbackDir is NOT wall-blocked (>= 2.25m room) and dashing along it exits BOTH immediate and upcoming
            // hazards cleanly without slamming into the rim, keep that exact optimal shortest-exit direction!
            if (fallbackDir.LengthSq() > 0.01 && fallbackClr >= 2.25)
            {
                var fbNorm = fallbackDir.Normalized();
                var fbEnd = input.PlayerPos + fbNorm * Math.Min(dashBurst, fallbackClr);
                evalLanding(fbEnd, immBuf, futBuf);
                double rimRejectDist = movingCharge ? 7.1 : 6.5;
                bool movingIntoRim = input.HasArenaCenter && curCenterDist > rimRejectDist && Point2.Distance(fbEnd, input.ArenaCenter) > curCenterDist + 0.5;
                bool immClear = double.IsPositiveInfinity(immBuf[0]) || immBuf[0] >= 0.15;
                bool futClear = double.IsPositiveInfinity(futBuf[0]) || futBuf[0] >= 0.15;
                if (immClear && (!movingCharge || futClear) && !movingIntoRim)
                {
                    chosenImmediateClr = immBuf[0];
                    return fallbackDir;
                }
            }

            double[] minClearThresholds = { 2.10, 1.25, 0.55 };
            for (int pass = 0; pass < minClearThresholds.Length; pass++)
            {
                double minClr = minClearThresholds[pass];
                double bestScore = double.NegativeInfinity;
                Point2 bestDashDir = new Point2(0, 0);
                double bestImmClr = double.NegativeInfinity;
                for (int i = 0; i < DirCount; i++)
                {
                    double clr = dirClearances[i];
                    if (clr < minClr) continue;
                    var d = CandidateDirs[i];
                    double travel = Math.Min(dashBurst, clr);
                    var dashEnd = input.PlayerPos + d * travel;
                    evalLanding(dashEnd, immBuf, futBuf);
                    double endImmClr = immBuf[0];
                    double endFutClr = futBuf[0];

                    double score = 0.0;
                    if (double.IsPositiveInfinity(endImmClr) || endImmClr >= 0.15)
                        score += 220.0;
                    if (!double.IsPositiveInfinity(endImmClr))
                        score += Math.Min(endImmClr, 0.75) * 28.0;
                    if (double.IsPositiveInfinity(endFutClr) || endFutClr >= 0.15)
                        score += 75.0;
                    if (!double.IsPositiveInfinity(endFutClr))
                        score += Math.Min(endFutClr, 0.75) * 18.0;
                    score += Math.Min(clr, 5.5) * 7.0 + travel * 6.0;
                    if (input.HasArenaCenter)
                    {
                        if (movingCharge)
                        {
                            // Do NOT yank player into ArenaCenter (center of 53124 zigzag box!);
                            // only gently steer off the outer wall past 7.0m.
                            if (curCenterDist > 7.0)
                            {
                                double endCenterDist = Point2.Distance(dashEnd, input.ArenaCenter);
                                score += (curCenterDist - endCenterDist) * 4.0;
                            }
                        }
                        else if (curCenterDist > 4.2)
                        {
                            double endCenterDist = Point2.Distance(dashEnd, input.ArenaCenter);
                            score += (curCenterDist - endCenterDist) * (curCenterDist > 6.2 ? 14.0 : 7.0);
                        }
                    }
                    if (hasBossTarget)
                    {
                        if (movingCharge)
                        {
                            score += Math.Min(Point2.Distance(dashEnd, input.Target.Position), 9.0) * 4.5;
                        }
                        else
                        {
                            var toEnd = (dashEnd - input.Target.Position).Normalized();
                            if (toEnd.LengthSq() > 0.01)
                                score -= Point2.Dot(bossFwd, toEnd) * 4.5;
                        }
                    }
                    if (fallbackDir.LengthSq() > 0.01)
                        score += Point2.Dot(d, fallbackDir.Normalized()) * 8.0;

                    if (score > bestScore)
                    {
                        bestScore = score;
                        bestDashDir = d;
                        bestImmClr = endImmClr;
                    }
                }
                if (bestDashDir.LengthSq() > 0.01)
                {
                    chosenImmediateClr = bestImmClr;
                    return bestDashDir;
                }
            }
            chosenImmediateClr = double.NegativeInfinity;
            return fallbackDir;
        }
    }
}
