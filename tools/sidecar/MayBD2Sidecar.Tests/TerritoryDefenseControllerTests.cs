using System.Text.Json.Nodes;
using System.Text;
using Dustweave;

namespace MayBD2Sidecar.Tests;

public sealed class TerritoryDefenseControllerTests
{
    [Theory]
    [InlineData("Progression", 0)]
    [InlineData("BossRush", 101)]
    [InlineData("FullClear", 102)]
    [InlineData("FieldFarm", 101)]
    [InlineData("Boss5Farm", 102)]
    public void NormalizePreservesSupportedModesAndCharacters(string mode, int characterId)
    {
        var settings = new TerritoryDefenseSettingsDto { Mode = mode, CharacterId = characterId };

        Assert.Equal(settings, settings.Normalize());
    }

    [Fact]
    public async Task SettingsLoadBothCasingsAndPersistNormalizedValues()
    {
        var root = Directory.CreateTempSubdirectory("MayBD2SidecarTests-");
        try
        {
            var defaults = new TerritoryDefenseController(root.FullName);
            Assert.Equal(new TerritoryDefenseSettingsDto(), defaults.Settings);
            string directory = root.CreateSubdirectory(Path.Combine("tools", "territorydefense")).FullName;
            string path = Path.Combine(directory, "settings.json");
            await File.WriteAllTextAsync(path, """
                {"mode":"unknown","StageId":-4,"characterId":103,"MaxRounds":-1,
                 "lootingType":-8,"ProgressionFieldClear":-1,"excessAction":-1}
                """);
            var controller = new TerritoryDefenseController(root.FullName);
            Assert.Equal(new TerritoryDefenseSettingsDto(), controller.Settings);

            controller.Configure(new()
            {
                Mode = "FullClear", StageId = 70, CharacterId = 102, MaxRounds = 2000, LootingType = 8,
                FieldTreasureHunt = true, ProgressionFieldClear = 7, AutoDismantle = true, ExcessAction = 3,
                DismantleGrade1 = false, DismantleGrade2 = true
            });

            var expected = new TerritoryDefenseSettingsDto
            {
                Mode = "FullClear", StageId = 15, CharacterId = 102, MaxRounds = 1000, LootingType = 2,
                FieldTreasureHunt = true, ProgressionFieldClear = 2, AutoDismantle = true, ExcessAction = 1,
                DismantleGrade1 = false, DismantleGrade2 = true
            };
            Assert.Equal(expected, controller.Settings);
            Assert.Equal(expected, new TerritoryDefenseController(root.FullName).Settings);
            Assert.Equal(path, Assert.Single(Directory.GetFiles(directory)));
        }
        finally
        {
            root.Delete(recursive: true);
        }
    }

    [Fact]
    public void StartValidationRequiresAtLeastOneGradeWhenDismantling()
    {
        var settings = new TerritoryDefenseSettingsDto { AutoDismantle = true, DismantleGrade1 = false };

        Assert.Throws<InvalidOperationException>(settings.ValidateStart);
        (settings with { DismantleGrade1 = true }).ValidateStart();
        (settings with { DismantleGrade2 = true }).ValidateStart();
        (settings with { AutoDismantle = false }).ValidateStart();
    }

