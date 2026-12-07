using System.Text.Json.Nodes;
using static Dustweave.DailyData;
namespace Dustweave;

public sealed record DailyVotingCharacter(int Id, DailyDisplayName Name);

// Display metadata only. Active-round eligibility and advancement always use live game data.
public static class DailyVotingNames
{
    public const int RandomTargetId = 0;
    public const int SoniaUniqueCharId = 39;

    public static IReadOnlyList<DailyVotingCharacter> Read()
    {
        using var stream = typeof(DailyVotingNames).Assembly.GetManifestResourceStream("Dustweave.voting-characters.json")
            ?? throw new InvalidDataException("Missing voting display catalog");
        var rows = Rows(JsonNode.Parse(stream));
        if (rows.Length == 0 || rows.Any(r => N(r["id"]) <= 0))
            throw new InvalidDataException("Invalid voting display catalog");
        var list = rows.Select(r => new DailyVotingCharacter(checked((int)N(r["id"])), DailyDisplayName.From(r))).ToList();
        if (list.Select(c => c.Id).Distinct().Count() != list.Count)
            throw new InvalidDataException("Duplicate voting display catalog entries");
        // Guarantee Sonia is always the first character directly underneath Random.
        int soniaIndex = list.FindIndex(c => c.Id == SoniaUniqueCharId);
        if (soniaIndex > 0)
        {
            var sonia = list[soniaIndex];
            list.RemoveAt(soniaIndex);
            list.Insert(0, sonia);
        }
        return list;
    }

    public static Dictionary<int, DailyDisplayName> ById() => Read().ToDictionary(c => c.Id, c => c.Name);
}
