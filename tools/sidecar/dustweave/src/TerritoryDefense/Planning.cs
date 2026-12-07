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
        /// Returns true when a stationary single-hit ActiveRange (RangeHitPeriod &lt;= 0) has already executed its
        /// sole frame-0 hit check (hitCount &gt; 0) and is now a harmless lingering visual/timer object.
        /// Moving charges (MoveSpeed &gt; 0 with MoveX/MoveZ) continue sweeping and are never skipped here.
        /// </summary>
        public static bool IsSpentStationaryActiveRange(int hitCount, double rangeHitPeriod, double moveSpeed, double moveX, double moveZ, double actualDuration, double speedMult)
        {
            bool isMoving = moveSpeed > 0.1 && (moveX * moveX + moveZ * moveZ) > 0.01;
            if (isMoving) return false;
            if (rangeHitPeriod <= 0.0)
                return hitCount > 0;
            double spd = Math.Max(0.25, speedMult);
            double nextHitAt = hitCount * (rangeHitPeriod / spd);
            return nextHitAt > actualDuration + 1e-5;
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
            for (int i = 1; i <= 32; i++)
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
            exitSeconds = 9.9;
            return 1000.0 + exposure;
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

    public static class CampPlanner
    {
        public static List<CampCluster> GroupFieldCamps(IList<EnemySnapshot> enemies)
        {
            var byZone = new Dictionary<int, CampCluster>();
            if (enemies == null) return new List<CampCluster>();
            for (int i = 0; i < enemies.Count; i++)
            {
                var e = enemies[i];
                if (e == null || e.IsBoss || e.Hp <= 0) continue;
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
                if (l == null || l.AutoCollect || l.InFlight) continue;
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
            bool chasingAura = input.TargetChasingAuraRadius > 0.1;
            bool chasingLunge = chasingAura && input.HasChasingAuraLunge;
            bool movingCharge = input.TargetMovingChargeActive && !chasingAura;
            double prepLead = input.MaxStamina > 0 && input.Stamina < input.MaxStamina * 0.65 ? 2.20 : 1.75;
            bool preppingChasingAura = !chasingAura && !movingCharge && input.UpcomingChasingAuraEta <= prepLead;
            double hpRatio = input.MaxHp > 0 ? (double)input.Hp / input.MaxHp : 1.0;
            bool aggressiveField = input.FieldClearFast && hpRatio >= 0.55 && !chasingAura && !movingCharge && (input.Target == null || !input.Target.IsBoss);
            double idealRange = isRanged ? (input.IsTornadoActive ? 2.10 : 3.55) : (aggressiveField ? 1.25 : 1.55);
            if (chasingAura) idealRange = Math.Max(idealRange, input.TargetChasingAuraRadius + 4.2);
            else if (movingCharge) idealRange = Math.Max(idealRange, 8.2);
            else if (preppingChasingAura) idealRange = Math.Max(idealRange, 8.0);
            double attackRange = isRanged ? (input.IsTornadoActive ? 2.65 : 3.95) : 2.05;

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
                        if (!passable(probe1)) continue;
                        if (!passable(probe2) && !insideDanger && !input.HasNavHint) continue;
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
                        double dEnd = Point2.Distance(end, en.Position);
                        double minGap = input.BossRushTransit && !en.IsBoss
                            ? 2.65
                            : (aggressiveField && !en.IsBoss
                                ? (isRanged && !input.IsTornadoActive ? 1.85 : 0.65)
                                : (isRanged && !input.IsTornadoActive ? 2.3 : 0.95));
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
                    double endDist = Point2.Distance(end, target.Position);

                    if (chasingLunge)
                    {
                        // Boss 5 53123 id=1 (0-damage 5m forward lunge) is imminent/in-flight:
                        // move OPPOSITE to the lunge endpoint (past Boss's flank into open arena behind Boss!)
                        // instead of backing along the lunge vector where Boss would land on top of us!
                        double endDistFromLunge = Point2.Distance(end, input.TargetChasingAuraLungeEnd);
                        score += endDistFromLunge * 14.0;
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
                        score -= rangeErr * 10.0;
                        // Prefer flanking/back of Boss to dodge frontal cones naturally
                        var toPlayer = (end - target.Position).Normalized();
                        double facingDot = Point2.Dot(target.Forward.Normalized(), toPlayer);
                        if (target.IsBoss && !chasingAura && !movingCharge && !preppingChasingAura) score -= facingDot * 4.5;
                        // Gentle consistent orbit so melee keeps moving & dodges target windups
                        var tangent = new Point2(-toPlayer.Z, toPlayer.X);
                        score += Point2.Dot(dir, tangent) * ((chasingAura || movingCharge || preppingChasingAura) ? 5.2 : 2.2);
                        // While kiting or prepping for chasing whirlwind aura / zigzag charge, prefer open NavMesh lanes & arena center so we never back into corners
                        if ((chasingAura || preppingChasingAura || movingCharge) && !double.IsPositiveInfinity(clearDist))
                            score += Math.Min(clearDist, 4.5) * (chasingAura ? 3.8 : 4.5);
                        if ((chasingAura || preppingChasingAura || movingCharge) && input.HasArenaCenter)
                        {
                            double curCenterDist = Point2.Distance(input.PlayerPos, input.ArenaCenter);
                            if (curCenterDist > 5.0)
                            {
                                double endCenterDist = Point2.Distance(end, input.ArenaCenter);
                                score += (curCenterDist - endCenterDist) * (curCenterDist > 6.5 ? 5.5 : 3.4);
                            }
                        }
                    }

                    // Anti-leash pull-in: while actively fighting an aggroed field mob (<= 6.0m), never drag it past PatrolRange - 3.5m
                    if (!target.IsBoss && curDist <= 6.0 && target.PatrolRange > 3.0)
                    {
                        double mobDrift = Point2.Distance(target.Position, target.SpawnPosition);
                        if (mobDrift > target.PatrolRange - 3.5)
                        {
                            double playerToSpawnBefore = Point2.Distance(input.PlayerPos, target.SpawnPosition);
                            double playerToSpawnAfter = Point2.Distance(end, target.SpawnPosition);
                            score += (playerToSpawnBefore - playerToSpawnAfter) * 18.0;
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
            bool canDash = !input.IsDashing && !input.DashBlocked && input.Stamina >= input.DashCost;
            bool imminentTargetHit = input.IncomingTargetHitEta <= 0.23 && input.IncomingTargetHitEta >= -0.04;
            bool worthIframeTarget = imminentTargetHit && (input.IncomingTargetHitFromBoss || input.BossRushTransit || (!aggressiveField && input.Stamina >= input.DashCost + 50));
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
                    bool walkFails = bestExitSeconds > Math.Max(0.02, soonestInsideEta - 0.10);
                    bool deepImminent = soonestInsideEta <= 0.20 && minClearance < -0.10;
                    bool lockedCancel = input.IsCastingLockedSkill && soonestInsideEta <= 0.45;
                    if (!chasingAura && (walkFails || deepImminent || lockedCancel))
                    {
                        result.UseDash = true;
                        result.Reason = "dash-dodge";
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
                else if (aggressiveField && !input.DisableSprintDash && bestDir.LengthSq() > 0.25 && !hasHeavyInsideHazard)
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
                else if (!aggressiveField && input.NearbyEnemies != null)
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
                bool holdForAura = (chasingAura && distToTarget < input.TargetChasingAuraRadius + 2.2)
                    || movingCharge
                    || input.UpcomingChasingAuraEta <= 0.85;
                bool holdForTargetHit = input.IncomingTargetHitEta <= 0.60 && (input.IncomingTargetHitFromBoss || (!aggressiveField && canDash));
                bool safeToLockMove = aggressiveField
                    ? !hasHeavyInsideHazard
                    : (!insideDanger && !holdForAura && soonestThreatEta > 0.65 && !holdForTargetHit);
                if (isRanged)
                {
                    // Char 102: Skill3 (Tornado 3.0m) is movable + Super Armor! Cast at <= 3.0m anytime safe.
                    if (input.Skill3Ready && distToTarget <= 3.0 && (!insideDanger || aggressiveField))
                        result.CastSkillSlot = 3;
                    else if (safeToLockMove && input.Skill2Ready && distToTarget <= 4.7)
                        result.CastSkillSlot = 2;
                    else if (safeToLockMove && input.Skill1Ready && distToTarget <= 4.7)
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
    }
}
