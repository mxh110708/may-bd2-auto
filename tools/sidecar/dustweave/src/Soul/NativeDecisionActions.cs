using System.Numerics;
using P = Dustweave.Soul.NativeBattleKernel.Placement;
namespace Dustweave.Soul;

internal sealed partial class NativeFastPlanner
{
    internal bool PreferExpansion { get; set; }

    List<(int Unit, int Slot, int Position)> Sockets(IReadOnlyList<P> board)
    {
        Span<int> counts = stackalloc int[49];
        var slots = new List<(int Unit, int Slot, int Position)>(16);
        for (int b = 0; b < board.Count; b++)
        {
            var p = board[b];
            if (stock[p.Inventory].Kind != 1) continue;
            var u = catalog.Units[(p.Id, p.Level + 1)];
            var xs = u.SocketX; var ys = u.SocketY;
            int px = p.Position % 7, py = p.Position / 7;
            for (int i = 0; i < xs.Length; i++)
            {
                var (x, y) = Rotate(xs[i], ys[i], p.Rotation);
                x += px; y += py;
                if ((uint)x < 7u && (uint)y < 7u)
                {
                    int pos = y * 7 + x;
                    counts[pos]++;
                    slots.Add((p.Inventory, i, pos));
                }
            }
        }
        var unique = new List<(int Unit, int Slot, int Position)>(slots.Count);
        for (int i = 0; i < slots.Count; i++)
            if (counts[slots[i].Position] == 1) unique.Add(slots[i]);
        return unique;
    }

    List<P> BindEquipment(List<P> board)
    {
        bool hasEquip = false;
        for (int i = 0; i < board.Count; i++)
            if (stock[board[i].Inventory].Kind == 2) { hasEquip = true; break; }
        if (!hasEquip) return board;

        var sockets = Sockets(board);
        var result = new List<P>(board.Count);
        var used = new HashSet<(int, int)>();
        for (int i = 0; i < board.Count; i++)
        {
            var p = board[i];
            if (stock[p.Inventory].Kind != 2) { result.Add(p); continue; }
            int matchIdx = -1, matches = 0;
            for (int j = 0; j < sockets.Count; j++)
            {
                var s = sockets[j];
                bool ok = p.Target >= 0 ? s.Unit == p.Target && s.Slot == p.Socket : s.Position == p.Position;
                if (ok) { matchIdx = j; matches++; }
            }
            if (matches == 1 && used.Add((sockets[matchIdx].Unit, sockets[matchIdx].Slot)))
                result.Add(p with { Position = -1, Rotation = 0, Target = sockets[matchIdx].Unit, Socket = sockets[matchIdx].Slot });
        }
        return result;
    }

    IEnumerable<List<P>> EquipmentActions(List<P> basis)
    {
        var slots = Sockets(basis);
        var byInventory = new Dictionary<int, P>(basis.Count);
        for (int i = 0; i < basis.Count; i++) byInventory[basis[i].Inventory] = basis[i];
        foreach (var s in stock.Values.Where(s => s.Kind == 2).OrderBy(s => s.Slot >= 0).ThenBy(s => s.Id))
        {
            var eq = catalog.Equips[(s.Id, s.Minimum + 1)];
            foreach (var socket in slots.OrderByDescending(k => SoulTableCatalog.ItemHasTag(catalog.Items[byInventory[k.Unit].Id], eq.TargetTagId, eq.TargetTagBit, eq.TargetTagKnown)).ThenBy(k => k.Unit).ThenBy(k => k.Slot))
            {
                var next = basis.Where(p => p.Inventory != s.Index && !(p.Target == socket.Unit && p.Socket == socket.Slot)).ToList();
                next.Add(new(s.Index, s.Id, -1, 0, s.Minimum, socket.Unit, socket.Slot));
                if (NetCost(next) <= budget) yield return next;
            }
        }
    }

    IEnumerable<List<P>> UpgradeActions(List<P> basis)
    {
        for (int idx = 0; idx < basis.Count; idx++)
        {
            var p = basis[idx];
            var s = stock[p.Inventory];
            if (s.Kind != 1) continue;
            for (int level = s.Minimum; level <= s.Maximum; level++)
            {
                if (level == p.Level) continue;
                var next = new List<P>(basis);
                next[idx] = p with { Level = level };
                if (NetCost(next) <= budget) yield return BindEquipment(next);
            }
        }
    }

