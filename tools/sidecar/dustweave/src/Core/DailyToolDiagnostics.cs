using System.Text.Json;

namespace Dustweave;

internal static class DailyToolDiagnostics
{
    internal const int ExtraFiles = 512;
    internal const long ExtraBytes = 64L * 1024 * 1024;
    internal static readonly string[] LegacyNames = DailyToolCatalog.All.Select(tool=>tool.AssemblyName)
        .Where(name=>name.StartsWith("BD2",StringComparison.Ordinal)).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
    internal static bool IsTool(string source) => source.StartsWith("tool-",StringComparison.OrdinalIgnoreCase);
    internal static bool IsEquipment(string source) => IsTool(source) && source.Contains("BD2EquipmentAssistant",StringComparison.OrdinalIgnoreCase);
    internal static bool Journal(string source,string relative) =>
        IsEquipment(source) && relative.Length==69 && relative.EndsWith(".json",StringComparison.OrdinalIgnoreCase) && relative[..64].All(char.IsAsciiHexDigit);
    internal static bool Project(string source,string relative) => Journal(source,relative) ||
        (relative.StartsWith("live/diagnostics/equipment/",StringComparison.OrdinalIgnoreCase)||IsEquipment(source)&&relative.StartsWith("diagnostics/",StringComparison.OrdinalIgnoreCase))
        && Path.GetFileName(relative).Contains("pending-",StringComparison.OrdinalIgnoreCase) && relative.EndsWith(".json",StringComparison.OrdinalIgnoreCase);
    internal static string? Tool(string source,string relative)
    {
        if(IsTool(source))return source;
        if(relative.StartsWith("live/diagnostics/equipment/",StringComparison.OrdinalIgnoreCase))return "equipment";
        if(relative.StartsWith("tool-plugins/sessions/",StringComparison.OrdinalIgnoreCase))return "plugin-sessions";
        var parts=relative.Split('/');
        if(parts.Length>=3&&parts[0]=="tools")return parts[1];
        if(parts.Length==2&&parts[0]=="tools")
            foreach(string suffix in new[]{"-activity-error.json","-identity-error.json"})
                if(parts[1].EndsWith(suffix,StringComparison.OrdinalIgnoreCase))return parts[1][..^suffix.Length];
        return null;
    }
    internal static string Family(string source,string relative)
    {
        string name=Path.GetFileName(relative);
        if(relative.StartsWith("tools/last-night/diagnostics/",StringComparison.OrdinalIgnoreCase))
            return "last-night/"+name;
        if(Project(source,relative))return Journal(source,relative)?"execution":"pending";
        if(relative.Contains("/sweeps/",StringComparison.OrdinalIgnoreCase))return "sweep";
        if(name.Contains("error",StringComparison.OrdinalIgnoreCase)||name.Contains("fail",StringComparison.OrdinalIgnoreCase))return "failure";
        if(name.Contains(".log",StringComparison.OrdinalIgnoreCase)||name.EndsWith(".jsonl",StringComparison.OrdinalIgnoreCase))
            return name.StartsWith("runtime.log",StringComparison.OrdinalIgnoreCase)||name.StartsWith("connection",StringComparison.OrdinalIgnoreCase)?"log/"+name:"activity-log";
        if(name.EndsWith(".receipt.json",StringComparison.OrdinalIgnoreCase))return "receipt";
        return "activity";
    }

    // Old plans and pending records can hold many copies of the player's entire
    // inventory. Deserialize only operational fields, even for large journals.
    sealed record RouteTable(long? groupId,long? id,long? packId,long? typeGroupId);
    sealed record Route(RouteTable? table,long? ap,long? gold,long? wood);
    sealed record ActionInfo(string? ui,string? field,string? operation,long? supply_count,long? supply_reserve,Route? supply_route);
    sealed record Result(string? route,long? sweeps,long? rice,long? free_rice,long? bonus_rice,long? gold_gain,long? wood_gain,string? proof);
    sealed record Op(string? id,string? role,string? state,long? at,Result? result);
    sealed record Event(string? Kind,bool? Accepted,long? ErrorCode,string? Error);
    sealed record Pending(string? id,string? role,string? state,long? at,string? waiting,string? ui_error,ActionInfo? action,bool? conflict,Event[]? events);
    sealed record JournalData(string? id,string? kind,string? state,Pending? pending,Op[]? operations);
    static readonly JsonSerializerOptions JournalOptions=new(){MaxDepth=96,NumberHandling=System.Text.Json.Serialization.JsonNumberHandling.AllowReadingFromString};
    internal static string Summary(Stream stream)
    {
        var journal=JsonSerializer.Deserialize<JournalData>(stream,JournalOptions)??throw new JsonException("Empty equipment journal");
        var operations=journal.operations??[];
        var p=journal.pending;var events=p?.events??[];
        var pending=p==null?null:new{p.id,p.role,p.state,p.at,p.waiting,p.ui_error,p.action,p.conflict,
            requests=events.Count(e=>e.Kind=="request"),responses=events.Count(e=>e.Kind=="response"),
            errors=events.Where(e=>e.Kind=="response"&&(e.Accepted==false||e.ErrorCode.GetValueOrDefault()!=0||!string.IsNullOrEmpty(e.Error))).Take(4)};
        return JsonSerializer.Serialize(new{format="equipment-journal-summary",journal.id,journal.kind,journal.state,pending,
            operations=operations.Length,recent=operations.TakeLast(8),sweeps=operations.Where(o=>o.role=="hunt.dispatch").TakeLast(16)},DailyJson.Options);
    }
}
