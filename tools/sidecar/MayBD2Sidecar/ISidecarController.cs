namespace MayBD2Sidecar;

public interface ISidecarController<TSettings, TStatus>
{
    TSettings Settings { get; }
    TStatus Status { get; }
    bool Running { get; }
    event Action<TStatus>? Changed;
    void Configure(TSettings settings);
    Task StopAsync();
}

public sealed record ToolOptionDto(int Id, string Name, bool Unlocked);
