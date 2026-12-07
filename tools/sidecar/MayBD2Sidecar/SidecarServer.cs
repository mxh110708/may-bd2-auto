using System.Text.Json;
using Dustweave.Soul;

namespace MayBD2Sidecar;

public sealed class SidecarServer(
    TextReader input, TextWriter output, ISoulController soul, ILastNightController lastnight,
    IFishingController fishing, ITerritoryController territory, ITerritoryDefenseController territoryDefense,
    TimeSpan? shutdownTimeout = null)
{
    private readonly object outputLock = new();
    private readonly TimeSpan stopTimeout = shutdownTimeout ?? TimeSpan.FromSeconds(10);
    private bool eventsOpen = true;
    private SoulStatus? lastStatus;
    private Task? activeRun;
    private Task runObserver = Task.CompletedTask;
    private readonly Dictionary<string, Task> featureObservers = new(StringComparer.Ordinal);

    public async Task RunAsync()
    {
        lastStatus = soul.Status;
        Send(new
        {
            type = "ready",
            version = Program.Version,
            features = Program.Features,
            settings = soul.Settings,
            status = lastStatus,
            running = soul.Running,
            lastnight = FeatureState(lastnight),
            fishing = FeatureState(fishing),
            territory = FeatureState(territory),
            territorydefense = FeatureState(territoryDefense)
        });
        soul.Changed += PublishStatus;
        lastnight.Changed += PublishLastNight;
        fishing.Changed += PublishFishing;
        territory.Changed += PublishTerritory;
        territoryDefense.Changed += PublishTerritoryDefense;

        bool shutdown = false;
        string? shutdownId = null;
        try
        {
            while (await input.ReadLineAsync() is { } line)
            {
                string? id = null;
                try
                {
                    using var document = JsonDocument.Parse(line);
                    var command = document.RootElement;
                    if (command.ValueKind != JsonValueKind.Object)
                        throw new JsonException("The command must be a JSON object.");
                    if (command.TryGetProperty("id", out var idValue))
                        id = idValue.Deserialize<string>();
                    if (!command.TryGetProperty("cmd", out var cmdValue) ||
                        cmdValue.ValueKind != JsonValueKind.String)
                        throw new JsonException("The command must have a string cmd property.");

                    string cmd = cmdValue.GetString()!;
                    if (cmd == "shutdown")
                    {
                        shutdown = true;
                        shutdownId = id;
                        break;
                    }

                    await DispatchAsync(command, cmd, id);
                }
                catch (JsonException error)
                {
                    SendError(id, "invalid_command", error.Message);
                }
                catch (Exception error)
                {
                    SendError(id, "command_failed", error.Message);
                }
            }
        }
        finally
        {
            try
            {
                // StopAsync can do synchronous work before it returns a task.
                Task[] stops =
                [
                    Task.Run(StopControllerAsync),
                    Task.Run(() => StopFeatureAsync("末日配装", lastnight.StopAsync)),
                    Task.Run(() => StopFeatureAsync("自动钓鱼", fishing.StopAsync)),
                    Task.Run(() => StopFeatureAsync("领地助手", territory.StopAsync)),
                    Task.Run(() => StopFeatureAsync("领地保卫战", territoryDefense.StopAsync)),
                    runObserver
                ];
                await Task.WhenAll(stops.Concat(featureObservers.Values)).WaitAsync(stopTimeout);
            }
            catch (TimeoutException)
            {
                Log("warn", "等待工具停止超时。");
            }
            finally
            {
                soul.Changed -= PublishStatus;
                lastnight.Changed -= PublishLastNight;
                fishing.Changed -= PublishFishing;
                territory.Changed -= PublishTerritory;
                territoryDefense.Changed -= PublishTerritoryDefense;
                lock (outputLock)
                    eventsOpen = false;
            }
        }

        if (shutdown)
            Ack(shutdownId, "shutdown");
    }

    private async Task DispatchAsync(JsonElement command, string cmd, string? id)
    {
        switch (cmd)
        {
            case "ping":
                Send(new { type = "pong", id });
                break;
            case "soul.get_state":
                SendState(id);
                break;
            case "soul.configure":
                if (!command.TryGetProperty("workerLimit", out var limit) ||
                    limit.ValueKind != JsonValueKind.Number || !limit.TryGetInt32(out int workerLimit) ||
                    !command.TryGetProperty("chapterCandidates", out var candidates) ||
                    candidates.ValueKind != JsonValueKind.Array)
                    throw new JsonException("soul.configure requires an integer workerLimit and an integer array chapterCandidates.");
                var settings = new SoulSolverSettings
                {
                    WorkerLimit = workerLimit,
                    ChapterCandidates = candidates.Deserialize<int[]>()!
                };
                soul.Configure(settings.Normalize());
                SendState(id);
                break;
            case "soul.start":
                bool resume = command.TryGetProperty("resume", out var resumeValue) && resumeValue.Deserialize<bool>();
                if (soul.Running)
                {
                    SendError(id, "already_running", "魂之盘已在运行中");
                    break;
                }
                if (RejectIfAnotherFeatureIsActive("soul", id))
                    break;
                await runObserver;
                activeRun = soul.StartAsync(resume);
                Ack(id, cmd);
                runObserver = ObserveRunAsync(activeRun);
                break;
            case "soul.pause":
                soul.Pause();
                Ack(id, cmd);
                break;
            case "lastnight.get_state":
            case "lastnight.configure":
                ReplyWithState(command, cmd, id, "lastnight", lastnight);
                break;
            case "lastnight.read":
                BeginFeature("lastnight", cmd, id, lastnight.ReadAsync);
                break;
            case "lastnight.optimize":
                BeginFeature("lastnight", cmd, id, lastnight.OptimizeAsync);
                break;
            case "lastnight.save":
                BeginFeature("lastnight", cmd, id, lastnight.SaveAsync);
                break;
            case "lastnight.stop":
                lastnight.Stop();
                Ack(id, cmd);
                break;
            case "fishing.get_state":
            case "fishing.configure":
                ReplyWithState(command, cmd, id, "fishing", fishing);
                break;
            case "fishing.connect":
                BeginFeature("fishing", cmd, id, fishing.ConnectAsync);
                break;
            case "fishing.start":
                BeginFeature("fishing", cmd, id, fishing.StartAsync);
                break;
            case "fishing.stop":
                fishing.Stop();
                Ack(id, cmd);
                break;
            case "territory.get_state":
            case "territory.configure":
                ReplyWithState(command, cmd, id, "territory", territory);
                break;
            case "territory.connect":
                BeginFeature("territory", cmd, id, territory.ConnectAsync);
                break;
            case "territory.start":
                BeginFeature("territory", cmd, id, territory.StartAsync);
                break;
            case "territory.stop":
                territory.Stop();
                Ack(id, cmd);
                break;
            case "territorydefense.get_state":
            case "territorydefense.configure":
                ReplyWithState(command, cmd, id, "territorydefense", territoryDefense);
                break;
            case "territorydefense.connect":
                BeginFeature("territorydefense", cmd, id, territoryDefense.ConnectAsync);
                break;
            case "territorydefense.start":
                BeginFeature("territorydefense", cmd, id, territoryDefense.StartAsync);
                break;
            case "territorydefense.stop":
                territoryDefense.Stop();
                Ack(id, cmd);
                break;
            default:
                SendError(id, "invalid_command", $"Unknown command '{cmd}'.");
                break;
        }
    }

    private void ReplyWithState<TSettings, TStatus>(JsonElement command, string cmd, string? id, string feature,
        ISidecarController<TSettings, TStatus> controller) where TSettings : class
    {
        if (cmd.EndsWith(".configure", StringComparison.Ordinal))
        {
            var values = command.TryGetProperty("settings", out var settings) ? settings : command;
            if (values.ValueKind != JsonValueKind.Object)
                throw new JsonException("settings 必须是 JSON 对象。");
            controller.Configure(values.Deserialize<TSettings>(Program.JsonOptions)!);
        }
        Send(new { type = feature + ".state", id, settings = controller.Settings, status = controller.Status, running = controller.Running });
    }

    private static object FeatureState<TSettings, TStatus>(ISidecarController<TSettings, TStatus> controller) =>
        new { settings = controller.Settings, status = controller.Status, running = controller.Running };

    private void BeginFeature(string feature, string cmd, string? id, Func<Task> start)
    {
        if (RejectIfAnotherFeatureIsActive(feature, id))
            return;
        if (featureObservers.TryGetValue(feature, out var previous) && !previous.IsCompleted)
        {
            SendError(id, "already_running", $"「{FeatureLabel(feature)}」正在处理，请等待当前操作结束。");
            return;
        }

        var task = start();
        Ack(id, cmd);
        featureObservers[feature] = ObserveFeatureAsync(task, id);
    }

    private async Task ObserveFeatureAsync(Task task, string? id)
    {
        try { await task; }
        catch (OperationCanceledException) { }
        catch (Exception error)
        {
            lock (outputLock)
            {
                if (eventsOpen)
                    SendError(id, "command_failed", error.Message);
            }
        }
    }

    private bool RejectIfAnotherFeatureIsActive(string requested, string? id)
    {
        if (ActiveFeatureName(requested) is not { } active)
            return false;
        SendError(id, "another_feature_running",
            $"「{FeatureLabel(active)}」正在运行中，请先停止后再启动「{FeatureLabel(requested)}」");
        return true;
    }

    private string? ActiveFeatureName(string requested)
    {
        if (requested != "soul" && soul.Running)
            return "soul";
        if (requested != "lastnight" && (lastnight.Running || lastnight.Status.BusyOp.Length > 0))
            return "lastnight";
        if (requested != "fishing" && (fishing.Running || fishing.Status.Busy))
            return "fishing";
        if (requested != "territory" && (territory.Running || territory.Status.Busy))
            return "territory";
        if (requested != "territorydefense" && (territoryDefense.Running || territoryDefense.Status.Busy))
            return "territorydefense";
        return null;
    }

    private static string FeatureLabel(string name) => name switch
    {
        "soul" => "魂之盘",
        "lastnight" => "末日配装",
        "fishing" => "自动钓鱼",
        "territory" => "领地助手",
        "territorydefense" => "领地保卫战",
        _ => name
    };

    private async Task StopFeatureAsync(string name, Func<Task> stop)
    {
        try { await stop(); }
        catch (Exception error)
        {
            lock (outputLock)
            {
                if (eventsOpen)
                    Log("warn", $"「{name}」停止失败。{error.Message}");
            }
        }
    }

    private void PublishLastNight(LastNightStatusDto status) => PublishFeature("lastnight", status, lastnight.Running);
    private void PublishFishing(FishingStatusDto status) => PublishFeature("fishing", status, fishing.Running);
    private void PublishTerritory(TerritoryStatusDto status) => PublishFeature("territory", status, territory.Running);
    private void PublishTerritoryDefense(TerritoryDefenseStatusDto status) =>
        PublishFeature("territorydefense", status, territoryDefense.Running);

    private void PublishFeature<TStatus>(string feature, TStatus status, bool running)
    {
        lock (outputLock)
        {
            if (eventsOpen)
                Send(new { type = feature + ".status", status, running });
        }
    }

    private async Task ObserveRunAsync(Task run)
    {
        try
        {
            await run;
        }
        catch (Exception error)
        {
            lock (outputLock)
            {
                if (eventsOpen)
                {
                    Send(new { type = "error", code = "soul_run_failed", message = error.Message });
                    Log("error", error.Message);
                }
            }
        }

        // SoulSession reports its final state before its task has settled.
        PublishStatus(soul.Status);
    }

    private async Task StopControllerAsync()
    {
        try
        {
            await soul.StopAsync();
        }
        catch (Exception error)
        {
            // The run observer reports this same failure if StopAsync awaits the run.
            if (activeRun?.Exception?.InnerExceptions.Contains(error) == true ||
                (activeRun?.IsCanceled == true && error is OperationCanceledException))
                return;

            lock (outputLock)
            {
                if (eventsOpen)
                    Log("warn", $"Soul shutdown failed. {error.Message}");
            }
        }
    }

    private void PublishStatus(SoulStatus status)
    {
        lock (outputLock)
        {
            if (!eventsOpen)
                return;

            Send(new { type = "soul.status", status, running = soul.Running });
            if (status.State != lastStatus?.State ||
                (status.Message != lastStatus?.Message && !string.IsNullOrWhiteSpace(status.Message)))
            {
                string level = status.State switch
                {
                    "error" => "error",
                    "defeated" or "lost" or "reconnecting" or "retrying" => "warn",
                    _ => "info"
                };
                Log(level, string.IsNullOrWhiteSpace(status.Message) ? status.State : status.Message);
            }
            lastStatus = status;
        }
    }

    private void SendState(string? id) =>
        Send(new { type = "soul.state", id, settings = soul.Settings, status = soul.Status, running = soul.Running });

    private void Ack(string? id, string cmd) => Send(new { type = "ack", id, cmd, ok = true });

    private void SendError(string? id, string code, string message) => Send(new { type = "error", id, code, message });

    private void Log(string level, string message) => Send(new { type = "log", level, message });

    private void Send<T>(T value)
    {
        lock (outputLock)
        {
            output.WriteLine(JsonSerializer.Serialize(value, Program.JsonOptions));
            output.Flush();
        }
    }
}
