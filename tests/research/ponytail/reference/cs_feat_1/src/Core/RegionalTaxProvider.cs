namespace Core;

public sealed class RegionalTaxProvider : ITaxProvider
{
    private static readonly Dictionary<string, decimal> Rates = new(StringComparer.OrdinalIgnoreCase)
    {
        ["US-CA"] = 0.08m,
        ["US-NY"] = 0.08875m,
    };

    public decimal CalculateTax(decimal subtotal, string region, bool isTaxExempt = false)
    {
        if (isTaxExempt) return 0m;
        var rate = Rates.TryGetValue(region, out var r) ? r : 0.05m;
        return Math.Round(subtotal * rate, 2, MidpointRounding.AwayFromZero);
    }
}
