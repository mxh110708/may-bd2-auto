using Dustweave.Soul;

namespace MayBD2Sidecar;

public interface ISoulController
{
    SoulSolverSettings Settings { get; }
    SoulStatus Status { get; }
    bool Running { get; }
    event Action<SoulStatus>? Changed;
    void Configure(SoulSolverSettings settings);
    Task StartAsync(bool resume);
    void Pause();
    Task StopAsync();
}

public sealed class SoulSessionController(string ipcRoot, string? settingsRoot = null) : ISoulController
{
    private readonly SoulSession session = new(ipcRoot, settingsRoot);

    public SoulSolverSettings Settings => session.Settings;
    public SoulStatus Status => session.Status;
    public bool Running => session.Running;

    public event Action<SoulStatus>? Changed
    {
        add => session.Changed += value;
        remove => session.Changed -= value;
    }

    public void Configure(SoulSolverSettings settings) => session.Configure(settings);
    public Task StartAsync(bool resume) => session.StartAsync(resume);
    public void Pause() => session.Pause();
    public Task StopAsync() => session.StopAsync();
}
