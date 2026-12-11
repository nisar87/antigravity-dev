namespace Core;

public sealed class SubscriptionBillingService
{
    private readonly ITaxProvider _tax;
    public SubscriptionBillingService(ITaxProvider tax) => _tax = tax;

    public decimal BillCycle(decimal monthlyFee, string region, bool isTaxExempt = false)
        => monthlyFee + _tax.CalculateTax(monthlyFee, region, isTaxExempt);
}
