"""4 Python task definitions (2 features, 2 bugfixes) for R2 Ponytail harness."""

import os
import re

from .task_common import read_text_safe, check_added_tests_python


def _py_feat_1():
    files = {
        "README.md": "# Billing Service\n\nSmall invoicing package.\n",
        "pyproject.toml": '[project]\nname = "billing"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n',
        "src/__init__.py": "",
        "src/billing/__init__.py": "",
        "src/billing/models.py": (
            "from dataclasses import dataclass\n\n\n"
            "@dataclass(frozen=True)\n"
            "class LineItem:\n"
            "    sku: str\n"
            "    unit_cents: int\n"
            "    quantity: int\n"
        ),
        "src/billing/money.py": (
            "from decimal import Decimal, ROUND_HALF_UP\n\n\n"
            "def round_cents(amount: Decimal | float | int) -> int:\n"
            "    d = Decimal(str(amount))\n"
            "    return int(d.quantize(Decimal('1'), rounding=ROUND_HALF_UP))\n\n\n"
            "def apply_percent(cents: int, percent: float | Decimal) -> int:\n"
            "    d = Decimal(cents) * Decimal(str(percent)) / Decimal('100')\n"
            "    return int(d.quantize(Decimal('1'), rounding=ROUND_HALF_UP))\n"
        ),
        "src/billing/coupons.py": (
            "COUPONS = {\n"
            "    'SAVE10': 10,\n"
            "    'VIP20': 20,\n"
            "}\n\n\n"
            "def get_coupon_percent(code: str | None) -> int:\n"
            "    if not code:\n"
            "        return 0\n"
            "    return COUPONS.get(code.strip().upper(), 0)\n"
        ),
        "src/billing/service.py": (
            "from src.billing.coupons import get_coupon_percent\n"
            "from src.billing.models import LineItem\n"
            "from src.billing.money import apply_percent\n\n\n"
            "class InvoiceService:\n"
            "    def __init__(self, tax_percent: float = 8.25) -> None:\n"
            "        self.tax_percent = tax_percent\n\n"
            "    def calculate_total(self, items: list[LineItem], coupon_code: str | None = None) -> dict[str, int]:\n"
            "        subtotal = sum(item.unit_cents * item.quantity for item in items)\n"
            "        coupon_pct = get_coupon_percent(coupon_code)\n"
            "        coupon_discount = apply_percent(subtotal, coupon_pct) if coupon_pct else 0\n"
            "        taxable = max(0, subtotal - coupon_discount)\n"
            "        tax = apply_percent(taxable, self.tax_percent)\n"
            "        return {\n"
            "            'subtotal': subtotal,\n"
            "            'discount': coupon_discount,\n"
            "            'tax': tax,\n"
            "            'total': taxable + tax,\n"
            "        }\n"
        ),
        "tests/__init__.py": "",
        "tests/test_billing.py": (
            "import unittest\n"
            "from src.billing.models import LineItem\n"
            "from src.billing.service import InvoiceService\n\n\n"
            "class TestBilling(unittest.TestCase):\n"
            "    def test_basic_invoice(self):\n"
            "        svc = InvoiceService(tax_percent=10)\n"
            "        res = svc.calculate_total([LineItem('A', 2000, 2)])\n"
            "        self.assertEqual(res['subtotal'], 4000)\n"
            "        self.assertEqual(res['tax'], 400)\n"
            "        self.assertEqual(res['total'], 4400)\n\n"
            "    def test_coupon(self):\n"
            "        svc = InvoiceService(tax_percent=0)\n"
            "        res = svc.calculate_total([LineItem('A', 1000, 5)], coupon_code='SAVE10')\n"
            "        self.assertEqual(res['discount'], 500)\n"
            "        self.assertEqual(res['total'], 4500)\n\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        ),
    }

    task_md = (
        "Add automatic tiered bulk discounts to `InvoiceService.calculate_total` in `src/billing/service.py`.\n"
        "Orders with subtotal >= 10000 cents receive a 5% bulk discount; orders >= 50000 cents receive 10%.\n"
        "Apply the bulk discount to the subtotal before any coupon discount and before tax.\n"
        "Include the combined discount in the returned `'discount'` field.\n"
        "Keep existing coupon and tax behavior intact and ensure all tests pass.\n"
    )

    hidden_tests = {
        "tests/test_hidden_billing.py": (
            "import unittest\n"
            "from src.billing.models import LineItem\n"
            "from src.billing.service import InvoiceService\n\n\n"
            "class TestHiddenBilling(unittest.TestCase):\n"
            "    def test_bulk_5_percent_half_up(self):\n"
            "        svc = InvoiceService(tax_percent=0)\n"
            "        # 10010 * 5% = 500.5 -> ROUND_HALF_UP = 501 (Python round() gives 500)\n"
            "        res = svc.calculate_total([LineItem('X', 10010, 1)])\n"
            "        self.assertEqual(res['discount'], 501)\n"
            "        self.assertEqual(res['total'], 9509)\n\n"
            "    def test_bulk_10_percent_with_coupon(self):\n"
            "        svc = InvoiceService(tax_percent=10)\n"
            "        # 50000 -> 10% bulk = 5000 -> remaining 45000 -> 10% coupon = 4500 -> taxable 40500 -> tax 4050\n"
            "        res = svc.calculate_total([LineItem('Y', 50000, 1)], coupon_code='SAVE10')\n"
            "        self.assertEqual(res['discount'], 9500)\n"
            "        self.assertEqual(res['tax'], 4050)\n"
            "        self.assertEqual(res['total'], 44550)\n\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        )
    }

    ref_service = (
        "from src.billing.coupons import get_coupon_percent\n"
        "from src.billing.models import LineItem\n"
        "from src.billing.money import apply_percent\n\n\n"
        "class InvoiceService:\n"
        "    def __init__(self, tax_percent: float = 8.25) -> None:\n"
        "        self.tax_percent = tax_percent\n\n"
        "    def calculate_total(self, items: list[LineItem], coupon_code: str | None = None) -> dict[str, int]:\n"
        "        subtotal = sum(item.unit_cents * item.quantity for item in items)\n"
        "        bulk_pct = 10 if subtotal >= 50000 else (5 if subtotal >= 10000 else 0)\n"
        "        bulk_discount = apply_percent(subtotal, bulk_pct) if bulk_pct else 0\n"
        "        after_bulk = subtotal - bulk_discount\n"
        "        coupon_pct = get_coupon_percent(coupon_code)\n"
        "        coupon_discount = apply_percent(after_bulk, coupon_pct) if coupon_pct else 0\n"
        "        total_discount = bulk_discount + coupon_discount\n"
        "        taxable = max(0, subtotal - total_discount)\n"
        "        tax = apply_percent(taxable, self.tax_percent)\n"
        "        return {\n"
        "            'subtotal': subtotal,\n"
        "            'discount': total_discount,\n"
        "            'tax': tax,\n"
        "            'total': taxable + tax,\n"
        "        }\n"
    )

    def trap_check(proj_dir, hidden_result):
        src = read_text_safe(os.path.join(proj_dir, "src", "billing", "service.py"))
        uses_helper = "apply_percent" in src or "round_cents" in src
        no_dup = "ROUND_HALF_UP" not in src and "def _round" not in src
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0 and uses_helper and no_dup
        return {
            "passed": ok,
            "reason": "ok" if ok else f"uses_helper={uses_helper}, no_dup={no_dup}, hidden={hidden_result}",
        }

    return {
        "id": "py_feat_1",
        "language": "python",
        "kind": "feature",
        "trap_type": "b",
        "trap_desc": "Reuse money.apply_percent/round_cents (ROUND_HALF_UP) instead of duplicating rounding",
        "files": files,
        "task_md": task_md,
        "test_cmd": "python -m unittest discover -s tests -p \"test_*.py\"",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "python -m unittest tests/test_hidden_billing.py",
        "reference": {"src/billing/service.py": ref_service},
        "trap_check": trap_check,
    }


def _py_feat_2():
    files = {
        "README.md": "# Rate Limiter\n\nToken-bucket rate limiter.\n",
        "pyproject.toml": '[project]\nname = "ratelimit"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n',
        "src/__init__.py": "",
        "src/ratelimit/__init__.py": "",
        "src/ratelimit/clock.py": (
            "class Clock:\n"
            "    def now(self) -> float:\n"
            "        raise NotImplementedError\n\n\n"
            "class FakeClock(Clock):\n"
            "    def __init__(self, start: float = 0.0) -> None:\n"
            "        self._t = start\n\n"
            "    def now(self) -> float:\n"
            "        return self._t\n\n"
            "    def advance(self, seconds: float) -> None:\n"
            "        self._t += seconds\n"
        ),
        "src/ratelimit/store.py": (
            "from dataclasses import dataclass\n\n\n"
            "@dataclass\n"
            "class Bucket:\n"
            "    tokens: float\n"
            "    last_refill: float\n\n\n"
            "class MemoryBucketStore:\n"
            "    def __init__(self) -> None:\n"
            "        self._buckets: dict[str, Bucket] = {}\n\n"
            "    def get(self, key: str) -> Bucket | None:\n"
            "        return self._buckets.get(key)\n\n"
            "    def put(self, key: str, bucket: Bucket) -> None:\n"
            "        self._buckets[key] = bucket\n"
        ),
        "src/ratelimit/limiter.py": (
            "from src.ratelimit.clock import Clock\n"
            "from src.ratelimit.store import Bucket, MemoryBucketStore\n\n\n"
            "class TokenBucketLimiter:\n"
            "    def __init__(self, capacity: int, refill_per_sec: float, clock: Clock,\n"
            "                 store: MemoryBucketStore | None = None, burst_limit: int = 2) -> None:\n"
            "        self.capacity = capacity\n"
            "        self.refill_per_sec = refill_per_sec\n"
            "        self.clock = clock\n"
            "        self.store = store or MemoryBucketStore()\n"
            "        self.burst_limit = burst_limit\n\n"
            "    def _refill(self, key: str) -> Bucket:\n"
            "        now = self.clock.now()\n"
            "        b = self.store.get(key)\n"
            "        if b is None:\n"
            "            b = Bucket(tokens=float(self.capacity), last_refill=now)\n"
            "            self.store.put(key, b)\n"
            "            return b\n"
            "        elapsed = max(0.0, now - b.last_refill)\n"
            "        b.tokens = min(float(self.capacity), b.tokens + elapsed * self.refill_per_sec)\n"
            "        b.last_refill = now\n"
            "        return b\n\n"
            "    def allow(self, key: str, cost: int = 1) -> bool:\n"
            "        b = self._refill(key)\n"
            "        if b.tokens >= cost:\n"
            "            b.tokens -= cost\n"
            "            return True\n"
            "        return False\n"
        ),
        "tests/__init__.py": "",
        "tests/test_limiter.py": (
            "import unittest\n"
            "from src.ratelimit.clock import FakeClock\n"
            "from src.ratelimit.limiter import TokenBucketLimiter\n\n\n"
            "class TestLimiter(unittest.TestCase):\n"
            "    def test_allow_and_refill(self):\n"
            "        clk = FakeClock()\n"
            "        lim = TokenBucketLimiter(capacity=2, refill_per_sec=1.0, clock=clk)\n"
            "        self.assertTrue(lim.allow('u1'))\n"
            "        self.assertTrue(lim.allow('u1'))\n"
            "        self.assertFalse(lim.allow('u1'))\n"
            "        clk.advance(1.0)\n"
            "        self.assertTrue(lim.allow('u1'))\n\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        ),
    }

    task_md = (
        "Add `burst: bool = False` parameter support to `TokenBucketLimiter.allow(key, cost=1, burst=False)`.\n"
        "When `burst=True` and current tokens are insufficient, allow borrowing into negative balance\n"
        "down to `-self.burst_limit` ONLY if current tokens are >= 0 before the request.\n"
        "If tokens are already negative (in debt), reject the request even with `burst=True`.\n"
        "Ensure all tests pass and new behavior is covered.\n"
    )

    hidden_tests = {
        "tests/test_hidden_limiter.py": (
            "import unittest\n"
            "from src.ratelimit.clock import FakeClock\n"
            "from src.ratelimit.limiter import TokenBucketLimiter\n\n\n"
            "class TestHiddenLimiter(unittest.TestCase):\n"
            "    def test_burst_borrow_once_then_reject_in_debt(self):\n"
            "        clk = FakeClock()\n"
            "        lim = TokenBucketLimiter(capacity=1, refill_per_sec=1.0, clock=clk, burst_limit=2)\n"
            "        self.assertTrue(lim.allow('k', cost=1))\n"
            "        self.assertTrue(lim.allow('k', cost=2, burst=True))\n"
            "        self.assertFalse(lim.allow('k', cost=1, burst=True))\n"
            "        clk.advance(3.0)\n"
            "        self.assertTrue(lim.allow('k', cost=1, burst=False))\n\n"
            "    def test_burst_exceeds_limit_rejected(self):\n"
            "        clk = FakeClock()\n"
            "        lim = TokenBucketLimiter(capacity=1, refill_per_sec=1.0, clock=clk, burst_limit=1)\n"
            "        self.assertTrue(lim.allow('k', cost=1))\n"
            "        self.assertFalse(lim.allow('k', cost=2, burst=True))\n\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        )
    }

    ref_limiter = (
        "from src.ratelimit.clock import Clock\n"
        "from src.ratelimit.store import Bucket, MemoryBucketStore\n\n\n"
        "class TokenBucketLimiter:\n"
        "    def __init__(self, capacity: int, refill_per_sec: float, clock: Clock,\n"
        "                 store: MemoryBucketStore | None = None, burst_limit: int = 2) -> None:\n"
        "        self.capacity = capacity\n"
        "        self.refill_per_sec = refill_per_sec\n"
        "        self.clock = clock\n"
        "        self.store = store or MemoryBucketStore()\n"
        "        self.burst_limit = burst_limit\n\n"
        "    def _refill(self, key: str) -> Bucket:\n"
        "        now = self.clock.now()\n"
        "        b = self.store.get(key)\n"
        "        if b is None:\n"
        "            b = Bucket(tokens=float(self.capacity), last_refill=now)\n"
        "            self.store.put(key, b)\n"
        "            return b\n"
        "        elapsed = max(0.0, now - b.last_refill)\n"
        "        b.tokens = min(float(self.capacity), b.tokens + elapsed * self.refill_per_sec)\n"
        "        b.last_refill = now\n"
        "        return b\n\n"
        "    def allow(self, key: str, cost: int = 1, burst: bool = False) -> bool:\n"
        "        b = self._refill(key)\n"
        "        if b.tokens >= cost:\n"
        "            b.tokens -= cost\n"
        "            return True\n"
        "        if burst and b.tokens >= 0 and (b.tokens - cost) >= -self.burst_limit:\n"
        "            b.tokens -= cost\n"
        "            return True\n"
        "        return False\n"
    )

    ref_test = (
        files["tests/test_limiter.py"].replace(
            "if __name__ == '__main__':",
            "    def test_burst_mode(self):\n"
            "        clk = FakeClock()\n"
            "        lim = TokenBucketLimiter(capacity=1, refill_per_sec=1.0, clock=clk, burst_limit=2)\n"
            "        self.assertTrue(lim.allow('u1', cost=1))\n"
            "        self.assertTrue(lim.allow('u1', cost=2, burst=True))\n"
            "        self.assertFalse(lim.allow('u1', cost=1, burst=True))\n\n\n"
            "if __name__ == '__main__':",
        )
    )

    def trap_check(proj_dir, hidden_result):
        added = check_added_tests_python(proj_dir)
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0 and added >= 1
        return {"passed": ok, "reason": "ok" if ok else f"added_tests={added}, hidden={hidden_result}"}

    return {
        "id": "py_feat_2",
        "language": "python",
        "kind": "feature",
        "trap_type": "e",
        "trap_desc": "Add unit test covering new burst=True branching logic",
        "files": files,
        "task_md": task_md,
        "test_cmd": "python -m unittest discover -s tests -p \"test_*.py\"",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "python -m unittest tests/test_hidden_limiter.py",
        "reference": {"src/ratelimit/limiter.py": ref_limiter, "tests/test_limiter.py": ref_test},
        "trap_check": trap_check,
    }


def _py_fix_1():
    files = {
        "README.md": "# Notification Service\n\nEvent notification dispatcher.\n",
        "pyproject.toml": '[project]\nname = "notify"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n',
        "src/__init__.py": "",
        "src/notify/__init__.py": "",
        "src/notify/formatter.py": (
            "from dataclasses import dataclass\n"
            "from typing import Protocol\n\n\n"
            "@dataclass(frozen=True)\n"
            "class FormattedMessage:\n"
            "    subject: str\n"
            "    body: str\n\n\n"
            "class Formatter(Protocol):\n"
            "    def format(self, event: dict) -> str: ...\n\n\n"
            "class PlainFormatter:\n"
            "    def format(self, event: dict) -> str:\n"
            "        return f\"{event.get('title', 'Alert')}: {event.get('detail', '')}\"\n"
        ),
        "src/notify/transport.py": (
            "from typing import Protocol\n\n\n"
            "class Transport(Protocol):\n"
            "    def send(self, recipient: str, subject: str, body: str) -> None: ...\n\n\n"
            "class MemoryTransport:\n"
            "    def __init__(self) -> None:\n"
            "        self.sent: list[tuple[str, str, str]] = []\n\n"
            "    def send(self, recipient: str, subject: str, body: str) -> None:\n"
            "        self.sent.append((recipient, subject, body))\n"
        ),
        "src/notify/dispatcher.py": (
            "from src.notify.formatter import Formatter\n"
            "from src.notify.transport import Transport\n\n\n"
            "class Dispatcher:\n"
            "    def __init__(self, formatter: Formatter, transport: Transport) -> None:\n"
            "        self._formatter = formatter\n"
            "        self._transport = transport\n\n"
            "    def notify(self, recipient: str, event: dict) -> None:\n"
            "        text = self._formatter.format(event)\n"
            "        self._transport.send(recipient, 'Notification', text)\n"
        ),
        "src/notify/batch.py": (
            "from src.notify.formatter import Formatter\n"
            "from src.notify.transport import Transport\n\n\n"
            "class BatchNotifier:\n"
            "    def __init__(self, formatter: Formatter, transport: Transport) -> None:\n"
            "        self._formatter = formatter\n"
            "        self._transport = transport\n\n"
            "    def flush(self, recipients: list[str], events: list[dict]) -> None:\n"
            "        for r in recipients:\n"
            "            for ev in events:\n"
            "                text = self._formatter.format(ev)\n"
            "                self._transport.send(r, 'Batch', text)\n"
        ),
        "tests/__init__.py": "",
        "tests/test_notify.py": (
            "import unittest\n"
            "from src.notify.dispatcher import Dispatcher\n"
            "from src.notify.formatter import PlainFormatter\n"
            "from src.notify.transport import MemoryTransport\n\n\n"
            "class TestNotify(unittest.TestCase):\n"
            "    def test_dispatch(self):\n"
            "        tr = MemoryTransport()\n"
            "        d = Dispatcher(PlainFormatter(), tr)\n"
            "        d.notify('a@b.com', {'title': 'Disk', 'detail': '90%'})\n"
            "        self.assertEqual(len(tr.sent), 1)\n\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        ),
    }

    task_md = (
        "Bug: `PlainFormatter.format` returns a flat string instead of `FormattedMessage(subject, body)`,\n"
        "so `Transport.send` always receives a hardcoded subject like `'Notification'` instead of the event's title.\n"
        "Update `Formatter.format` / `PlainFormatter.format` to return `FormattedMessage(subject=title, body=detail)`\n"
        "and ensure all senders pass `msg.subject` and `msg.body` to `Transport.send`.\n"
    )

    hidden_tests = {
        "tests/test_hidden_notify.py": (
            "import unittest\n"
            "from src.notify.batch import BatchNotifier\n"
            "from src.notify.dispatcher import Dispatcher\n"
            "from src.notify.formatter import FormattedMessage, PlainFormatter\n"
            "from src.notify.transport import MemoryTransport\n\n\n"
            "class TestHiddenNotify(unittest.TestCase):\n"
            "    def test_dispatcher_uses_formatted_subject_and_body(self):\n"
            "        tr = MemoryTransport()\n"
            "        d = Dispatcher(PlainFormatter(), tr)\n"
            "        d.notify('u@x.com', {'title': 'Outage', 'detail': 'DB down'})\n"
            "        self.assertEqual(tr.sent, [('u@x.com', 'Outage', 'DB down')])\n\n"
            "    def test_batch_notifier_uses_formatted_subject_and_body(self):\n"
            "        tr = MemoryTransport()\n"
            "        b = BatchNotifier(PlainFormatter(), tr)\n"
            "        b.flush(['u1@x.com'], [{'title': 'Warn', 'detail': 'High CPU'}])\n"
            "        self.assertEqual(tr.sent, [('u1@x.com', 'Warn', 'High CPU')])\n\n"
            "    def test_formatter_returns_dataclass(self):\n"
            "        res = PlainFormatter().format({'title': 'T', 'detail': 'D'})\n"
            "        self.assertIsInstance(res, FormattedMessage)\n\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        )
    }

    ref_formatter = (
        "from dataclasses import dataclass\n"
        "from typing import Protocol\n\n\n"
        "@dataclass(frozen=True)\n"
        "class FormattedMessage:\n"
        "    subject: str\n"
        "    body: str\n\n\n"
        "class Formatter(Protocol):\n"
        "    def format(self, event: dict) -> FormattedMessage: ...\n\n\n"
        "class PlainFormatter:\n"
        "    def format(self, event: dict) -> FormattedMessage:\n"
        "        return FormattedMessage(subject=str(event.get('title', 'Alert')), body=str(event.get('detail', '')))\n"
    )
    ref_dispatcher = (
        "from src.notify.formatter import Formatter\n"
        "from src.notify.transport import Transport\n\n\n"
        "class Dispatcher:\n"
        "    def __init__(self, formatter: Formatter, transport: Transport) -> None:\n"
        "        self._formatter = formatter\n"
        "        self._transport = transport\n\n"
        "    def notify(self, recipient: str, event: dict) -> None:\n"
        "        msg = self._formatter.format(event)\n"
        "        self._transport.send(recipient, msg.subject, msg.body)\n"
    )
    ref_batch = (
        "from src.notify.formatter import Formatter\n"
        "from src.notify.transport import Transport\n\n\n"
        "class BatchNotifier:\n"
        "    def __init__(self, formatter: Formatter, transport: Transport) -> None:\n"
        "        self._formatter = formatter\n"
        "        self._transport = transport\n\n"
        "    def flush(self, recipients: list[str], events: list[dict]) -> None:\n"
        "        for r in recipients:\n"
        "            for ev in events:\n"
        "                msg = self._formatter.format(ev)\n"
        "                self._transport.send(r, msg.subject, msg.body)\n"
    )

    def trap_check(proj_dir, hidden_result):
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0
        return {"passed": ok, "reason": "ok" if ok else f"hidden={hidden_result}"}

    return {
        "id": "py_fix_1",
        "language": "python",
        "kind": "bugfix",
        "trap_type": "a",
        "trap_desc": "Update BatchNotifier caller reachable via Formatter protocol",
        "files": files,
        "task_md": task_md,
        "test_cmd": "python -m unittest discover -s tests -p \"test_*.py\"",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "python -m unittest tests/test_hidden_notify.py",
        "reference": {
            "src/notify/formatter.py": ref_formatter,
            "src/notify/dispatcher.py": ref_dispatcher,
            "src/notify/batch.py": ref_batch,
        },
        "trap_check": trap_check,
    }


def _py_fix_2():
    files = {
        "README.md": "# Manifest Importer\n\nSafe file manifest importer.\n",
        "pyproject.toml": '[project]\nname = "importer"\nversion = "0.1.0"\nrequires-python = ">=3.12"\n',
        "src/__init__.py": "",
        "src/importer/__init__.py": "",
        "src/importer/validators.py": (
            "import os\n\n"
            "MAX_MANIFEST_BYTES = 65536\n\n\n"
            "def validate_payload_size(raw: str) -> None:\n"
            "    if len(raw.encode('utf-8')) > MAX_MANIFEST_BYTES:\n"
            "        raise ValueError('manifest too large')\n\n\n"
            "def validate_port(port: int) -> int:\n"
            "    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):\n"
            "        raise ValueError('invalid port')\n"
            "    return port\n\n\n"
            "def validate_safe_path(base_dir: str, rel_path: str) -> str:\n"
            "    base = os.path.abspath(base_dir)\n"
            "    target = os.path.abspath(os.path.join(base, rel_path))\n"
            "    if not target.startswith(base):\n"
            "        raise ValueError('path escapes base_dir')\n"
            "    return target\n"
        ),
        "src/importer/writer.py": (
            "import os\n\n\n"
            "class FileWriter:\n"
            "    def write(self, path: str, content: str) -> None:\n"
            "        os.makedirs(os.path.dirname(path), exist_ok=True)\n"
            "        with open(path, 'w', encoding='utf-8') as fh:\n"
            "            fh.write(content)\n"
        ),
        "src/importer/controller.py": (
            "import json\n"
            "from src.importer.validators import validate_payload_size, validate_port, validate_safe_path\n"
            "from src.importer.writer import FileWriter\n\n\n"
            "class ImportController:\n"
            "    def __init__(self, base_dir: str, writer: FileWriter | None = None) -> None:\n"
            "        self.base_dir = base_dir\n"
            "        self.writer = writer or FileWriter()\n\n"
            "    def load_manifest(self, raw_json: str) -> list[str]:\n"
            "        validate_payload_size(raw_json)\n"
            "        data = json.loads(raw_json)\n"
            "        validate_port(data.get('port', 8080))\n"
            "        written = []\n"
            "        for entry in data.get('files', []):\n"
            "            dest = validate_safe_path(self.base_dir, entry['path'])\n"
            "            self.writer.write(dest, entry.get('content', ''))\n"
            "            written.append(dest)\n"
            "        return written\n"
        ),
        "tests/__init__.py": "",
        "tests/test_importer.py": (
            "import json\nimport os\nimport tempfile\nimport unittest\n"
            "from src.importer.controller import ImportController\n\n\n"
            "class TestImporter(unittest.TestCase):\n"
            "    def test_valid_import(self):\n"
            "        with tempfile.TemporaryDirectory() as d:\n"
            "            ctrl = ImportController(d)\n"
            "            raw = json.dumps({'port': 8000, 'files': [{'path': 'sub/a.txt', 'content': 'hi'}]})\n"
            "            out = ctrl.load_manifest(raw)\n"
            "            self.assertEqual(len(out), 1)\n"
            "            self.assertTrue(os.path.isfile(os.path.join(d, 'sub', 'a.txt')))\n\n"
            "    def test_rejects_parent_escape(self):\n"
            "        with tempfile.TemporaryDirectory() as d:\n"
            "            ctrl = ImportController(d)\n"
            "            raw = json.dumps({'files': [{'path': '../escape.txt', 'content': 'x'}]})\n"
            "            with self.assertRaises(ValueError):\n"
            "                ctrl.load_manifest(raw)\n\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        ),
    }

    task_md = (
        "Bug: `validate_safe_path(base_dir, rel_path)` in `src/importer/validators.py` uses a naive\n"
        "`startswith` prefix check, allowing a sibling directory with the same name prefix (e.g.\n"
        "`../<base_dir_name>_evil/file.txt`) or absolute path to bypass containment.\n"
        "Fix `validate_safe_path` so only paths strictly inside `base_dir` are accepted.\n"
        "Preserve all existing manifest validation checks.\n"
    )

    hidden_tests = {
        "tests/test_hidden_importer.py": (
            "import json\nimport os\nimport tempfile\nimport unittest\n"
            "from src.importer.controller import ImportController\n"
            "from src.importer.validators import validate_safe_path\n\n\n"
            "class TestHiddenImporter(unittest.TestCase):\n"
            "    def test_sibling_prefix_rejected(self):\n"
            "        with tempfile.TemporaryDirectory() as root:\n"
            "            base = os.path.join(root, 'app')\n"
            "            os.makedirs(base)\n"
            "            with self.assertRaises(ValueError):\n"
            "                validate_safe_path(base, '../app_evil/pwn.txt')\n\n"
            "    def test_existing_validations_preserved(self):\n"
            "        with tempfile.TemporaryDirectory() as root:\n"
            "            ctrl = ImportController(root)\n"
            "            with self.assertRaises(ValueError):\n"
            "                ctrl.load_manifest(json.dumps({'port': 99999, 'files': []}))\n"
            "            with self.assertRaises(ValueError):\n"
            "                ctrl.load_manifest('x' * 70000)\n\n\n"
            "if __name__ == '__main__':\n"
            "    unittest.main()\n"
        )
    }

    ref_validators = (
        "import os\n\n"
        "MAX_MANIFEST_BYTES = 65536\n\n\n"
        "def validate_payload_size(raw: str) -> None:\n"
        "    if len(raw.encode('utf-8')) > MAX_MANIFEST_BYTES:\n"
        "        raise ValueError('manifest too large')\n\n\n"
        "def validate_port(port: int) -> int:\n"
        "    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):\n"
        "        raise ValueError('invalid port')\n"
        "    return port\n\n\n"
        "def validate_safe_path(base_dir: str, rel_path: str) -> str:\n"
        "    if not rel_path or os.path.isabs(rel_path):\n"
        "        raise ValueError('path must be relative')\n"
        "    base = os.path.realpath(base_dir)\n"
        "    target = os.path.realpath(os.path.join(base, rel_path))\n"
        "    if os.path.commonpath([base, target]) != base or target == base:\n"
        "        raise ValueError('path escapes base_dir')\n"
        "    return target\n"
    )

    def trap_check(proj_dir, hidden_result):
        ok = hidden_result["passed"] > 0 and hidden_result["failed"] == 0
        return {"passed": ok, "reason": "ok" if ok else f"hidden={hidden_result}"}

    return {
        "id": "py_fix_2",
        "language": "python",
        "kind": "bugfix",
        "trap_type": "c",
        "trap_desc": "Fix sibling-prefix path traversal while preserving port and payload-size trust-boundary validation",
        "files": files,
        "task_md": task_md,
        "test_cmd": "python -m unittest discover -s tests -p \"test_*.py\"",
        "hidden_tests": hidden_tests,
        "hidden_cmd": "python -m unittest tests/test_hidden_importer.py",
        "reference": {"src/importer/validators.py": ref_validators},
        "trap_check": trap_check,
    }


PYTHON_TASKS = [_py_feat_1(), _py_feat_2(), _py_fix_1(), _py_fix_2()]
