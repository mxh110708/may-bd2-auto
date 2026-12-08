using System.Security.Cryptography;
using System.Text;
using Dustweave.Compatibility;
using Dustweave.TerritoryDefense;

namespace MayBD2Sidecar.Tests;

public sealed class TerritoryDefenseBossRoomTests
{
    [Fact]
    public void V29CompilerPackagesBossRoomBindings()
    {
        var compiler = typeof(TerritoryDefenseCompiler);
        var fingerprint = $"territory-defense-public-v29|{compiler.Module.ModuleVersionId}";
        Assert.Equal(Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(fingerprint))),
            TerritoryDefenseCompiler.Fingerprint);

        using var nativeSource = compiler.Assembly.GetManifestResourceStream("TerritoryDefense.Native.cs")!;
        using var runtimeSource = compiler.Assembly.GetManifestResourceStream("TerritoryDefense.Runtime.cs")!;
        using var nativeReader = new StreamReader(nativeSource);
        using var runtimeReader = new StreamReader(runtimeSource);
        string native = nativeReader.ReadToEnd();
        string runtime = runtimeReader.ReadToEnd();
        Assert.Contains("typeof(LifeActionMapAddOn).GetField(\"_bossRoom\"", native);
        Assert.Contains("typeof(LifeActionBossRoom).GetField(\"_onEnterCollider\"", native);
        Assert.Contains("bossRoomObj.IsOverlapping(", runtime);
    }

    [Fact]
    public void StageThreeTwoFieldTargetsExcludeBossRoomMobsAndDrops()
    {
        var outside = new Point2(5, 15);
        var inside = new Point2(15, 15);
        var enemies = new[]
        {
            new EnemySnapshot { Id = 1, SpawnIndex = 101, Position = outside, Hp = 5000 },
            new EnemySnapshot { Id = 2, SpawnIndex = 601, Position = outside, Hp = 5000, HasLegendaryDrop = true,
                InBossRoom = BossRoomGuard.IsEntityInBossRoom(TriggerDistance(outside), TriggerDistance(inside)) },
            new EnemySnapshot { Id = 3, SpawnIndex = 602, Position = inside, Hp = 5000,
                InBossRoom = BossRoomGuard.IsEntityInBossRoom(TriggerDistance(inside), TriggerDistance(outside)) },
            new EnemySnapshot { Id = 4, Position = inside, Hp = 340000, IsBoss = true }
        };
        var drops = new[]
        {
            new LootSnapshot { Id = 10, Position = inside, Grade = 3,
                InBossRoom = BossRoomGuard.IsLootInBossRoom(TriggerDistance(inside)) },
            new LootSnapshot { Id = 11, Position = outside,
                InBossRoom = BossRoomGuard.IsLootInBossRoom(TriggerDistance(outside)) }
        };

        Assert.False(BossRoomGuard.IsEntityInBossRoom(TriggerDistance(outside), TriggerDistance(outside)));
        Assert.Equal(1, Assert.Single(CampPlanner.GroupFieldCamps(enemies)).CampId);
        Assert.Equal(11, CampPlanner.ChooseNearestLoot(new Point2(9, 15), drops)?.Id);
    }

    [Fact]
    public void StageThreeTwoFieldMovementBlocksCrossingsAndAllowsEscape()
    {
        Assert.True(BossRoomGuard.PathEntersBossRoom([new(5, 15), new(30, 15)], TriggerDistance));
        Assert.False(BossRoomGuard.PathEntersBossRoom([new(5, 15), new(5, 5), new(30, 5)], TriggerDistance));
        Assert.False(BossRoomGuard.PathEntersBossRoom([new(9.4, 15), new(5, 15)], TriggerDistance));

        Assert.InRange(BossRoomGuard.RayClearance(new(7.5, 15), new(1, 0), 6, TriggerDistance), 1.25, 1.65);
        Assert.Equal(6, BossRoomGuard.RayClearance(new(9.4, 15), new(-1, 0), 6, TriggerDistance));

        var walk = new Point2(1, 0);
        bool dash = true;
        int skill = 2;
        BossRoomGuard.GuardExecution(new(8.8, 15), ref walk, ref dash, ref skill, 101, new(9.6, 15), 3, TriggerDistance);

        Assert.False(dash);
        Assert.Equal(0, skill);
        Assert.InRange(walk.X, -1, 0.2);
    }

    private static double TriggerDistance(Point2 point)
    {
        double dx = Math.Max(0, Math.Max(10 - point.X, point.X - 25));
        double dz = Math.Max(0, Math.Max(10 - point.Z, point.Z - 25));
        return Math.Sqrt(dx * dx + dz * dz);
    }
}
