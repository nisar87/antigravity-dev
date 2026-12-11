namespace Core;

public sealed class ReservationService
{
    private readonly StockLedger _ledger;
    public ReservationService(StockLedger ledger) => _ledger = ledger;

    public ReservationResult Reserve(string sku, int quantity)
        => ReserveWithBackorder(sku, quantity, allowBackorder: false);

    public ReservationResult ReserveWithBackorder(string sku, int quantity, bool allowBackorder)
    {
        if (quantity <= 0) throw new ArgumentOutOfRangeException(nameof(quantity));
        var avail = _ledger.GetStock(sku);
        if (avail >= quantity)
        {
            _ledger.SetStock(sku, avail - quantity);
            return new ReservationResult(quantity, 0);
        }
        if (!allowBackorder) throw new InsufficientStockException(sku);
        var back = quantity - avail;
        _ledger.SetStock(sku, 0);
        _ledger.AddBackorder(sku, back);
        return new ReservationResult(avail, back);
    }
}
