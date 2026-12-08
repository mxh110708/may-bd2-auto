using System.Diagnostics;

namespace MayBD2Sidecar;

public abstract class LiveToolController<TStatus>(TStatus initialStatus) where TStatus : class
{
    private readonly object gate = new();
    private readonly object transport = new();
    private CancellationTokenSource? session;
    private Task operation = Task.CompletedTask;
    private Task poller = Task.CompletedTask;
    private Task stopping = Task.CompletedTask;
    private (int Pid, long StartTicks)? game;
    private long lastSnapshot;
    private volatile bool active;
    private volatile TStatus status = initialStatus;

    public TStatus Status => status;
    public bool Running => active;
    public event Action<TStatus>? Changed;

    public Task ConnectAsync() => Begin(start: false);
    public Task StartAsync() => Begin(start: true);
    public void Stop() => _ = StopAsync();

    public Task StopAsync()
    {
        lock (gate)
            return StopSession("已停止", "");
    }

    protected abstract Process FindGame();
    protected abstract string Connect(CancellationToken token);
    protected abstract void Start(int pid, long startTicks, CancellationToken token);
    protected abstract void RequestStop();
    protected abstract void CloseLink();
    protected abstract bool LinkEnabled { get; }
    protected abstract string LinkError { get; }
    protected abstract TStatus? ReadSnapshot(int pid, bool running);
    protected abstract TStatus WithConnection(TStatus current, bool connected, bool running, bool busy,
        string reason, string error);
    protected object OperationGate => gate;
    protected virtual void CheckAdmission() { }

    private Task Begin(bool start)
    {
        lock (gate)
        {
            CheckAdmission();
            if (!operation.IsCompleted || !stopping.IsCompleted || active)
                throw new InvalidOperationException("操作正在进行，请先停止当前功能。");

            session ??= new();
            var token = session.Token;
            active = true;
            operation = Task.Run(() => ConnectOrStart(start, token));
            Publish(WithConnection(Status, game.HasValue, false, true,
                start ? "正在启动…" : "正在连接游戏…", ""));
            return operation;
        }
    }

    private void ConnectOrStart(bool start, CancellationToken token)
    {
        string message = "已连接游戏";
        try
        {
            lock (transport)
            {
                token.ThrowIfCancellationRequested();
                var current = FindIdentity();
                if (game != current)
                {
                    CloseLink();
                    lock (gate)
                        game = null;
                    message = Connect(token);
                    token.ThrowIfCancellationRequested();
                    if (FindIdentity() != current)
                        throw new InvalidOperationException("游戏进程已变化，请重新连接。");
                    lock (gate)
                        game = current;
                    lastSnapshot = Stopwatch.GetTimestamp();
                }

                token.ThrowIfCancellationRequested();
                if (start)
                    Start(current.Pid, current.StartTicks, token);
            }

            lock (gate)
            {
                if (token.IsCancellationRequested)
                    return;
                if (poller.IsCompleted)
                    poller = PollAsync(token);
                active = start;
                Publish(WithConnection(Status, true, start, start, start ? "已启动" : message, ""));
            }
        }
        catch (Exception error)
        {
            lock (gate)
            {
                if (!token.IsCancellationRequested)
                    StopSession("操作失败", error.Message);
            }
        }
    }

    private (int Pid, long StartTicks) FindIdentity()
    {
        using var process = FindGame();
        return (process.Id, process.StartTime.ToUniversalTime().Ticks);
    }

    private async Task PollAsync(CancellationToken token)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromMilliseconds(500));
        try
        {
            while (await timer.WaitForNextTickAsync(token))
            {
                lock (transport)
                {
                    if (token.IsCancellationRequested || game is not { } current)
                        return;
                    bool running = LinkEnabled;
                    string error = LinkError;
                    var snapshot = ReadSnapshot(current.Pid, running);
                    lock (gate)
                    {
                        if (token.IsCancellationRequested || !operation.IsCompleted)
                            continue;
                        if (snapshot is null && Stopwatch.GetElapsedTime(lastSnapshot) >= TimeSpan.FromSeconds(4))
                        {
                            StopSession("游戏连接已断开", error);
                            return;
                        }
                        if (!running && active)
                        {
                            StopSession("游戏控制已停止", error);
                            return;
                        }
                        if (snapshot is null)
                            continue;
                        lastSnapshot = Stopwatch.GetTimestamp();
                        Publish(snapshot);
                    }
                }
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
        catch (Exception error)
        {
            lock (gate)
            {
                if (!token.IsCancellationRequested)
                    StopSession("游戏连接已断开", error.Message);
            }
        }
    }

    // The cleanup task can also be requested from within the operation or poller.
    // It waits for both before closing the link and allowing another operation.
    private Task StopSession(string reason, string error)
    {
        if (session is null || !stopping.IsCompleted)
            return stopping;

        var current = session;
        current.Cancel();
        RequestStop();
        var pendingOperation = operation;
        var pendingPoll = poller;
        active = true;
        stopping = Task.Run(async () =>
        {
            try
            {
                await Task.WhenAll(pendingOperation, pendingPoll);
            }
            finally
            {
                try
                {
                    CloseLink();
                }
                catch (Exception closeError)
                {
                    if (error.Length == 0)
                        error = closeError.Message;
                }
                finally
                {
                    lock (gate)
                    {
                        current.Dispose();
                        session = null;
                        game = null;
                        active = false;
                        Publish(WithConnection(Status, false, false, false, reason, error));
                    }
                }
            }
        });
        return stopping;
    }

    private void Publish(TStatus value)
    {
        status = value;
        Changed?.Invoke(value);
    }
}