    IEnumerable<List<P>> SpatialActions(List<P> basis)
    {
        ulong coverage = 0;
        for (int i = 0; i < basis.Count; i++)
            if (stock[basis[i].Inventory].Kind == 0) coverage |= ShapeOf(basis[i]).Mask;
        var members = basis.Where(p => stock[p.Inventory].Kind == 1).ToArray();
        foreach (var unit in members)
        {
            ulong occupied = 0;
            var others = new List<(P P, SoulTableCatalog.Shape S)>(members.Length);
            for (int i = 0; i < members.Length; i++)
            {
                if (members[i].Inventory == unit.Inventory) continue;
                var sh = ShapeOf(members[i]);
                occupied |= sh.Mask;
                others.Add((members[i], sh));
            }
            int unitIdx = basis.IndexOf(unit);
            foreach (var shape in Shapes(unit).Where(o => (o.Mask & coverage) == o.Mask && (o.Mask & occupied) == 0)
                .OrderByDescending(o =>
                {
                    double sc = .5 * EmptyLinks(o, coverage, occupied);
                    for (int j = 0; j < others.Count; j++) sc += Links(o, others[j].S, others[j].P.Id) + Links(others[j].S, o, unit.Id);
                    return sc;
                }))
            {
                if (shape.Position == unit.Position && shape.Rotation == unit.Rotation) continue;
                var next = new List<P>(basis); next[unitIdx] = unit with { Position = shape.Position, Rotation = shape.Rotation }; yield return BindEquipment(next);
            }
        }
    }

    IEnumerable<List<P>> RosterActions(List<P> basis)
    {
        var members = basis.Where(p => stock[p.Inventory].Kind == 1).ToArray();
        // Whole substitutions cross the low-value remove-only intermediate.
        foreach (var removed in members.Prepend(null!))
        {
            var keep = removed is null ? basis : basis.Where(p => p.Inventory != removed.Inventory && p.Target != removed.Inventory).ToList();
            if (removed is not null && members.Length > 1) yield return keep;
            foreach (var added in FillRoom(keep)) yield return BindEquipment(added);
        }
        if (!PreferExpansion) foreach (var floor in FloorVariants(new(basis, 0, 1, 0, 0, NetCost(basis))).Skip(1))
                foreach (var filled in FillRoom(floor)) yield return BindEquipment(filled);
    }

    IEnumerable<List<P>> ExpansionActions(List<P> basis)
    {
        // Expansion must not wait behind every possible roster substitution.
        // Traverse floor geometries round-robin, including two-floor bundles:
        // neither one alone may make room for the acquired bench.
        var parent = new Candidate(basis, 0, 1, 0, 0, NetCost(basis));
        var singles = FloorVariants(parent).Skip(1).ToArray();
        var variants = singles.Concat(singles.SelectMany(b => FloorVariants(new(b, 0, 1, 0, 0, NetCost(b))).Skip(1))).DistinctBy(Key).Take(48).ToArray();
        var streams = variants.Select(b => FillRoom(b).GetEnumerator()).ToList();
        try
        {
            while (streams.Count > 0) for (int i = streams.Count - 1; i >= 0; i--)
                {
                    Cancellation.ThrowIfCancellationRequested();
                    if (!streams[i].MoveNext()) { streams[i].Dispose(); streams.RemoveAt(i); continue; }
                    yield return BindEquipment(streams[i].Current);
                }
        }
        finally { foreach (var stream in streams) stream.Dispose(); }
    }

    IEnumerable<List<P>> DecisionActions(Candidate parent)
    {
        var basis = BindEquipment(parent.Board);
        var actions = new List<IEnumerable<List<P>>> { UpgradeActions(basis), EquipmentActions(basis), RosterActions(basis), SpatialActions(basis) };
        if (PreferExpansion) actions.Add(ExpansionActions(basis));
        var streams = actions.Select(s => s.GetEnumerator()).ToList();
        try
        {
            while (streams.Count > 0) for (int i = streams.Count - 1; i >= 0; i--)
                {
                    if (!streams[i].MoveNext()) { streams[i].Dispose(); streams.RemoveAt(i); continue; }
                    yield return streams[i].Current;
                }
        }
        finally { foreach (var s in streams) s.Dispose(); }
    }

    // Diagnostic work estimate, not a permission to send economic commands.
    int Transactions(Candidate c) => Sales(c.Board).Length + c.Board.Sum(p => (stock[p.Inventory].Slot >= 0 ? 1 : 0) + (p.Level > stock[p.Inventory].Minimum ? 1 : 0));
}
