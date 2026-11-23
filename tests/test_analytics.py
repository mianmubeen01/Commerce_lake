"""Sales + customer analytics (UC-11, UC-12) and report exports (UC-14), through the API.

The rule tested everywhere here: a dashboard number must equal the same number
computed straight from the warehouse facts with plain SQL ("metrics match the
underlying SQL results"), and an export must contain exactly what is displayed.
"""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from commercelake.api.deps import db_engine, reader_engine
from commercelake.api.main import app
from commercelake.core.config import get_api_settings, get_settings
from commercelake.core.db import reader_engine_for
from commercelake.generator.__main__ import main as generate_files

SIZE = ["--orders", "300", "--customers", "150", "--products", "60"]


@pytest.fixture(scope="module")
def client(engine, clean_tables, tmp_path_factory, authkit):
    clean_tables(engine)
    reader = reader_engine_for(engine, get_settings().reader_password.get_secret_value())
    app.dependency_overrides[db_engine] = lambda: engine
    app.dependency_overrides[reader_engine] = lambda: reader
    app.dependency_overrides[get_api_settings] = lambda: authkit.settings()
    folder = tmp_path_factory.mktemp("shop")
    generate_files(["--out", str(folder), *SIZE])
    c = TestClient(app)
    h = authkit.Headers(c, engine)
    c.h = h
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(tmp_path_factory.mktemp("work"))
        c.post("/sources", headers=h.admin, json={
            "name": "shop_csv", "source_type": "csv", "config": {"path": str(folder)}})
        c.post("/sources/shop_csv/test", headers=h.operator)
        assert c.post("/pipeline/run", headers=h.operator,
                      json={"source": "shop_csv", "mode": "historical"}).status_code == 202
    c.engine = engine
    yield c
    app.dependency_overrides.clear()
    reader.dispose()


def sql(engine, query, **params):
    with engine.connect() as conn:
        return conn.execute(text(query), params).one()


def get(client, path, **params):
    response = client.get(path, headers=client.h.viewer, params=params)
    assert response.status_code == 200, response.text
    return response.json()


ALL = {"start": "2024-01-01", "end": "2027-12-31"}


# ------------------------------------------------------------------- sales
def test_sales_kpis_match_the_warehouse(client):
    body = get(client, "/analytics/sales", **ALL)
    k = body["kpis"]
    orders, gross, discounts, refunds, net, revenue_orders = sql(client.engine, """
        select count(*),
               sum(gross_amount) filter (where status in ('completed', 'processing')),
               sum(discount_amount) filter (where status in ('completed', 'processing')),
               sum(refunded_amount) filter (where status in ('completed', 'processing')),
               sum(net_revenue),
               count(*) filter (where status in ('completed', 'processing'))
        from warehouse.fact_orders""")
    assert body["has_data"] is True
    assert k["total_orders"] == orders == 300
    assert k["gross_revenue"] == pytest.approx(float(gross))
    assert k["discounts"] == pytest.approx(float(discounts))
    assert k["refunds"] == pytest.approx(float(refunds))
    assert k["net_revenue"] == pytest.approx(float(net))
    # the documented formula holds exactly
    assert k["gross_revenue"] - k["discounts"] - k["refunds"] == pytest.approx(k["net_revenue"])
    assert k["average_order_value"] == pytest.approx(round(float(net) / revenue_orders, 2))


def test_series_and_breakdowns_add_up_to_the_kpis(client):
    body = get(client, "/analytics/sales", grain="week", **ALL)
    k = body["kpis"]
    assert sum(p["orders"] for p in body["series"]) == k["total_orders"]
    assert sum(p["net_revenue"] for p in body["series"]) == pytest.approx(k["net_revenue"])
    assert sum(s["orders"] for s in body["by_status"]) == k["total_orders"]
    assert sum(s["net_revenue"] for s in body["by_segment"]) == pytest.approx(k["net_revenue"])
    periods = [date.fromisoformat(p["period"]) for p in body["series"]]
    assert all(p.isoweekday() == 1 for p in periods)        # weeks start on Monday
    assert periods == sorted(periods)


def test_revenue_by_product_matches_order_lines(client):
    body = get(client, "/analytics/sales", **ALL)
    top = body["top_products"][0]
    (expected,) = sql(client.engine, """
        select sum(line_amount) from warehouse.fact_order_items
        where product_id = :p and order_status in ('completed', 'processing')""",
                      p=top["product_id"])
    assert top["item_revenue"] == pytest.approx(float(expected))
    revenues = [p["item_revenue"] for p in body["top_products"]]
    assert revenues == sorted(revenues, reverse=True) and len(revenues) <= 10


def test_default_period_is_the_last_90_days_with_data(client):
    body = get(client, "/analytics/sales")
    (newest,) = sql(client.engine, "select max(order_date) from warehouse.fact_orders")
    assert body["filters"]["end"] == newest.isoformat()
    assert body["filters"]["start"] == (newest - timedelta(days=89)).isoformat()


def test_period_and_segment_filters(client):
    options = get(client, "/analytics/options")
    assert options["segments"] == ["business", "consumer", "vip"]
    segment = "vip"
    body = get(client, "/analytics/sales", segment=segment, start="2026-01-01",
               end="2026-06-30")
    (orders, net) = sql(client.engine, """
        select count(*), coalesce(sum(o.net_revenue), 0) from warehouse.fact_orders o
        join warehouse.dim_customer c using (customer_id)
        where c.segment = :s and o.order_date between '2026-01-01' and '2026-06-30'""",
                        s=segment)
    assert body["kpis"]["total_orders"] == orders
    assert body["kpis"]["net_revenue"] == pytest.approx(float(net))
    assert {s["segment"] for s in body["by_segment"]} <= {segment}


