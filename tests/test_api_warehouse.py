"""The SQL endpoint and CSV export, against a real warehouse built through the API.

Most tests here are ATTACKS: each one tries something the reader role must not
be able to do. They must fail inside Postgres, not only in our text checks,
so several of them are written to get past check_sql() on purpose.
"""

from __future__ import annotations

import csv
import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from commercelake.api.deps import db_engine, reader_engine
from commercelake.api.main import app
from commercelake.api.routers.warehouse import QueryRejected, check_sql
from commercelake.core.config import get_api_settings, get_settings
from commercelake.core.db import ReaderNotConfigured, reader_engine_for
from commercelake.generator.__main__ import main as generate_files

SIZE = ["--orders", "300", "--customers", "150", "--products", "60"]


@pytest.fixture(scope="module")
def client(engine, clean_tables, tmp_path_factory, authkit):
    """Register -> test -> pipeline + transform, all through the API. Once per module."""
    clean_tables(engine)
    reader = reader_engine_for(engine, get_settings().reader_password.get_secret_value())
    app.dependency_overrides[db_engine] = lambda: engine
    app.dependency_overrides[reader_engine] = lambda: reader
    app.dependency_overrides[get_api_settings] = lambda: authkit.settings()
    folder = tmp_path_factory.mktemp("shop")
    generate_files(["--out", str(folder), *SIZE])
    c = TestClient(app)
    h = authkit.Headers(c, engine)
    c.viewer = h.viewer          # most tests here act as a viewer
    with pytest.MonkeyPatch.context() as mp:
        mp.chdir(tmp_path_factory.mktemp("work"))   # landing files go here, not the repo
        c.post("/sources", headers=h.admin, json={
            "name": "shop_csv", "source_type": "csv", "config": {"path": str(folder)}})
        c.post("/sources/shop_csv/test", headers=h.operator)
        started = c.post("/pipeline/run", headers=h.operator,
                         json={"source": "shop_csv", "mode": "historical"})
        assert started.status_code == 202
    [build] = c.get("/transform-runs", headers=h.viewer).json()
    assert build["status"] == "success", build
    yield c
    app.dependency_overrides.clear()
    reader.dispose()


def query(client, sql, **extra):
    return client.post("/warehouse/query", headers=client.viewer, json={"sql": sql, **extra})


def refused(response, *words):
    assert response.status_code == 400, response.text
    detail = response.json()["detail"].lower()
    assert any(w in detail for w in words), detail
    return detail


# ------------------------------------------------------------------ it works
def test_tables_lists_only_staging_and_warehouse(client):
    tables = client.get("/warehouse/tables", headers=client.viewer).json()
    names = {(t["schema_name"], t["table"]) for t in tables}
    assert ("warehouse", "fact_orders") in names and ("staging", "stg_orders") in names
    assert {s for s, _ in names} == {"staging", "warehouse"}


def test_select_works_without_schema_name(client):
    body = query(client, "select count(*) as orders, sum(net_revenue) as revenue "
                         "from fact_orders;").json()
    assert body["columns"] == ["orders", "revenue"]
    assert body["rows"][0][0] == 300
    assert isinstance(body["rows"][0][1], str)      # exact Decimal, not a float
    assert body["truncated"] is False


def test_limit_and_truncated(client):
    body = query(client, "select * from warehouse.fact_orders", limit=5).json()
    assert body["row_count"] == 5 and body["truncated"] is True
    body = query(client, "with x as (select 1 as n) select n from x", limit=5).json()
    assert body["rows"] == [[1]] and body["truncated"] is False


def test_percent_signs_and_casts_are_fine(client):
    body = query(client, "select '2026-10-01'::date as d, '50%' as p "
                         "from dim_customer where email like '%@%' limit 1").json()
    assert body["rows"] == [["2026-10-01", "50%"]]


def test_csv_format(client):
    response = query(client, "select order_id, net_revenue from fact_orders order by 1",
                     limit=3, format="csv")
    lines = list(csv.reader(io.StringIO(response.text)))
    assert lines[0] == ["order_id", "net_revenue"] and len(lines) == 4
    assert response.headers["x-truncated"] == "true"


# ------------------------------------------------------------------ attacks
@pytest.mark.parametrize("table", ["raw.orders", "meta.sources", "quarantine.records",
                                   "meta.alembic_version"])
def test_cannot_read_private_schemas(client, table):
    refused(query(client, f"select * from {table}"), "permission denied")


def test_cannot_read_server_files(client):
    refused(query(client, "select pg_read_file('/etc/hostname')"), "permission denied")
    refused(query(client, "select * from pg_ls_dir('.')"), "permission denied")


@pytest.mark.parametrize("sql", [
    "insert into warehouse.dim_date (date_day) values ('2030-01-01')",
    "update warehouse.fact_orders set net_revenue = 0",
    "delete from warehouse.fact_orders",
    "drop table warehouse.fact_orders",
    "create table warehouse.evil (x int)",
    "copy warehouse.fact_orders to '/tmp/x.csv'",
])
def test_writes_are_refused(client, sql):
    refused(query(client, sql), "only select")


