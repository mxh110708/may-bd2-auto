using System.Text.Json;
using Dustweave.Soul;

namespace MayBD2Sidecar;

public sealed class SidecarServer(
    TextReader input, TextWriter output, ISoulController soul, TimeSpan? shutdownTimeout = null)
{
    private readonly object outputLock = new();
    private readonly TimeSpan stopTimeout = shutdownTimeout ?? TimeSpan.FromSeconds(10);
    private bool eventsOpen = true;
    private SoulStatus? lastStatus;
    private Task? activeRun;
    private Task runObserver = Task.CompletedTask;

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
            running = soul.Running
        });
        soul.Changed += PublishStatus;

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
                await Task.WhenAll(Task.Run(StopControllerAsync), runObserver).WaitAsync(stopTimeout);
            }
            catch (TimeoutException)
            {
                Log("warn", "Timed out waiting for Soul to stop.");
            }
            finally
            {
                soul.Changed -= PublishStatus;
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
                await runObserver;
                activeRun = soul.StartAsync(resume);
                Ack(id, cmd);
                runObserver = ObserveRunAsync(activeRun);
                break;
            case "soul.pause":
                soul.Pause();
                Ack(id, cmd);
                break;
            default:
                SendError(id, "invalid_command", $"Unknown command '{cmd}'.");
                break;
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
