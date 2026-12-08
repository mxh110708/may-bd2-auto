using System.Text.Json;
using System.Text.Json.Nodes;
using Dustweave.LastNight;

namespace MayBD2Sidecar.Tests;

public sealed class LastNightNativeOptimizerTests
{
    [Fact]
    public async Task NativeSettlementScoresSurviveBatchedSearchAndCheckpointReopen()
    {
        var root = Directory.CreateTempSubdirectory("MayBD2SidecarTests-");
        try
        {
            string dll = LastNightNativeLibrary.Ensure(root.FullName);
            var capture = CreateCapture();
            var (inputs, plan, _, _) = capture.State;
            using (var deterministic = new LastNightSettlementEvaluator(capture, dll))
            {
                var result = deterministic.Settle(inputs, plan, 0, default);
                Assert.Equal(315m, result.MeanDamage);
                Assert.Equal(1, result.KernelRuns);
                Assert.Equal(result.MinimumDamage, result.MaximumDamage);
            }

            capture.Tables["CharTable"]![0]!["criticalChanceValue"] = 0.29;
            capture.Tables["CharTable"]![1]!["criticalChanceValue"] = 0.37;
            capture.Tables["CharTable"]![2]!["physicalDefenseValue"] = 0.20005;
            capture.Tables["SkillTable"]![1]!["repeatCount"] = 3;
            capture.Tables["SkillTable"]![2]!["repeatCount"] = 5;
            using var serial = new LastNightSettlementEvaluator(capture, dll);
            var first = serial.Settle(inputs, plan, 0.3725, default);
            Assert.Equal(128, first.KernelRuns);
            Assert.True(first.MinimumDamage < first.MaximumDamage);
            var diagnostics = JsonSerializer.SerializeToElement(serial.Diagnostics);
            Assert.Equal(0, diagnostics.GetProperty("ScenarioBuilds").GetInt64());

            using var parallel = new LastNightSettlementEvaluator(capture, dll)
            {
                Execution = new(4, LastNightComputeIntensity.Full)
            };
            var replay = parallel.Settle(inputs, plan, 0.3725, default);
            Assert.Equal(first.MinimumDamage, replay.MinimumDamage);
            Assert.Equal(first.MaximumDamage, replay.MaximumDamage);
            Assert.Equal(first.TotalDamage, replay.TotalDamage);
            Assert.Equal(first.Actors, replay.Actors);

            string fullPath = Path.Combine(root.FullName, "full.json");
            string splitPath = Path.Combine(root.FullName, "split.json");
            var full = new LastNightFrontlineSearch(fullPath);
            var split = new LastNightFrontlineSearch(splitPath);
            var seed = full.Prepare(inputs, plan, serial);
            split.Prepare(inputs, plan, parallel);

            var expected = await full.ContinueAsync(inputs, serial, 12);
            var beforeReopen = await split.ContinueAsync(inputs, parallel, 5);
            var resumed = await new LastNightFrontlineSearch(splitPath).ContinueAsync(inputs, parallel, 7);

            Assert.True(beforeReopen.Evaluations > seed.Evaluations);
            Assert.True(resumed.Evaluations > beforeReopen.Evaluations);
            Assert.Equal(expected.Evaluations, resumed.Evaluations);
            Assert.Equal(expected.Visited, resumed.Visited);
            Assert.Equal(expected.Best.Plan.Fingerprint, resumed.Best.Plan.Fingerprint);
            Assert.Equal(serial.Evaluate(inputs, resumed.Best.Plan, default), resumed.Best.Damage);
            Assert.True(resumed.Best.Damage > seed.Best.Damage);
        }
        finally
        {
            root.Delete(recursive: true);
        }
    }

