extern alias liveUtility;

using System.Reflection;
using System.Text;
using System.Text.Json;
using BD2Daily;
using Dustweave;
using LiveEntry = liveUtility::Dustweave.Connection.LiveEntry;

namespace MayBD2Sidecar;

internal static class Program
{
    internal static string Version { get; } = typeof(Program).Assembly
        .GetCustomAttribute<AssemblyInformationalVersionAttribute>()!.InformationalVersion;
    internal static IReadOnlyList<string> Features { get; } =
        Array.AsReadOnly(new[] { "soul", "lastnight", "fishing", "territory", "territorydefense", "practice" });
    internal static JsonSerializerOptions JsonOptions { get; } = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase
    };

    private static async Task<int> Main(string[] args)
    {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);

        if (args.Length > 0 && args[0] == DailyConnectionAccess.HelperSwitch)
        {
            SidecarSuiteComposition.Configure(inheritOwner: true);
            return await DailyConnectionAccess.RunHelperAsync(args);
        }
        if (args.Length > 0 && args[0] == "--utility")
            return await RunUtilityAsync(args);

        string root = Path.Combine(AppContext.BaseDirectory, "data");
        string? mode = null;
        for (int i = 0; i < args.Length; i++)
        {
            switch (args[i])
            {
                case "--root" when i + 1 < args.Length &&
                    !string.IsNullOrWhiteSpace(args[i + 1]) &&
                    !args[i + 1].StartsWith("--", StringComparison.Ordinal):
                    root = args[++i];
                    break;
                case "--version" or "--soul-self-check" or "--self-check" or "--serve" when mode is null:
                    mode = args[i];
                    break;
                default:
                    return Usage();
            }
        }

        switch (mode)
        {
            case "--version":
                Console.WriteLine(JsonSerializer.Serialize(
                    new { type = "version", sidecarVersion = Version, features = Features }, JsonOptions));
                return 0;
            case "--soul-self-check":
                var check = SoulSelfCheck.Run();
                Console.WriteLine(JsonSerializer.Serialize(check, JsonOptions));
                return check.Ok ? 0 : 1;
            case "--self-check":
                try
                {
                    var all = SidecarSelfCheck.Run();
                    Console.WriteLine(JsonSerializer.Serialize(all, JsonOptions));
                    return all.Ok ? 0 : 1;
                }
                catch (Exception error)
                {
                    Console.WriteLine(JsonSerializer.Serialize(
                        new { type = "self_check", ok = false, message = error.Message }, JsonOptions));
                    return 1;
                }
            case "--serve":
                var protocolOutput = Console.Out;
                // The vendored session writes plain-text diagnostics via Console.WriteLine.
                Console.SetOut(TextWriter.Null);
                try
                {
                    string settingsRoot = Path.GetFullPath(root);
                    string ipcRoot = Path.GetFullPath(DailyIdentity.DataRoot);
                    SidecarSuiteComposition.Configure(DailySuiteOwner.Inherits(args));
                    var territory = new TerritoryController(settingsRoot);
                    await new SidecarServer(Console.In, protocolOutput, new SoulSessionController(ipcRoot, settingsRoot),
                        new LastNightController(ipcRoot, settingsRoot), new FishingController(settingsRoot), territory,
                        new TerritoryDefenseController(ipcRoot, settingsRoot),
                        practice: new TalentPracticeController(ipcRoot, settingsRoot), layout: territory.Layout).RunAsync();
                    return 0;
                }
                catch (Exception error)
                {
                    Console.Error.WriteLine(error.Message);
                    return 1;
                }
            default:
                return Usage();
        }
    }

    private static async Task<int> RunUtilityAsync(string[] args)
    {
        try
        {
            SidecarSuiteComposition.Configure(inheritOwner: true);
            string tool = args.Length > 1 ? args[1] : throw new ArgumentException("A utility name is required.");
            var assembly = tool switch
            {
                "live" => typeof(LiveEntry).Assembly,
                "exporter" => Assembly.Load("Dustweave.TableExporter"),
                _ => throw new ArgumentException($"Unknown daily utility: {tool}")
            };
            if (args.Length == 4 && args[2] == "--describe")
            {
                DailyJson.Write(args[3], new { tool, assembly = assembly.GetName().Name, protocol = DailyTools.Protocol, version = DailyIdentity.Version });
                return 0;
            }

            string[] utilityArgs = args[2..];
            if (tool == "live")
            {
                if (utilityArgs.Length > 0 && utilityArgs[0] == "ready")
                    await DailySuite.ActivateAsync(new DailyGameHost(), DailyIdentity.DataRoot, "daily", Console.WriteLine, CancellationToken.None);
                await LiveEntry.RunAsync(utilityArgs, false, av => LiveEntry.RunAsync(av, false));
                return 0;
            }

            var entry = assembly.EntryPoint ?? throw new InvalidOperationException("The table exporter has no entry point.");
            switch (entry.Invoke(null, [utilityArgs]))
            {
                case int code:
                    return code;
                case Task<int> exitCode:
                    return await exitCode;
                case Task task:
                    await task;
                    return 0;
                case null when entry.ReturnType == typeof(void):
                    return 0;
                default:
                    throw new InvalidOperationException("Unexpected table exporter entry point result.");
            }
        }
        catch (Exception error)
        {
            Console.Error.WriteLine(error);
            Console.Error.WriteLine(DailyHelperFailure.Encode(error));
            return 1;
        }
    }

    private static int Usage()
    {
        Console.Error.WriteLine("Usage: MayBD2Sidecar [--root <dir>] (--version | --soul-self-check | --self-check | --serve)");
        return 2;
    }
}
