"""Add bad rows ON PURPOSE, so we can prove that validation catches them.

Rules:
- Bad rows are ADDED (never change good rows), so the clean data stays complete.
- They are mixed in at random places, not all at the end (real data is messy).
- Every bad row is written to a manifest, so tests can check that validation
  finds exactly these rows.
"""

from __future__ import annotations

import copy
import random
from collections.abc import Callable
from decimal import Decimal

from commercelake.generator.core import Dataset, GeneratorConfig

Row = dict

# The business key of each table (used in the manifest).
PRIMARY_KEYS = {
    "orders": "order_id", "order_items": "order_item_id", "payments": "payment_id",
    "refunds": "refund_id", "customers": "customer_id", "products": "product_id",
}
Maker = Callable[[random.Random, Dataset, int], Row]


# Each maker returns ONE bad row. `n` makes generated IDs unique.
# Bad-but-new IDs use a 9xxxxx range, so they never clash with good IDs.
def _pick(rng, ds, table) -> Row:
    return copy.deepcopy(rng.choice(ds.tables[table]))


ISSUES: dict[str, dict[str, Maker]] = {
    "orders": {
        "missing_id": lambda r, d, n: {**_pick(r, d, "orders"), "order_id": ""},
        "duplicate_row": lambda r, d, n: _pick(r, d, "orders"),
        "unknown_customer": lambda r, d, n: {
            **_pick(r, d, "orders"), "order_id": f"ORD-9{n:05d}", "customer_id": "CUS-99999"},
        "invalid_date": lambda r, d, n: {
            **_pick(r, d, "orders"), "order_id": f"ORD-9{n:05d}",
            "order_date": "2026-13-45T25:61:00Z"},
        "negative_amount": lambda r, d, n: {
            **_pick(r, d, "orders"), "order_id": f"ORD-9{n:05d}",
            "discount_amount": Decimal("-15.00")},
    },
    "order_items": {
        "missing_id": lambda r, d, n: {**_pick(r, d, "order_items"), "order_item_id": ""},
        "unknown_product": lambda r, d, n: {
            **_pick(r, d, "order_items"), "order_item_id": f"ITM-9{n:06d}",
            "product_id": "PRD-99999"},
        "negative_quantity": lambda r, d, n: {
            **_pick(r, d, "order_items"), "order_item_id": f"ITM-9{n:06d}", "quantity": -2},
        "not_a_number": lambda r, d, n: {
            **_pick(r, d, "order_items"), "order_item_id": f"ITM-9{n:06d}",
            "unit_price": "abc"},
    },
    "payments": {
        "unknown_order": lambda r, d, n: {
            **_pick(r, d, "payments"), "payment_id": f"PAY-9{n:05d}", "order_id": "ORD-999999"},
        "not_a_number": lambda r, d, n: {
            **_pick(r, d, "payments"), "payment_id": f"PAY-9{n:05d}", "amount": "N/A"},
        "duplicate_row": lambda r, d, n: _pick(r, d, "payments"),
    },
    "refunds": {
        "unknown_order": lambda r, d, n: {
            **_pick(r, d, "refunds"), "refund_id": f"REF-9{n:05d}", "order_id": "ORD-999999"},
        "negative_amount": lambda r, d, n: {
            **_pick(r, d, "refunds"), "refund_id": f"REF-9{n:05d}",
            "refund_amount": Decimal("-20.00")},
    },
    "customers": {
        "missing_id": lambda r, d, n: {**_pick(r, d, "customers"), "customer_id": ""},
        "duplicate_row": lambda r, d, n: _pick(r, d, "customers"),
        "invalid_date": lambda r, d, n: {
            **_pick(r, d, "customers"), "customer_id": f"CUS-9{n:04d}",
            "created_at": "not-a-date"},
    },
    "products": {
        "missing_name": lambda r, d, n: {
            **_pick(r, d, "products"), "product_id": f"PRD-9{n:04d}", "name": ""},
        "negative_price": lambda r, d, n: {
            **_pick(r, d, "products"), "product_id": f"PRD-9{n:04d}",
            "price": Decimal("-9.99")},
    },
}


def add_bad_rows(ds: Dataset, config: GeneratorConfig) -> list[dict]:
    """Mix bad rows into `ds` (in place). Returns the manifest entries."""
    rng = random.Random(config.seed + 1)  # separate stream: clean data stays the same
    manifest: list[dict] = []
    counter = 0

    for table, makers in ISSUES.items():
        rows = ds.tables[table]
        n_bad = max(len(makers), round(len(rows) * config.bad_row_rate))
        issue_names = list(makers)

        bad: list[tuple[str, Row]] = []
        for k in range(n_bad):
            issue = issue_names[k % len(issue_names)]  # round-robin: every issue appears
            counter += 1
            bad.append((issue, makers[issue](rng, ds, counter)))

        for _issue, row in bad:
            rows.insert(rng.randint(0, len(rows)), row)

        # Row numbers are known only after all inserts. 1 = first data row in the CSV.
        positions = {id(row): i for i, row in enumerate(rows, start=1)}
        for issue, row in bad:
            manifest.append({
                "table": table,
                "issue": issue,
                "row_number": positions[id(row)],
                # For duplicate_row, the copy can land BEFORE the original row.
                # So match duplicates by key, not by row number.
                "key": row[PRIMARY_KEYS[table]],
            })

    manifest.sort(key=lambda m: (m["table"], m["row_number"]))
    return manifest
