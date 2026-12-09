namespace Dustweave.LastNight;

/// <summary>Account-scoped preference, independent of replaceable search runs.</summary>
public sealed record LastNightSearchSettings(int Minutes = 5)
{
    public int Threads { get; init; }
    public LastNightComputeIntensity Intensity { get; init; } = LastNightComputeIntensity.Balanced;
    public bool ApplyExclusiveMainOptions { get; init; } = true;
    public LastNightExecutionOptions Execution => new(Threads,Intensity);
    public const int MaximumMinutes = 1440;
    public bool IsValid => Minutes is >= 1 and <= MaximumMinutes && Execution.IsValid;
    static string FilePath(string directory) => Path.Combine(directory, "search-settings.json");

    public static LastNightSearchSettings Read(string directory)
    {
        var value = DailyJson.TryRead<LastNightSearchSettings>(FilePath(directory));
        return value is { IsValid: true } ? value : new();
    }

    // Preferences must never prevent calculation or replace a search checkpoint.
    public bool TrySave(string directory)
    {
        if (!IsValid) return false;
        try
        {
            DailyJson.Write(FilePath(directory), this);
            return DailyJson.TryRead<LastNightSearchSettings>(FilePath(directory)) == this;
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }
}