    private static LastNightCapturedAccount CreateCapture()
    {
        var tables = JsonNode.Parse("""
            {
              "BattleDefaultTable":[{"id":0,"AtkMax":100000,"AtkMin":0,"DefMin":0,"DefMax":0.9,"CriMin":0,"CriMax":1,
                "CriDMin":0,"CriDMax":100,"CriRatio":6,"minAttackDamage":1,"chainDamageValue":0.1}],
              "CharTable":[
                {"id":10,"type":0,"uniqueCharId":1,"element":2,"charGrowthId":1,"healthValue":10000,
                 "physicalPowerValue":100,"criticalDamageRateValue":1},
                {"id":20,"type":0,"uniqueCharId":2,"element":3,"charGrowthId":1,"healthValue":10000,
                 "physicalPowerValue":100,"criticalDamageRateValue":1},
                {"id":90,"type":2,"uniqueCharId":9,"element":5,"charGrowthId":1,"healthValue":10000000,"physicalPowerValue":80}],
              "CharGrowthTable":[{"id":1,"charLevelGroupId":50}],
              "CharLevelTable":[{"groupId":50,"id":100},{"groupId":50,"id":1}],
              "CostumeTable":[{"id":1001,"skillGroupId":1001},{"id":1002,"skillGroupId":1002},
                {"id":2001,"skillGroupId":2001},{"id":9000,"skillGroupId":9000}],
              "SkillTable":[
                {"groupId":1001,"id":0,"repeatCount":1,"attackRange":1,"attackRangeCount":1,"buffId":[1]},
                {"groupId":1002,"id":0,"repeatCount":1,"attackRange":1,"attackRangeCount":1,"buffId":[2]},
                {"groupId":2001,"id":0,"repeatCount":1,"attackRange":1,"attackRangeCount":1,"buffId":[2]},
                {"groupId":9000,"id":0,"buffId":[]}],
              "BuffTable":[
                {"id":200,"classType":"Pressure","buffValue":0.5,"buffCountType":2},
                {"id":1,"classType":"StatBuff","statType":3,"buffApplyType":3,"buffTurn":4,
                 "buffValue":1,"overLapCount":1,"overLapMax":1},
                {"id":2,"classType":"DotDamage","statType":3,"buffValue":1,"overLapCount":1,"overLapMax":1}],
              "LastNightBattleDeckTable":[{"id":1,"charId":[90],"costumeId":[9000],"costumeId2":[0],
                "level":[1],"sequence":[1],"position":[0],"battleFieldBuff":[],"healthRate":1,"damageRate":1}],
              "EquipmentOptionTable":[{"groupId":2,"id":3,"defaultValue":10}],
              "TotalWarDefaultTable":[{"id":0,"totalWarStartBuffId":200}],
              "CostumeNodeGroupTable":[],"CostumeNodeTable":[],"CostumeBurstTable":[],
              "CharAwakeTable":[],"CharImprintTable":[],"CharAwakeGrowthTable":[],
              "BuffConditionTable":[],"BuffImmuneGroupTable":[],"BattleFieldBuffTable":[]
            }
            """)!.AsObject();
        var inventory = JsonNode.Parse("""
            {"worldBuff":{"pack":3005,"eventId":0},"accountStats":[],"components":[
              {"name":"characters","rows":[{"invenIndex":"101","id":10,"level":100},{"invenIndex":"202","id":20,"level":100}]},
              {"name":"costume","rows":[{"invenIndex":"11","id":1001},{"invenIndex":"12","id":1002},{"invenIndex":"21","id":2001}]},
              {"name":"awake","rows":[]},
              {"name":"equipment","rows":[{"invenIndex":"501","baseInfo":{"id":1,"level":0,"rank":[0,0,0],
                "mainOption":[],"subOption":[{"groupId":2,"id":3}]}}]}
            ]}
            """)!.AsObject();
        var inputs = new LastNightInputs("fixture-account", "fixture-player", "global", "rules", "inventory",
            [new(101, 0, 1001), new(202, 0, 2001)], [new(11, 101), new(12, 101), new(21, 202)],
            [new(501, 0, 0, [101])], 20, 10);
        var plan = new LastNightPlan([11, 12, 21],
            [new(101, 1001, [0, 0, 0, 0, 0]), new(202, 2001, [0, 0, 0, 0, 0])]);
        var configuration = LastNightConfigurationCodec.Encode(inputs, plan);
        return new(new(inputs, plan, true, false), new(configuration, configuration, [], []), inventory, tables);
    }
}
