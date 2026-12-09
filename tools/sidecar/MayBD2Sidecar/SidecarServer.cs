using System.Text.Json;
using Dustweave.Soul;

namespace MayBD2Sidecar;

public sealed class SidecarServer(
    TextReader input, TextWriter output, ISoulController soul, ILastNightController lastnight,
    IFishingController fishing, ITerritoryController territory, ITerritoryDefenseController territoryDefense,
    TimeSpan? shutdownTimeout = null, ITalentPracticeController? practice = null, ITerritoryLayoutController? layout = null)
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
            territorydefense = FeatureState(territoryDefense),
            practice = new { status = practice?.Status ?? new TalentPracticeStatusDto(), running = practice?.Status.Running ?? false }
        });
        soul.Changed += PublishStatus;
        lastnight.Changed += PublishLastNight;
        fishing.Changed += PublishFishing;
        territory.Changed += PublishTerritory;
        territoryDefense.Changed += PublishTerritoryDefense;
        if (practice is not null)
            practice.Changed += PublishPractice;
        if (layout is not null)
            layout.Changed += PublishLayout;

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
                    Task.Run(() => StopFeatureAsync("lastnight", lastnight.StopAsync)),
                    Task.Run(() => StopFeatureAsync("fishing", fishing.StopAsync)),
                    Task.Run(() => StopFeatureAsync("territory", territory.StopAsync)),
                    Task.Run(() => StopFeatureAsync("territorydefense", territoryDefense.StopAsync)),
                    Task.Run(() => StopFeatureAsync("practice", () => practice?.StopAsync() ?? Task.CompletedTask)),
                    Task.Run(() => StopFeatureAsync("territory.layout", () => layout?.StopAsync() ?? Task.CompletedTask)),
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
                if (practice is not null)
                    practice.Changed -= PublishPractice;
                if (layout is not null)
                    layout.Changed -= PublishLayout;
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
            case "practice.state" when practice is not null:
                SendPracticeState(id);
                break;
            case "practice.queue.set" when practice is not null:
                if (!command.TryGetProperty("jobs", out var jobs) || jobs.ValueKind != JsonValueKind.Array)
                    throw new JsonException("jobs 必须是 JSON 数组。");
                practice.SetQueue(jobs.Deserialize<TalentPracticeJobInput[]>(Program.JsonOptions)!);
                SendPracticeState(id);
                break;
            case "practice.refresh" when practice is not null:
                BeginFeature("practice", cmd, id, practice.RefreshAsync);
                break;
            case "practice.start" when practice is not null:
                BeginFeature("practice", cmd, id, practice.StartAsync);
                break;
            case "practice.stop" when practice is not null:
                await practice.StopAsync();
                Ack(id, cmd);
                break;
            case string _ when layout is not null && cmd.StartsWith("territory.layout.", StringComparison.Ordinal):
                await DispatchLayoutAsync(layout, command, cmd, id);
                break;
            default:
                SendError(id, "invalid_command", $"Unknown command '{cmd}'.");
                break;
        }
    }

    private async Task DispatchLayoutAsync(ITerritoryLayoutController controller, JsonElement command, string cmd, string? id)
    {
        int? Mode() => command.TryGetProperty("clearMode", out var value) ? value.Deserialize<int>() : null;
        bool CurrentWorld() => command.TryGetProperty("fromCurrentWorld", out var value) && value.Deserialize<bool>();
        string RequiredString(string name) => command.TryGetProperty(name, out var value) &&
            value.ValueKind == JsonValueKind.String && value.GetString() is { Length: > 0 } result
            ? result : throw new JsonException($"{name} 必须是非空字符串。");
        void DocumentReply(string message) => Send(new { type = cmd, id, state = "ready", message });

        switch (cmd)
        {
            case "territory.layout.state":
                var state = controller.State;
                Send(new
                {
                    type = cmd, id, state.World, state.Document, state.Quote, state.Operation, state.ClearMode,
                    state.WorldMismatch, state.AutomationBusy
                });
                break;
            case "territory.layout.generate_preset":
                DocumentReply(controller.GeneratePreset(Mode()));
                break;
            case "territory.layout.import_code":
                DocumentReply(controller.ImportCode(RequiredString("code"), Mode()));
                break;
            case "territory.layout.export_code":
                Send(new { type = cmd, id, code = controller.ExportCode(CurrentWorld()), message = "已导出布局分享码。" });
                break;
            case "territory.layout.load_file":
                DocumentReply(controller.LoadFile(RequiredString("path"), Mode()));
                break;
            case "territory.layout.save_file":
                Send(new { type = cmd, id, bytes = controller.SaveFile(RequiredString("path"), CurrentWorld()), message = "已保存布局文件。" });
                break;
            case "territory.layout.set_clear_mode":
                controller.SetClearMode(Mode() ?? throw new JsonException("缺少 clearMode。"));
                Send(new { type = cmd, id, state = "ready" });
                break;
            case "territory.layout.preview":
            case "territory.layout.craft":
            case "territory.layout.apply":
                if (territory.Running || territory.Status.Busy)
                    throw new InvalidOperationException("请先暂停采集和种植，再使用布局工具。");
                int? mode = Mode();
                BeginFeature("territory.layout", cmd, id, () => cmd switch
                {
                    "territory.layout.preview" => controller.PreviewAsync(mode),
                    "territory.layout.craft" => controller.CraftAsync(mode),
                    _ => controller.ApplyAsync(mode)
                });
                break;
            case "territory.layout.stop":
                await controller.StopAsync();
                Send(new { type = cmd, id, state = controller.Operation.State });
                break;
            default:
                SendError(id, "invalid_command", $"Unknown command '{cmd}'.");
                break;
        }
    }

    private void SendPracticeState(string? id)
    {
        var status = practice!.Status;
        Send(new { type = "practice.state", id, status, running = status.Running });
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
        if (requested is not ("territory" or "territory.layout") && (territory.Running || territory.Status.Busy))
            return "territory";
        if (requested != "territory.layout" && layout?.Operation.Busy == true)
            return "territory.layout";
        if (requested != "territorydefense" && (territoryDefense.Running || territoryDefense.Status.Busy))
            return "territorydefense";
        if (requested != "practice" && practice?.Status.Busy == true)
            return "practice";
        return null;
    }

    private static string FeatureLabel(string name) => name switch
    {
        "soul" => "魂之盘",
        "lastnight" => "末日配装",
        "fishing" => "自动钓鱼",
        "territory" => "领地助手",
        "territory.layout" => "领地布局",
        "territorydefense" => "领地保卫战",
        "practice" => "天赋技能练习（扩展）",
        _ => name
    };

    private async Task StopFeatureAsync(string feature, Func<Task> stop)
    {
        try { await stop(); }
        catch (Exception error)
        {
            lock (outputLock)
            {
                if (eventsOpen)
                    Log("warn", $"「{FeatureLabel(feature)}」停止失败。{error.Message}", feature);
            }
        }
    }

    private void PublishLastNight(LastNightStatusDto status) => PublishFeature("lastnight", status, lastnight.Running);
    private void PublishFishing(FishingStatusDto status) => PublishFeature("fishing", status, fishing.Running);
    private void PublishTerritory(TerritoryStatusDto status) => PublishFeature("territory", status, territory.Running);
    private void PublishTerritoryDefense(TerritoryDefenseStatusDto status) =>
        PublishFeature("territorydefense", status, territoryDefense.Running);
    private void PublishPractice(TalentPracticeStatusDto status) => PublishFeature("practice", status, status.Running);
    private void PublishLayout(TerritoryLayoutOperationDto status) => PublishFeature("territory.layout", status, status.Busy);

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
                    Send(new { type = "error", code = "soul_run_failed", message = error.Message, feature = "soul" });
                    Log("error", error.Message, feature: "soul");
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
                    Log("warn", $"魂之盘停止失败。{error.Message}", feature: "soul");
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
            if (!string.IsNullOrWhiteSpace(status.Message) &&
                (status.State != lastStatus?.State || status.Message != lastStatus?.Message))
            {
                string level = status.State switch
                {
                    "error" => "error",
                    "defeated" or "lost" or "reconnecting" or "retrying" => "warn",
                    _ => "info"
                };
                Log(level, status.Message, feature: "soul");
            }
            lastStatus = status;
        }
    }

    private void SendState(string? id) =>
        Send(new { type = "soul.state", id, settings = soul.Settings, status = soul.Status, running = soul.Running });

    private void Ack(string? id, string cmd) => Send(new { type = "ack", id, cmd, ok = true });

    private void SendError(string? id, string code, string message) => Send(new { type = "error", id, code, message });

    private void Log(string level, string message, string? feature = null) => Send(new { type = "log", level, message, feature });

    private void Send<T>(T value)
    {
        lock (outputLock)
        {
            output.WriteLine(JsonSerializer.Serialize(value, Program.JsonOptions));
            output.Flush();
        }
    }
}
