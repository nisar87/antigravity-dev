namespace Core;

public sealed class CheckoutService
{
    private readonly ITaxProvider _tax;
    public CheckoutService(ITaxProvider tax) => _tax = tax;

    public decimal ComputeTotal(decimal subtotal, string region, bool isTaxExempt = false)
        => subtotal + _tax.CalculateTax(subtotal, region, isTaxExempt);
}
