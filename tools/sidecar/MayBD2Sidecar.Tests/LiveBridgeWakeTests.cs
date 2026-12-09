extern alias liveUtility;

using Frame = liveUtility::BD2Daily.Live.Frame;
using LiveEntry = liveUtility::Dustweave.Connection.LiveEntry;

namespace MayBD2Sidecar.Tests;

public sealed class LiveBridgeWakeTests
{
    [Theory]
    [InlineData("current", 3, true)]
    [InlineData("previous", 1, false)]
    public async Task OnlyMatchingBridgesWaitForARefreshedFrame(string fingerprint, int expectedReads, bool ready)
    {
        long now = DateTime.UtcNow.Ticks;
        int reads = 0;
        var frame = await LiveEntry.WaitForReadyFrameAsync(fingerprint, "current",
            () => new Frame
            {
                ProcessId = 42,
                ProcessStartTicks = 7,
                AtUtcTicks = ++reads == 3 ? now : now - TimeSpan.FromMinutes(1).Ticks
            },
            () => true, () => now,
            (delay, _) => { now += TimeSpan.FromMilliseconds(delay).Ticks; return Task.CompletedTask; },
            42, 7, CancellationToken.None);

        Assert.Equal(expectedReads, reads);
        Assert.Equal(ready, LiveEntry.IsFreshFrame(frame, 42, 7, now));
    }
}
