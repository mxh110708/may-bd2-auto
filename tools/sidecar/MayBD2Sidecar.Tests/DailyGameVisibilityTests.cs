using Dustweave;

namespace MayBD2Sidecar.Tests;

public sealed class DailyGameVisibilityTests
{
    [Theory]
    [InlineData(4, true, false, true, 0, false)]
    [InlineData(9, true, false, true, 0, false)]
    [InlineData(4, true, true, true, 1, true)]
    [InlineData(9, true, true, true, 1, true)]
    [InlineData(4, false, false, true, 1, true)]
    [InlineData(4, false, false, false, 1, false)]
    public void OnlyShowsHiddenOrMinimizedWindows(int command, bool visible, bool minimized,
        bool showResult, int expectedCalls, bool expectedResult)
    {
        nint window = 42;
        int calls = 0;
        bool result = DailyGameVisibility.ShowIfNeeded(window, command, _ => visible, _ => minimized,
            (hwnd, requested) =>
            {
                Assert.Equal(window, hwnd);
                Assert.Equal(command, requested);
                calls++;
                return showResult;
            });

        Assert.Equal(expectedCalls, calls);
        Assert.Equal(expectedResult, result);
    }
}
