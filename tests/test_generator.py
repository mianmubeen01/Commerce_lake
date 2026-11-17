"""Tests for the synthetic data generator.

We test RULES (things that must always be true), not exact values,
so the tests keep working if we tune the generator later.
"""

import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal

import pytest

from commercelake.generator.__main__ import main
from commercelake.generator.bad_rows import add_bad_rows
from commercelake.generator.core import GeneratorConfig, generate

SMALL = GeneratorConfig(n_customers=150, n_products=40, n_orders=600)


@pytest.fixture(scope="module")
def clean():
    """Clean data only (no bad rows). Built once for all tests in this file."""
    return generate(SMALL).tables


def ts(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


# ------------------------------------------------------------- repeatability
def test_same_seed_gives_same_files(tmp_path):
    main(["--out", str(tmp_path / "a"), "--orders", "300"])
    main(["--out", str(tmp_path / "b"), "--orders", "300"])
    for f in (tmp_path / "a").iterdir():
        assert f.read_bytes() == (tmp_path / "b" / f.name).read_bytes(), f.name


def test_different_seed_gives_different_data():
    other = generate(GeneratorConfig(seed=7, n_customers=150, n_products=40, n_orders=600))
    assert other.tables["orders"] != generate(SMALL).tables["orders"]


# ------------------------------------------------------------ business rules
def test_ids_are_unique(clean):
    keys = {"orders": "order_id", "order_items": "order_item_id", "payments": "payment_id",
            "refunds": "refund_id", "customers": "customer_id", "products": "product_id"}
    for table, key in keys.items():
        ids = [r[key] for r in clean[table]]
        assert len(ids) == len(set(ids)), table


def test_all_references_exist(clean):
    customers = {c["customer_id"] for c in clean["customers"]}
    products = {p["product_id"] for p in clean["products"]}
    orders = {o["order_id"] for o in clean["orders"]}
    assert {o["customer_id"] for o in clean["orders"]} <= customers
    assert {i["product_id"] for i in clean["order_items"]} <= products
    assert {i["order_id"] for i in clean["order_items"]} == orders  # every order has items
    assert {p["order_id"] for p in clean["payments"]} <= orders
    assert {r["order_id"] for r in clean["refunds"]} <= orders


def test_orders_come_after_customer_signup(clean):
    signup = {c["customer_id"]: ts(c["created_at"]) for c in clean["customers"]}
    for o in clean["orders"]:
        assert ts(o["order_date"]) >= signup[o["customer_id"]]


def test_order_ids_grow_with_time(clean):
    dates = [o["order_date"] for o in clean["orders"]]
    assert dates == sorted(dates)


def test_successful_payment_equals_items_minus_discount(clean):
    gross = defaultdict(Decimal)
    for i in clean["order_items"]:
        gross[i["order_id"]] += i["unit_price"] * i["quantity"]
    discount = {o["order_id"]: o["discount_amount"] for o in clean["orders"]}

    paid = [p for p in clean["payments"] if p["status"] == "succeeded"]
    assert paid
    for p in paid:
        assert p["amount"] == gross[p["order_id"]] - discount[p["order_id"]]


def test_refund_never_exceeds_payment(clean):
    paid = {p["order_id"]: p["amount"] for p in clean["payments"] if p["status"] == "succeeded"}
    for r in clean["refunds"]:
        assert Decimal("0") < r["refund_amount"] <= paid[r["order_id"]]
        assert r["order_id"] in paid  # only paid orders get refunds


def test_nothing_happens_after_the_end_date():
    """Small configs put orders in the last minutes of the end date: their payments
    must not land after it."""
    for seed in range(5):
        config = GeneratorConfig(seed=seed, n_customers=150, n_products=40, n_orders=600)
        tables = generate(config).tables
        end = f"{config.end_date.isoformat()}T23:59:59Z"
        assert all(p["payment_date"] <= end for p in tables["payments"]), seed
        assert all(o["updated_at"] <= end for o in tables["orders"]), seed


def test_updated_at_is_never_before_created(clean):
    for o in clean["orders"]:
        assert ts(o["updated_at"]) >= ts(o["order_date"])


def test_repeat_customers_exist(clean):
    per_customer = Counter(o["customer_id"] for o in clean["orders"])
    repeaters = sum(1 for n in per_customer.values() if n > 1)
    assert repeaters > 0
    assert max(per_customer.values()) >= 5  # some loyal customers


# ------------------------------------------------------------------ bad rows
def test_bad_rows_are_added_not_changed():
    ds = generate(SMALL)
    before = {t: list(rows) for t, rows in ds.tables.items()}
    manifest = add_bad_rows(ds, SMALL)

    for table, rows in ds.tables.items():
        added = sum(1 for m in manifest if m["table"] == table)
        assert len(rows) == len(before[table]) + added
        # Every original good row is still there, in the same order.
        good = [r for r in rows if any(r is b for b in before[table])]
        assert good == before[table]


def test_manifest_row_numbers_point_at_bad_rows(tmp_path):
    main(["--out", str(tmp_path), "--orders", "300"])
    manifest = json.loads((tmp_path / "_manifest.json").read_text())
    lines = (tmp_path / "orders.csv").read_text().splitlines()

    for m in manifest["bad_rows"]:
        if m["table"] == "orders" and m["issue"] == "missing_id":
            assert lines[m["row_number"]].startswith(",")  # empty order_id column


def test_every_issue_type_appears():
    ds = generate(SMALL)
    manifest = add_bad_rows(ds, SMALL)
    from commercelake.generator.bad_rows import ISSUES
    found = {(m["table"], m["issue"]) for m in manifest}
    expected = {(t, i) for t, issues in ISSUES.items() for i in issues}
    assert found == expected


def test_bad_rate_zero_writes_clean_data(tmp_path):
    main(["--out", str(tmp_path), "--orders", "200", "--bad-rate", "0"])
    manifest = json.loads((tmp_path / "_manifest.json").read_text())
    assert manifest["bad_rows"] == []
