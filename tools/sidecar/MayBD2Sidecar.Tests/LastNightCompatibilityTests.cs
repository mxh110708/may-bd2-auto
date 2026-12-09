using System.Diagnostics;
using System.Text.Json;
using Dustweave;
using Dustweave.LastNight.Native;

namespace MayBD2Sidecar.Tests;

public sealed class LastNightCompatibilityTests
{
    [Fact]
    public void ExistingSettingsDoNotWriteExclusiveMainOptionsWithoutOptIn()
    {
        var settings = JsonSerializer.Deserialize<LastNightSettingsDto>("""{"minutes":9}""");
        Assert.NotNull(settings);
        Assert.False(settings.Normalize().ApplyMainOptions);
        var optedIn = JsonSerializer.Deserialize<LastNightSettingsDto>("""{"applyMainOptions":true}""");
        Assert.True(optedIn!.Normalize().ApplyMainOptions);
    }

    [Theory]
    [InlineData(false, 2)]
    [InlineData(true, 1)]
    public async Task NetworkBusyRetriesOnlyWhenNoCommandCouldHaveBeenDispatched(bool dispatched, int expected)
    {
        int reads = 0, sends = 0, delays = 0;
        Task<long> Run() => SidecarLastNightSession.DispatchWhenIdleAsync(
            () => Task.FromResult(new LastNightNativeView { Revision = ++reads }),
            () =>
            {
                if (++sends == 1)
                    throw new DailyStepException("rejected", "游戏网络繁忙", dispatched)
                    {
                        RejectionCode = "lastnight.network_busy"
                    };
                return Task.CompletedTask;
            },
            _ => { delays++; return Task.CompletedTask; }, CancellationToken.None);

        if (dispatched)
            await Assert.ThrowsAsync<DailyStepException>(Run);
        else
            Assert.Equal(2, await Run());
        Assert.Equal(expected, reads);
        Assert.Equal(expected, sends);
        Assert.Equal(expected - 1, delays);
    }

    [Fact]
    public void PluginProbeKeepsLiveBindingCacheReadOnlyAndIsolatesItsWrites()
    {
        var start = new ProcessStartInfo();
        var root = Path.GetFullPath("probe-root");
        DailyPluginProbe.ConfigureProbeEnvironment(start, root, null, includeReadOnlyBindingCache: true);
        Assert.Equal(Path.Combine(root, "extensions", "check-cache"), start.Environment["BD2_DAILY_DATA_ROOT"]);
        Assert.Equal(DailyCacheStorage.Area(root, "live/binding-cache"),
            start.Environment[DailyPluginProbe.BindingCacheReadOnlyVariable]);
        DailyPluginProbe.ConfigureProbeEnvironment(start, root, null, includeReadOnlyBindingCache: false);
        Assert.False(start.Environment.ContainsKey(DailyPluginProbe.BindingCacheReadOnlyVariable));
    }
}