def test_previous_period_has_the_same_length(client):
    body = get(client, "/analytics/sales", start="2026-07-01", end="2026-07-31")
    (orders,) = sql(client.engine, "select count(*) from warehouse.fact_orders "
                                   "where order_date between '2026-05-31' and '2026-06-30'")
    assert body["previous"]["total_orders"] == orders


def test_empty_period_gives_a_clear_empty_state(client):
    body = get(client, "/analytics/sales", start="2024-01-01", end="2024-01-02")
    assert body["has_data"] is False
    assert body["kpis"]["total_orders"] == 0 and body["kpis"]["average_order_value"] == 0
    assert body["series"] == [] and body["top_products"] == []


@pytest.mark.parametrize("params, word", [
    ({"start": "2026-05-01", "end": "2026-04-01"}, "before"),
    ({"grain": "year"}, "grain"),
    ({"start": "not-a-date"}, "date"),
])
def test_bad_filters_are_readable_errors(client, params, word):
    response = client.get("/analytics/sales", headers=client.h.viewer, params=params)
    assert response.status_code == 422
    assert word in response.text.lower()


# --------------------------------------------------------------- customers
def test_customer_kpis_follow_the_documented_rules(client):
    start, end = "2026-08-01", "2026-10-31"
    k = get(client, "/analytics/customers", start=start, end=end)["kpis"]
    active, new, returning, repeat = sql(client.engine, """
        with active as (
            select distinct customer_id from warehouse.fact_orders
            where status <> 'cancelled' and order_date between :s and :e
        )
        select (select count(*) from active),
               (select count(*) from warehouse.dim_customer
                 where first_order_date between :s and :e),
               (select count(*) from active a join warehouse.dim_customer c using (customer_id)
                 where c.first_order_date < :s),
               (select count(*) from active a where (
                   select count(*) from warehouse.fact_orders o
                   where o.customer_id = a.customer_id and o.status <> 'cancelled'
                     and o.order_date <= :e) >= 2)""",
                                         s=date.fromisoformat(start), e=date.fromisoformat(end))
    assert (k["active_customers"], k["new_customers"], k["returning_customers"]) == \
        (active, new, returning)
    assert k["new_customers"] + k["returning_customers"] == k["active_customers"]
    assert k["repeat_purchase_rate"] == pytest.approx(repeat / active, abs=1e-4)
    (total,) = sql(client.engine, "select count(*) from warehouse.dim_customer "
                                  "where signup_date <= :e", e=date.fromisoformat(end))
    assert k["total_customers"] == total


def test_cohorts_start_at_full_retention(client):
    body = get(client, "/analytics/customers", **ALL)
    assert body["cohorts"], "the test data has cohorts"
    for cohort in body["cohorts"]:
        first = cohort["months"][0]
        assert first["offset"] == 0 and first["retention_rate"] == 1.0
        assert all(0 <= m["retention_rate"] <= 1 for m in cohort["months"])
    (customers_with_orders,) = sql(client.engine, "select count(*) from warehouse.dim_customer "
                                                  "where cohort_month is not null")
    assert sum(c["cohort_size"] for c in body["cohorts"]) == customers_with_orders


def test_monthly_new_customers_sum_to_period_new_customers(client):
    body = get(client, "/analytics/customers", start="2026-01-01", end="2026-12-31")
    assert sum(m["new_customers"] for m in body["monthly"]) == body["kpis"]["new_customers"]


# ------------------------------------------------------------------ exports
def read_csv(response):
    lines = list(csv.reader(io.StringIO(response.text)))
    return lines[0], lines[1], lines[2:]


def test_export_matches_the_dashboard_and_its_filters(client):
    params = {"start": "2026-01-01", "end": "2026-10-31", "segment": "consumer",
              "grain": "month"}
    shown = get(client, "/analytics/sales", **params)["series"]
    response = client.get("/analytics/export/sales_by_period.csv", headers=client.h.viewer,
                          params=params)
    assert response.status_code == 200
    assert "sales_by_period_2026-01-01_2026-10-31_consumer.csv" in \
        response.headers["content-disposition"]
    info, header, rows = read_csv(response)
    assert info[:4] == ["# report", "sales_by_period", "start", "2026-01-01"]
    assert "consumer" in info
    assert header == ["period", "orders", "revenue_orders", "gross_revenue", "discounts",
                      "refunds", "net_revenue"]
    assert len(rows) == len(shown)
    for row, item in zip(rows, shown, strict=True):
        assert row[0] == item["period"] and int(row[1]) == item["orders"]
        assert float(row[6]) == pytest.approx(item["net_revenue"])


@pytest.mark.parametrize("report", ["top_products", "customers_monthly", "cohorts",
                                    "top_customers", "sales_kpis", "customer_kpis"])
def test_every_report_exports(client, report):
    response = client.get(f"/analytics/export/{report}.csv", headers=client.h.viewer,
                          params=ALL)
    assert response.status_code == 200, response.text
    _, header, rows = read_csv(response)
    assert header and rows


def test_unknown_report_is_404(client):
    response = client.get("/analytics/export/salaries.csv", headers=client.h.viewer)
    assert response.status_code == 404 and "Known:" in response.text


def test_analytics_needs_a_login(client):
    assert client.get("/analytics/sales").status_code == 401
    assert client.get("/analytics/export/top_products.csv").status_code == 401


def test_overview_summarises_the_platform(client):
    body = get(client, "/overview")
    assert body["sources"] == {"total": 1, "healthy": 1}
    assert body["runs_24h"]["success"] == 7 and body["runs_24h"]["failed"] == 0
    assert body["last_transform"]["status"] == "success"
    assert body["quality"]["rows_quarantined"] > 0          # the generator's bad rows
    assert 0.9 < body["quality"]["valid_rate"] < 1
