"""Integration tests: dbt staging + warehouse against a real Postgres.

The main test compares the warehouse with the TRUTH: the generator's clean data.
If the warehouse is right, every count and every euro matches it exactly,
even after a historical load + an incremental load full of changed records.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from commercelake.core.models import TransformRun
from commercelake.core.sources import register_source, test_source
from commercelake.generator.__main__ import main as generate_files
from commercelake.generator.core import GeneratorConfig, generate
from commercelake.pipelines.run import run_pipeline
from commercelake.pipelines.transform import (
    TRANSFORM_LOCK_ID,
    TransformFailed,
    run_transform,
)

SIZE = ["--orders", "300", "--customers", "150", "--products", "60"]
SMALL = GeneratorConfig(n_customers=150, n_products=60, n_orders=300)


def scalar(engine, sql):
    with engine.connect() as conn:
        return conn.scalar(text(sql))


@pytest.fixture(scope="module")
def warehouse(engine, clean_tables, tmp_path_factory):
    """Load 30 Sep (historical) + build, then 31 Oct (incremental) + build. Once per module."""
    clean_tables(engine)
    folder = tmp_path_factory.mktemp("shop")
    raw_root = tmp_path_factory.mktemp("raw")
    generate_files(["--out", str(folder), *SIZE, "--as-of", "2026-09-30"])
    with Session(engine) as s:
        register_source(s, "shop_csv", "csv", {"path": str(folder)})
        assert test_source(s, "shop_csv").ok

    first = run_pipeline("shop_csv", "historical", with_transform=True,
                         engine=engine, raw_root=raw_root)
    assert first.ok, first.transform_problem or [r.problem for r in first.datasets]

    generate_files(["--out", str(folder), *SIZE])  # time moves to 31 October
    second = run_pipeline("shop_csv", "incremental", with_transform=True,
                          engine=engine, raw_root=raw_root)
    assert second.ok, second.transform_problem or [r.problem for r in second.datasets]
    return {"first": first, "second": second, "truth": generate(SMALL).tables}


# ------------------------------------------------------------------ the truth
def test_transform_runs_are_recorded(warehouse):
    for run in (warehouse["first"].transform, warehouse["second"].transform):
        assert run.status == "success"
        assert run.models_built == 19
        assert run.tests_passed > 30 and run.tests_failed == 0


@pytest.mark.parametrize("table, truth", [
    ("warehouse.dim_customer", "customers"),
    ("warehouse.dim_product", "products"),
    ("warehouse.fact_orders", "orders"),
    ("warehouse.fact_order_items", "order_items"),
    ("warehouse.fact_payments", "payments"),
    ("warehouse.fact_refunds", "refunds"),
    ("warehouse.fact_inventory_snapshot", "inventory"),
])
def test_every_table_has_exactly_the_clean_records(warehouse, engine, table, truth):
    """No bad rows, no duplicates, no missing records."""
    assert scalar(engine, f"select count(*) from {table}") == len(warehouse["truth"][truth])


def test_raw_has_several_versions_but_the_warehouse_has_one(warehouse, engine):
    raw_orders = scalar(engine, "select count(*) from raw.orders")
    assert raw_orders > len(warehouse["truth"]["orders"])     # old + new versions + bad rows
    assert scalar(engine, "select count(distinct order_id) from warehouse.fact_orders") == \
        scalar(engine, "select count(*) from warehouse.fact_orders")


def test_changed_orders_show_their_latest_version(warehouse, engine):
    """Orders refunded in October were loaded twice: the warehouse must show the refund."""
    truth = warehouse["truth"]
    refunded = defaultdict(Decimal)
    for r in truth["refunds"]:
        if r["refund_date"] >= "2026-10-01":
            refunded[r["order_id"]] += r["refund_amount"]
    october_refunds_on_old_orders = {
        o["order_id"] for o in truth["orders"]
        if o["order_id"] in refunded and o["order_date"] < "2026-10-01"}
    assert october_refunds_on_old_orders, "the test data should contain such orders"

    with engine.connect() as conn:
        rows = dict(conn.execute(text(
            "select order_id, refunded_amount from warehouse.fact_orders "
            "where order_id = any(:ids)"), {"ids": list(october_refunds_on_old_orders)}).all())
    for order_id in october_refunds_on_old_orders:
        assert rows[order_id] >= refunded[order_id], order_id


def test_money_matches_the_truth_to_the_cent(warehouse, engine):
    truth = warehouse["truth"]
    gross = defaultdict(Decimal)
    for i in truth["order_items"]:
        gross[i["order_id"]] += i["unit_price"] * i["quantity"]
    refunds = defaultdict(Decimal)
    for r in truth["refunds"]:
        refunds[r["order_id"]] += r["refund_amount"]

    expected_revenue = sum(
        (gross[o["order_id"]] - o["discount_amount"] - refunds[o["order_id"]]
         for o in truth["orders"] if o["status"] in ("completed", "processing")),
        Decimal("0"))
    expected_paid = sum((p["amount"] for p in truth["payments"] if p["status"] == "succeeded"),
                        Decimal("0"))

    assert scalar(engine, "select sum(net_revenue) from warehouse.fact_orders") == expected_revenue
    assert scalar(engine, "select sum(paid_amount) from warehouse.fact_orders") == expected_paid
    assert scalar(engine, "select sum(refund_amount) from warehouse.fact_refunds") == \
        sum((r["refund_amount"] for r in truth["refunds"]), Decimal("0"))


def test_first_orders_and_repeat_customers(warehouse, engine):
    first_orders = scalar(engine, "select count(*) from warehouse.fact_orders where is_first_order")
    buyers = len({o["customer_id"] for o in warehouse["truth"]["orders"]})
    assert first_orders == buyers                    # exactly one first order per buyer
    assert scalar(engine, "select count(*) from warehouse.dim_customer "
                          "where is_repeat_customer") > 0


def test_every_order_date_is_in_the_calendar(warehouse, engine):
    assert scalar(engine, "select min(date_day) from warehouse.dim_date") == date(2024, 1, 1)
    assert scalar(engine, "select count(*) from warehouse.fact_orders f left join "
                          "warehouse.dim_date d on d.date_day = f.order_date "
                          "where d.date_day is null") == 0


# ------------------------------------------------------------------ safety
def test_transform_is_skipped_when_a_dataset_failed(db, tmp_path):
    folder = tmp_path / "shop"
    generate_files(["--out", str(folder), *SIZE])
    with Session(db) as s:
        register_source(s, "shop_csv", "csv", {"path": str(folder)})
        assert test_source(s, "shop_csv").ok
    (folder / "products.csv").unlink()  # products will fail to load

    result = run_pipeline("shop_csv", "historical", with_transform=True,
                          engine=db, raw_root=tmp_path / "raw")
    assert not result.ok
    assert result.transform is None
    assert result.transform_problem.startswith("skipped: products")
    assert scalar(db, "select count(*) from meta.transform_runs") == 0


def test_business_rule_tests_catch_what_validation_cannot(db, tmp_path):
    """A second payment for an already-paid order: every field is valid, so it passes
    validation (which checks one record at a time). Only the dbt rule
    "paid amount = order total" sees the problem, and the transform fails."""
    folder = tmp_path / "shop"
    generate_files(["--out", str(folder), *SIZE])
    lines = (folder / "payments.csv").read_text().splitlines()
    paid = next(line for line in lines[1:] if ",succeeded," in line and line.startswith("PAY-0"))
    extra = paid.split(",")
    extra[0], extra[2] = "PAY-990001", "1.00"          # new id, small extra amount
    (folder / "payments.csv").write_text("\n".join(lines + [",".join(extra)]) + "\n")
    with Session(db) as s:
        register_source(s, "shop_csv", "csv", {"path": str(folder)})
        assert test_source(s, "shop_csv").ok

    result = run_pipeline("shop_csv", "historical", with_transform=True,
                          engine=db, raw_root=tmp_path / "raw")
    assert all(r.ok for r in result.datasets)          # validation found nothing wrong
    assert result.transform.status == "failed"
    assert result.transform.tests_failed >= 1
    assert "assert_successful_payment_matches_order_total" in result.transform_problem


def test_a_failed_transform_is_recorded(db, tmp_path):
    (tmp_path / "dbt_project.yml").write_text("name: broken\n")  # not a valid dbt project
    with pytest.raises(TransformFailed) as err:
        run_transform(engine=db, project_dir=tmp_path)
    with Session(db) as s:
        run = s.get(TransformRun, err.value.summary.transform_run_id)
        assert run.status == "failed" and run.error_message
        assert run.finished_at is not None


def test_only_one_transform_at_a_time(db):
    with db.connect() as other:
        assert other.scalar(text("select pg_try_advisory_lock(:id)"), {"id": TRANSFORM_LOCK_ID})
        try:
            with pytest.raises(TransformFailed, match="already running"):
                run_transform(engine=db)
        finally:
            other.scalar(text("select pg_advisory_unlock(:id)"), {"id": TRANSFORM_LOCK_ID})
