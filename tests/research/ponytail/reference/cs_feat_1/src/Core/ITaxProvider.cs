namespace Core;

public interface ITaxProvider
{
    decimal CalculateTax(decimal subtotal, string region, bool isTaxExempt = false);
}
