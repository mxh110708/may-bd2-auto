namespace Dustweave;

/// <summary>User-pinned tools in the Tools hub. Stored under tools/ so storage accounting treats it as kept preferences.</summary>
public sealed class DailyToolFavorites
{
    private sealed record Store(int Schema, string[] Favorites);
    private static readonly object Gate = new();
    private readonly string path;
    private List<string> items;

    public DailyToolFavorites(string root)
    {
        path = Path.Combine(root, "tools", "favorites.json");
        items = Read();
    }

    public IReadOnlyList<string> All => items;
    public int Count => items.Count;
    public bool IsFavorite(string? id) => Valid(id) && items.Contains(id!, StringComparer.Ordinal);
    public int IndexOf(string? id) => Valid(id) ? items.FindIndex(x => string.Equals(x, id, StringComparison.Ordinal)) : -1;

    public bool Toggle(string id)
    {
        if (!Valid(id)) throw new ArgumentException("Invalid tool favorite id.", nameof(id));
        lock (Gate)
        {
            var next = Read();
            bool added;
            int existing = next.FindIndex(x => string.Equals(x, id, StringComparison.Ordinal));
            if (existing >= 0)
            {
                next.RemoveAt(existing);
                added = false;
            }
            else
            {
                next.Add(id);
                added = true;
            }
            DailyJson.Write(path, new Store(1, next.ToArray()));
            items = next;
            return added;
        }
    }

    public void Set(string id, bool favorite)
    {
        if (!Valid(id)) throw new ArgumentException("Invalid tool favorite id.", nameof(id));
        if (IsFavorite(id) == favorite) return;
        Toggle(id);
    }

    public static bool Valid(string? id) => id is { Length: >= 1 and <= 180 } &&
        id.All(c => char.IsAsciiLetterOrDigit(c) || c is ':' or '-' or '_' or '.');

    private List<string> Read()
    {
        var result = new List<string>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        if (DailyJson.TryRead<Store>(path) is { Schema: 1, Favorites: { } entries })
        {
            foreach (var entry in entries)
            {
                if (Valid(entry) && seen.Add(entry))
                    result.Add(entry);
            }
        }
        return result;
    }
}
