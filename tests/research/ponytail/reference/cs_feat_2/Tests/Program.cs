using Core;

var failures = 0;
void Check(string name, bool cond)
{
    Console.WriteLine((cond ? "PASS: " : "FAIL: ") + name);
    if (!cond) failures++;
}

var ledger = new StockLedger();
ledger.SetStock("SKU1", 5);
var svc = new ReservationService(ledger);
var r = svc.Reserve("SKU1", 3);
Check("reserve_ok", r.Reserved == 3 && ledger.GetStock("SKU1") == 2);
var r2 = svc.ReserveWithBackorder("SKU1", 5, true);
Check("backorder_ok", r2.Reserved == 2 && r2.Backordered == 3 && ledger.GetBackorder("SKU1") == 3);
return failures > 0 ? 1 : 0;