@pytest.mark.parametrize("sql", [
    # Each of these gets PAST check_sql (it starts with SELECT/WITH) and must be
    # stopped by Postgres itself: read-only transaction + no privileges.
    "with gone as (delete from warehouse.fact_orders returning 1) select count(*) from gone",
    "with up as (update warehouse.dim_date set year = 0 returning 1) select count(*) from up",
    "select * into warehouse.evil from warehouse.dim_date",
])
def test_writes_hidden_inside_select_fail_in_postgres(client, sql):
    # Through the API, the server-side cursor already refuses them ("declare cursor
    # must not contain data-modifying statements")...
    refused(query(client, sql), "not allowed", "must not contain", "read-only")
    assert query(client, "select count(*) from fact_orders").json()["rows"] == [[300]]


@pytest.mark.parametrize("sql", [
    "with gone as (delete from warehouse.fact_orders returning 1) select count(*) from gone",
    "update warehouse.fact_orders set net_revenue = 0",
    "create table warehouse.evil (x int)",
    "select * into warehouse.evil from warehouse.dim_date",
    "create temp table evil (x int)",
])
def test_the_reader_role_alone_cannot_write(engine, sql):
    """...but the ROLE must be safe on its own, even without the cursor or our checks:
    the statements go straight to Postgres as commercelake_reader."""
    reader = reader_engine_for(engine, get_settings().reader_password.get_secret_value())
    try:
        with reader.connect() as conn, pytest.raises(DBAPIError,
                                                     match="read-only|permission denied"):
            conn.exec_driver_sql(sql)
        # Even after it turns its own read-only mode OFF, it has no rights to write.
        with reader.connect() as conn, pytest.raises(DBAPIError, match="permission denied"):
            conn.exec_driver_sql("set default_transaction_read_only = off")
            conn.exec_driver_sql("set transaction read write")
            conn.exec_driver_sql(sql)
    finally:
        reader.dispose()


def test_one_statement_only(client):
    refused(query(client, "select 1; drop table warehouse.fact_orders"), "one statement")


def test_cannot_switch_to_the_app_user(client):
    app_user = get_settings().postgres_user
    refused(query(client, f"select set_config('role', '{app_user}', false)"),
            "permission denied")
    refused(query(client, "select * from raw.orders"), "permission denied")


def test_settings_changed_by_a_query_do_not_leak_to_the_next_query(client):
    """A query turns the timeout off for "the session". We roll back every request,
    so the next query on the same pooled connection still has the 5 second limit."""
    for _ in range(3):   # the pool has 2 connections: hit both
        query(client, "select set_config('statement_timeout', '0', false)")
    refused(query(client, "select pg_sleep(6)"), "5 seconds")


def test_long_queries_are_stopped(client):
    refused(query(client, "select pg_sleep(10)"), "5 seconds")


def test_errors_do_not_leak_secrets(client):
    detail = refused(query(client, "select * from no_such_table"), "does not exist")
    assert get_settings().reader_password.get_secret_value() not in detail


@pytest.mark.parametrize("sql, ok", [
    ("select 1", True), ("  WITH x AS (select 1) select * from x;", True),
    ("-- note\nselect 1", True), ("/* a */ select 1", True),
    ("explain select 1", False), ("select 1;;", False), ("", False), ("-- only", False),
])
def test_check_sql(sql, ok):
    if ok:
        check_sql(sql)
    else:
        with pytest.raises(QueryRejected):
            check_sql(sql)


# ------------------------------------------------------------------ CSV export
def test_export_a_table(client):
    response = client.get("/warehouse/export/warehouse/fact_orders.csv", headers=client.viewer)
    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="fact_orders.csv"'
    lines = list(csv.reader(io.StringIO(response.text)))
    assert lines[0][0] == "order_id" and len(lines) == 301        # header + 300 orders

    limited = client.get("/warehouse/export/warehouse/fact_orders.csv", headers=client.viewer,
                         params={"limit": 10})
    assert len(limited.text.strip().splitlines()) == 11


@pytest.mark.parametrize("path", [
    "/warehouse/export/warehouse/nope.csv",
    "/warehouse/export/raw/orders.csv",
    "/warehouse/export/meta/sources.csv",
    '/warehouse/export/warehouse/fact_orders";drop table x;--.csv',
    "/warehouse/export/warehouse/fact_orders%22%20--.csv",
])
def test_export_refuses_unknown_or_private_tables(client, path):
    assert client.get(path, headers=client.viewer).status_code == 404


def test_reader_not_configured_is_503(client, monkeypatch):
    def not_configured():
        raise ReaderNotConfigured("READER_PASSWORD is not set")

    monkeypatch.setattr("commercelake.api.deps.get_reader_engine", not_configured)
    saved = app.dependency_overrides.pop(reader_engine)
    try:
        response = client.get("/warehouse/tables", headers=client.viewer)
    finally:
        app.dependency_overrides[reader_engine] = saved
    assert response.status_code == 503
