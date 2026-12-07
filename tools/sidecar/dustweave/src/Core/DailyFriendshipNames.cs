using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

// Display metadata only. Eligibility and max-level checks always use live data.
public static class DailyFriendshipNames
{
    public static Dictionary<long, DailyDisplayName> Read()
    {
        using var stream = typeof(DailyFriendshipNames).Assembly.GetManifestResourceStream("Dustweave.friendship-characters.json")
            ?? throw new InvalidDataException("Missing counseling display catalog");
        var rows = Rows(JsonNode.Parse(stream));
        if (rows.Length == 0 || rows.Any(r => N(r["id"]) <= 0)) throw new InvalidDataException("Invalid counseling display catalog");
        return rows.ToDictionary(r => N(r["id"]), DailyDisplayName.From);
    }
}
