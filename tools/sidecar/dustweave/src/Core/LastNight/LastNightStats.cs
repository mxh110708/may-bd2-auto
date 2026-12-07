using System.Text.Json.Nodes;

namespace Dustweave.LastNight;

internal sealed record LastNightStatLimits(double AttackMin, double AttackMax, double DefenseMin, double DefenseMax,
    double CriticalMin, double CriticalMax, double CriticalDamageMin, double CriticalDamageMax, double CriticalOverflow)
{
    internal static readonly LastNightStatLimits Fixture = new(0,100000,0,.9,0,1,0,100,6);
    internal static LastNightStatLimits Read(JsonNode rule)
    {
        double Read(string key) => LastNightSkills.D(rule[key] ?? rule[char.ToLowerInvariant(key[0])+key[1..]]
            ?? throw new InvalidDataException("lastnight.battle_rule_missing:"+key));
        var r = new LastNightStatLimits(Read("AtkMin"),Read("AtkMax"),Read("DefMin"),Read("DefMax"),
            Read("CriMin"),Read("CriMax"),Read("CriDMin"),Read("CriDMax"),Read("CriRatio"));
        if (r.AttackMin > r.AttackMax || r.DefenseMin > r.DefenseMax || r.CriticalMin > r.CriticalMax ||
            r.CriticalDamageMin > r.CriticalDamageMax || r.CriticalOverflow < 0)
            throw new InvalidDataException("lastnight.battle_rule_invalid");
        return r;
    }
}

/// <summary>Current-client pressure recomputation, after ordered active effects
/// have been reduced to the modifier for one stat. Panel construction, effect
/// ownership and physical/magical eligibility belong to the battle compiler.</summary>
internal static class LastNightStats
{
    internal static double Resolve(int panel, double basis, double modifier,
        bool pressure, bool uncapped, double criticalChance, LastNightStatLimits? limits = null)
    {
        if (panel is < 0 or > 8 || !double.IsFinite(basis) || !double.IsFinite(modifier) ||
            !double.IsFinite(criticalChance)) throw new InvalidDataException("lastnight.stat_inputs_invalid");
        double value = basis + modifier;
        var r = limits ?? LastNightStatLimits.Fixture;
        return panel switch
        {
            0 => Math.Max(0, Truncate(basis * (1 + modifier))),
            1 or 2 => Math.Clamp(Truncate((basis + (pressure ? modifier : 0)) * (1 + modifier)), r.AttackMin, r.AttackMax),
            3 or 4 => Math.Clamp(value, r.DefenseMin, r.DefenseMax),
            5 => uncapped ? Math.Max(r.CriticalMin, value) : Math.Clamp(value, r.CriticalMin, r.CriticalMax),
            6 => Math.Clamp(value + Math.Round(Math.Max(0, criticalChance - r.CriticalMax) * r.CriticalOverflow, 4), r.CriticalDamageMin, r.CriticalDamageMax),
            _ => Math.Max(0, value)
        };
    }

    static double Truncate(double value) => (double)decimal.Truncate(checked((decimal)value));
}