    [Theory]
    [InlineData(false, false, "battle")]
    [InlineData(false, false, "restarting-stage")]
    [InlineData(true, false, "complete")]
    [InlineData(false, true, "runtime-error")]
    public void ParsesBattleAndTerminalSnapshots(bool finished, bool faulted, string reason)
    {
        bool running = !finished && !faulted;
        var state = JsonNode.Parse("""
            {
              "EntryState":"bag-full","Detail":"sample detail","CanStart":false,
              "AllStagesCleared":true,"CompletedRounds":4,"DismantleCount":5,"SessionCrystals":3000000000,
              "ArtifactCount":14,"SlotCap":520,"HighestUnlockedStage":9,
              "Hp":80,"MaxHp":100,"BossHp":400,"BossMaxHp":800,
              "Stages":[{"Id":8,"Mode":1,"Stage":3,"Label":"ignored","Unlocked":true,"Cleared":false},
                        {"Id":9,"Mode":2,"Stage":3,"Unlocked":true,"Cleared":true}],
              "TreasureProgress":{"Status":"collecting","NextStageId":8,"CurrentSlotHave":2,"CurrentSlotTotal":5,
                                  "TotalOwnedUnlocked":8,"TotalExpectedUnlocked":12,"TotalOwnedAll":9,"TotalExpectedAll":18}
            }
            """)!.AsObject();
        state["Running"] = running;
        state["InBattle"] = running;
        state["Finished"] = finished;
        state["Faulted"] = faulted;
        state["Reason"] = reason;

        var status = TerritoryDefenseController.ParseSnapshot(state);

        Assert.True(status.Connected);
        Assert.Equal(running, status.Running);
        Assert.Equal(running, status.Busy);
        Assert.Equal(running, status.InBattle);
        Assert.False(status.CanStart);
        Assert.True(status.AllStagesCleared);
        Assert.Equal(finished, status.Finished);
        Assert.Equal(faulted, status.Faulted);
        Assert.Equal(reason, status.Reason);
        Assert.Equal("bag-full", status.EntryState);
        Assert.Equal("sample detail", status.Detail);
        Assert.Equal(faulted ? status.Detail : "", status.Error);
        Assert.Equal((4, 5, 3000000000L, 14, 520, 9), (status.CompletedRounds, status.DismantleCount,
            status.SessionCrystals, status.ArtifactCount, status.SlotCap, status.HighestUnlockedStage));
        Assert.Equal((80, 100, 400, 800), (status.Hp, status.MaxHp, status.BossHp, status.BossMaxHp));
        Assert.Equal([new(8, 1, 3, true, false), new(9, 2, 3, true, true)], status.Stages);
        Assert.Equal(new TerritoryDefenseTreasureDto("collecting", 8, 2, 5, 8, 12, 9, 18), status.TreasureProgress);
    }

    [Fact]
    public void ParsesSnapshotWithMissingOptionalProgress()
    {
        var status = TerritoryDefenseController.ParseSnapshot(new JsonObject { ["CanStart"] = true });

        Assert.True(status.CanStart);
        Assert.Equal(500, status.SlotCap);
        Assert.Equal(1, status.HighestUnlockedStage);
        Assert.Empty(status.Stages);
        Assert.Null(status.TreasureProgress);
    }

    [Theory]
    [InlineData("Boss5Farm")]
    [InlineData("BossRush")]
    [InlineData("FullClear")]
    [InlineData("FieldFarm")]
    public void NewModeStartsAfterAllStagesClearedAndIgnoresOldSnapshots(string mode)
    {
        var root = Directory.CreateTempSubdirectory("MayBD2SidecarTests-");
        try
        {
            var clock = DateTimeOffset.UtcNow;
            var control = new JsonObject();
            var state = new JsonObject { ["At"] = clock.ToString("O"), ["AllStagesCleared"] = true };
            var client = new TerritoryDefenseClient(root.FullName, _ => Encoding.UTF8.GetBytes(state.ToJsonString()),
                (_, data) => control = JsonNode.Parse(data)!.AsObject(), () => clock);
            var controller = new TerritoryDefenseController(root.FullName);
            TerritoryDefenseController.SyncSettings(client, controller.Settings);
            client.Start();
            state["RunId"] = control["RunId"]!.GetValue<string>();
            state["Reason"] = "progression-complete";
            state["Finished"] = true;
            Assert.True(TerritoryDefenseController.ParseSnapshot(client.Poll()!).Finished);
            Assert.False(client.Enabled);

            controller.Configure(new() { Mode = mode, MaxRounds = 4, CharacterId = 102 });
            TerritoryDefenseController.SyncSettings(client, controller.Settings);
            client.Start();
            string newRun = control["RunId"]!.GetValue<string>();
            Assert.NotEqual(state["RunId"]!.GetValue<string>(), newRun);
            Assert.Equal(mode, control["Mode"]!.GetValue<string>());
            Assert.Equal(4, control["MaxRounds"]!.GetValue<int>());
            Assert.Throws<DailyObservationPendingException>(() => client.Poll());
            Assert.True(client.Enabled);
            state["Finished"] = false;
            Assert.Throws<DailyObservationPendingException>(() => client.Poll());

            state["RunId"] = newRun;
            state["Reason"] = "starting";
            state["Running"] = true;
            var snapshot = TerritoryDefenseController.ParseSnapshot(client.Poll()!);
            Assert.True(snapshot.AllStagesCleared);
            Assert.True(snapshot.Running);
            Assert.False(snapshot.Finished);
            Assert.Equal("starting", snapshot.Reason);
        }
        finally
        {
            root.Delete(recursive: true);
        }
    }
}
