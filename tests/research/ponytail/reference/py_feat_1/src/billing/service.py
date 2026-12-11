from src.billing.coupons import get_coupon_percent
from src.billing.models import LineItem
from src.billing.money import apply_percent


class InvoiceService:
    def __init__(self, tax_percent: float = 8.25) -> None:
        self.tax_percent = tax_percent

    def calculate_total(self, items: list[LineItem], coupon_code: str | None = None) -> dict[str, int]:
        subtotal = sum(item.unit_cents * item.quantity for item in items)
        bulk_pct = 10 if subtotal >= 50000 else (5 if subtotal >= 10000 else 0)
        bulk_discount = apply_percent(subtotal, bulk_pct) if bulk_pct else 0
        after_bulk = subtotal - bulk_discount
        coupon_pct = get_coupon_percent(coupon_code)
        coupon_discount = apply_percent(after_bulk, coupon_pct) if coupon_pct else 0
        total_discount = bulk_discount + coupon_discount
        taxable = max(0, subtotal - total_discount)
        tax = apply_percent(taxable, self.tax_percent)
        return {
            'subtotal': subtotal,
            'discount': total_discount,
            'tax': tax,
            'total': taxable + tax,
        }
