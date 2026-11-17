"""Validation rules, written as data: one "contract" per dataset.

A contract lists each field and what it must look like. The engine
(engine.py) applies the contracts. To change a rule, change this file only.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any


@dataclass(frozen=True)
class Check:
    """A named check. `fn` returns None if the value is OK, else a short problem text."""
    rule: str                                  # e.g. "decimal>=0", shown in quality reports
    fn: Callable[[Any], str | None]


@dataclass(frozen=True)
class Field:
    name: str
    check: Check | None = None     # format/type check, runs only when a value is present
    required: bool = True          # empty or missing -> "required" issue
    references: str | None = None  # dataset whose business key this value must match


@dataclass(frozen=True)
class Contract:
    fields: list[Field] = field(default_factory=list)

    @property
    def parents(self) -> list[str]:
        """Datasets that must be validated before this one (for reference checks)."""
        return sorted({f.references for f in self.fields if f.references})


# ------------------------------------------------------------------ checks
def text(pattern: str | None = None) -> Check:
    regex = re.compile(pattern) if pattern else None

    def fn(value):
        if regex and not regex.fullmatch(str(value)):
            return f"does not match pattern {pattern}"
        return None
    return Check(f"pattern {pattern}" if pattern else "text", fn)


def decimal(min_value: str = "0", exclusive: bool = False) -> Check:
    """Money and amounts. Parsed as Decimal (exact), never float."""
    low = Decimal(min_value)
    op = ">" if exclusive else ">="

    def fn(value):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return "not a number"
        if not number.is_finite():
            return "not a number"
        if number < low or (exclusive and number == low):
            return f"must be {op} {min_value}"
        return None
    return Check(f"decimal{op}{min_value}", fn)


def integer(min_value: int = 0) -> Check:
    def fn(value):
        try:
            # int("2.5") fails on purpose: a quantity of 2.5 is a data error.
            number = int(str(value))
        except ValueError:
            return "not a whole number"
        if number < min_value:
            return f"must be >= {min_value}"
        return None
    return Check(f"integer>={min_value}", fn)


# Allowed clock difference between the source and us.
FUTURE_TOLERANCE = timedelta(days=1)


def timestamp() -> Check:
    """ISO 8601 with a timezone, e.g. 2026-10-31T14:05:00Z, and not in the future.

    The future check matters for incremental loading: a record dated 2099 would
    otherwise move the checkpoint to 2099 and every real record after it is skipped.
    """
    def fn(value):
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return "not a valid timestamp"
        if parsed.tzinfo is None:
            return "timestamp has no timezone"
        if parsed > datetime.now(UTC) + FUTURE_TOLERANCE:
            return "timestamp is in the future"
        return None
    return Check("timestamp", fn)


def iso_date() -> Check:
    def fn(value):
        try:
            date.fromisoformat(str(value))
        except ValueError:
            return "not a valid date (YYYY-MM-DD)"
        return None
    return Check("date", fn)


def one_of(*allowed: str) -> Check:
    allowed_set = set(allowed)

    def fn(value):
        return None if str(value) in allowed_set else f"not one of: {', '.join(allowed)}"
    return Check("allowed values", fn)


EMAIL = text(r"[^@\s]+@[^@\s]+\.[^@\s]+")


# --------------------------------------------------------------- contracts
CONTRACTS: dict[str, Contract] = {
    "products": Contract([
        Field("product_id", text(r"PRD-\d+")),
        Field("name"),
        Field("category"),
        Field("brand"),
        Field("price", decimal("0", exclusive=True)),
        Field("created_at", timestamp()),
        Field("updated_at", timestamp()),
    ]),
    "customers": Contract([
        Field("customer_id", text(r"CUS-\d+")),
        Field("name"),
        Field("email", EMAIL, required=False),
        Field("segment", one_of("consumer", "business", "vip")),
        Field("country", text(r"[A-Z]{2}")),
        Field("city", required=False),
        Field("created_at", timestamp()),
        Field("updated_at", timestamp()),
    ]),
    "orders": Contract([
        Field("order_id", text(r"ORD-\d+")),
        Field("customer_id", references="customers"),
        Field("order_date", timestamp()),
        Field("status", one_of("pending", "processing", "completed", "cancelled")),
        Field("currency", one_of("EUR")),
        Field("discount_amount", decimal("0")),
        Field("updated_at", timestamp()),
    ]),
    "order_items": Contract([
        Field("order_item_id", text(r"ITM-\d+")),
        Field("order_id", references="orders"),
        Field("product_id", references="products"),
        Field("quantity", integer(1)),
        Field("unit_price", decimal("0")),
        Field("created_at", timestamp()),
    ]),
    "payments": Contract([
        Field("payment_id", text(r"PAY-\d+")),
        Field("order_id", references="orders"),
        Field("amount", decimal("0")),
        Field("method", one_of("card", "paypal", "bank_transfer")),
        Field("status", one_of("succeeded", "failed", "refunded")),
        Field("payment_date", timestamp()),
        Field("updated_at", timestamp()),
    ]),
    "refunds": Contract([
        Field("refund_id", text(r"REF-\d+")),
        Field("order_id", references="orders"),
        Field("refund_amount", decimal("0", exclusive=True)),
        Field("reason", one_of("damaged", "wrong_item", "not_as_described", "changed_mind")),
        Field("status", one_of("completed", "pending")),
        Field("refund_date", timestamp()),
        Field("updated_at", timestamp()),
    ]),
    "inventory": Contract([
        Field("product_id", references="products"),
        Field("available_quantity", integer(0)),
        Field("snapshot_date", iso_date()),
    ]),
}
