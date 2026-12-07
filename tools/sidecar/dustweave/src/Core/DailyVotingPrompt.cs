namespace Dustweave;

/// <summary>One-time update prompt letting users choose automatic character voting behavior.</summary>
public sealed class DailyVotingPrompt(string root)
{
    private sealed record Receipt(int Revision);
    private string Path => System.IO.Path.Combine(root, "voting-choice-reviewed.json");
    public bool Needed => DailyJson.TryRead<Receipt>(Path)?.Revision != 1;
    public void Dismiss() => DailyJson.Write(Path, new Receipt(1));

    public sealed record Options(bool Enabled, int TargetUniqueCharId)
    {
        public static Options From(DailyPreferences p) => new(p.Voting.Enabled, p.Voting.TargetUniqueCharId);
        public void Apply(DailyPreferences p)
        {
            p.Voting.Enabled = Enabled;
            p.Voting.TargetUniqueCharId = TargetUniqueCharId;
            p.Validate();
        }
    }

    public void Save(IReadOnlyDictionary<string, Options> edits)
    {
        var store = new DailyPreferenceStore(root);
        // Validate every edited account before any write; re-read to keep unrelated autosaved settings.
        var values = edits.Select(e => { var p = store.Read(e.Key); e.Value.Apply(p); return (e.Key, p); }).ToArray();
        foreach (var (key, value) in values) store.Save(key, value);
    }
}
