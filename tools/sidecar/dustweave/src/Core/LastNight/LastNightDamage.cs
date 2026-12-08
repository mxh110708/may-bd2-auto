namespace Dustweave.LastNight;

public enum LastNightDamageKind { Normal, True, Pure }

/// <summary>One resolved hit, after the battle engine has selected its target,
/// critical outcome and applicable effects. This is the final arithmetic, not
/// a replacement for executing skills, buff conditions and their timing.</summary>
public sealed record LastNightResolvedHit(LastNightDamageKind Kind, double BaseDamage, double MinimumDamage)
{
    public bool Critical { get; init; }
    public double CriticalDamageRate { get; init; }
    public double Defense { get; init; }
    public double TakenMultiplier { get; init; } = 1;
    public double AmplificationMultiplier { get; init; } = 1;
    public double ChainMultiplier { get; init; } = 1;
    public double AdditionalChainRate { get; init; }
    public bool HasSpecialTargetBonus { get; init; }
    public double SpecialTargetBonusRate { get; init; }
    public bool HasFinalTargetMultiplier { get; init; }
    public double FinalTargetMultiplier { get; init; } = 1;
}

public sealed record LastNightHitDamage(double BeforeCheering, double BeforeFinalInteger, long Damage);

public static class LastNightDamage
{
    // Audited against the installed client's three TotalWar damage branches.
    // Keep each truncation at its original stage. In particular, applying the
    // cheering percentage to an already summed integer score is not equivalent.
    public static LastNightHitDamage Resolve(LastNightResolvedHit hit, double cheeringRatio)
    {
        if (!Enum.IsDefined(hit.Kind) ||
            !double.IsFinite(hit.BaseDamage) || !double.IsFinite(hit.MinimumDamage) ||
            !double.IsFinite(hit.CriticalDamageRate) || !double.IsFinite(hit.Defense) ||
            !double.IsFinite(hit.TakenMultiplier) || !double.IsFinite(hit.AmplificationMultiplier) ||
            !double.IsFinite(hit.ChainMultiplier) || !double.IsFinite(hit.AdditionalChainRate) ||
            !double.IsFinite(hit.SpecialTargetBonusRate) || !double.IsFinite(hit.FinalTargetMultiplier) ||
            !double.IsFinite(cheeringRatio) ||
            hit.BaseDamage < 0 || hit.MinimumDamage < 0 || hit.CriticalDamageRate < 0 ||
            hit.TakenMultiplier < 0 || hit.AmplificationMultiplier < 0 || hit.ChainMultiplier < 0 ||
            hit.FinalTargetMultiplier < 0 || cheeringRatio < 0)
            throw new InvalidDataException("lastnight.damage_inputs_invalid");

        double value = Truncate(hit.BaseDamage);
        if (hit.Kind != LastNightDamageKind.True && hit.Critical)
            value += value * hit.CriticalDamageRate;
        if (hit.Kind == LastNightDamageKind.Normal)
        {
            value *= Math.Round(Math.Max(0, 1 - hit.Defense), 4);
            value *= Math.Round(hit.TakenMultiplier, 4);
            value = Truncate(value * Math.Round(hit.AmplificationMultiplier, 4));
        }
        else
        {
            // Pure damage truncates again after critical damage. True damage
            // never applies critical, defense or the normal taken multiplier.
            if (hit.Kind == LastNightDamageKind.Pure) value = Truncate(value);
            value = Truncate(value * hit.AmplificationMultiplier);
        }
        // TotalWar does not apply the ordinary elemental damage multiplier.
        value *= hit.ChainMultiplier;
        if (hit.Kind != LastNightDamageKind.True && hit.AdditionalChainRate > 0)
            value = Truncate(value * (1 + hit.AdditionalChainRate));
        if (hit.HasSpecialTargetBonus)
        {
            value = hit.Kind == LastNightDamageKind.Normal
                ? Truncate(value * (1 + hit.SpecialTargetBonusRate))
                : value * Truncate(1 + hit.SpecialTargetBonusRate);
        }
        if (hit.Kind == LastNightDamageKind.True && hit.HasFinalTargetMultiplier)
            value = Truncate(value * hit.FinalTargetMultiplier);
        double beforeCheering = value;
        value *= 1 + cheeringRatio;
        if (hit.Kind != LastNightDamageKind.True && hit.HasFinalTargetMultiplier)
            value = Truncate(value * hit.FinalTargetMultiplier);
        value = Math.Max(value, hit.MinimumDamage);
        return new(beforeCheering, value, checked((long)Truncate(value)));
    }

    // The client converts double to decimal before truncating, then back to
    // double. Math.Truncate(double) disagrees at representational boundaries.
    static double Truncate(double value)
    {
        if (!double.IsFinite(value)) throw new InvalidDataException("lastnight.damage_not_finite");
        return (double)decimal.Truncate(checked((decimal)value));
    }
}
