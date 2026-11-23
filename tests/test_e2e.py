"""End-to-end tests (spec §11), all through the HTTP API, like the web app uses it.

  1. register source -> ingest -> transform -> warehouse -> dashboard
  2. incremental ingestion -> warehouse updated (no duplicates)
  3. failed ingestion -> alert -> investigate -> retry -> successful recovery
  4. invalid data -> quarantine -> quality report -> fix rule -> reprocess

Background jobs (POST /pipeline/run, /pipeline/reprocess) run inside the request
with FastAPI's TestClient, so their results can be checked right after the call.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from commercelake.api.deps import db_engine, reader_engine
from commercelake.api.main import app
from commercelake.core.config import get_api_settings, get_settings
from commercelake.core.db import reader_engine_for
from commercelake.generator.__main__ import main as generate_files
from commercelake.validation import rules

SIZE = ["--orders", "300", "--customers", "150", "--products", "60"]


@pytest.fixture
def api(db, authkit, tmp_path, monkeypatch):
    reader = reader_engine_for(db, get_settings().reader_password.get_secret_value())
    app.dependency_overrides[db_engine] = lambda: db
    app.dependency_overrides[reader_engine] = lambda: reader
    app.dependency_overrides[get_api_settings] = lambda: authkit.settings()
    monkeypatch.chdir(tmp_path)                   # landing files go here, not the repo
    c = TestClient(app)
    c.h = authkit.Headers(c, db)
    c.db = db
    c.folder = tmp_path / "shop"
    yield c
    app.dependency_overrides.clear()
    reader.dispose()


def ok(response, code=200):
    assert response.status_code == code, response.text
    return response.json()


def scalar(engine, sql):
    with engine.connect() as conn:
        return conn.scalar(text(sql))


def register(c, as_of=None):
    generate_files(["--out", str(c.folder), *SIZE] + (["--as-of", as_of] if as_of else []))
    ok(c.post("/sources", headers=c.h.admin, json={
        "name": "shop_csv", "source_type": "csv", "config": {"path": str(c.folder)}}), 201)
    assert ok(c.post("/sources/shop_csv/test", headers=c.h.operator))["ok"] is True


def load(c, mode="historical"):
    ok(c.post("/pipeline/run", headers=c.h.operator,
              json={"source": "shop_csv", "mode": mode}), 202)


# ------------------------------------------------------------------ flow 1
def test_register_ingest_transform_warehouse_dashboard(api):
    register(api)
    ok(api.put("/sources/shop_csv/ingestion", headers=api.h.operator,
               json={"datasets": None, "mode": "historical", "schedule_minutes": 60}))
    load(api)

    runs = ok(api.get("/runs", headers=api.h.viewer))
    assert len(runs) == 7 and {r["status"] for r in runs} == {"success"}
    [build] = ok(api.get("/transform-runs", headers=api.h.viewer))
    assert build["status"] == "success" and build["tests_failed"] == 0
    assert scalar(api.db, "select count(*) from warehouse.fact_orders") == 300

    sales = ok(api.get("/analytics/sales", headers=api.h.viewer,
                       params={"start": "2024-01-01", "end": "2027-12-31"}))
    assert sales["has_data"] and sales["kpis"]["total_orders"] == 300
    assert sales["kpis"]["net_revenue"] == pytest.approx(
        float(scalar(api.db, "select sum(net_revenue) from warehouse.fact_orders")))
    overview = ok(api.get("/overview", headers=api.h.viewer))
    assert overview["freshness"]["fresh"] == 7 and overview["open_alerts"] == 0


# ------------------------------------------------------------------ flow 2
def test_incremental_ingestion_updates_the_warehouse(api):
    register(api, as_of="2026-09-30")
    load(api)
    before = scalar(api.db, "select count(*) from warehouse.fact_orders")
    sept = ok(api.get("/analytics/sales", headers=api.h.viewer,
                      params={"start": "2026-10-01", "end": "2026-10-31"}))
    assert sept["kpis"]["total_orders"] == 0            # October has not happened yet

    generate_files(["--out", str(api.folder), *SIZE])    # time moves to 31 October
    load(api, "incremental")                             # mode from the request
    runs = ok(api.get("/runs", headers=api.h.viewer, params={"limit": 7}))
    assert {r["mode"] for r in runs} == {"incremental"}
    builds = ok(api.get("/transform-runs", headers=api.h.viewer))
    assert [b["status"] for b in builds] == ["success", "success"]

    after = scalar(api.db, "select count(*) from warehouse.fact_orders")
    assert after == 300 > before
    assert scalar(api.db, "select count(distinct order_id) from warehouse.fact_orders") == after
    october = ok(api.get("/analytics/sales", headers=api.h.viewer,
                         params={"start": "2026-10-01", "end": "2026-10-31"}))
    assert october["kpis"]["total_orders"] == after - before


# ------------------------------------------------------------------ flow 3
def test_failed_ingestion_alert_retry_and_recovery(api):
    register(api)
    backup = (api.folder / "payments.csv").read_text()
    (api.folder / "payments.csv").unlink()               # the source "goes down"
    load(api)

    failed = ok(api.get("/runs", headers=api.h.viewer, params={"status": "failed"}))
    assert [r["dataset"] for r in failed] == ["payments"]
    assert ok(api.get("/transform-runs", headers=api.h.viewer)) == []   # warehouse untouched

    [alert] = ok(api.get("/alerts", headers=api.h.viewer, params={"open_only": True}))
    assert alert["kind"] == "ingest_failed" and alert["ref_id"] == failed[0]["id"]

    detail = ok(api.get(f"/runs/{failed[0]['id']}", headers=api.h.viewer))   # investigate
    assert detail["failed_step"] == "ingest" and detail["error_message"]
    assert detail["retryable"] is True and detail["source_type"] == "csv"
    assert detail["checkpoint"] is None                  # nothing was committed

    (api.folder / "payments.csv").write_text(backup)     # the source is back
    result = ok(api.post(f"/runs/{failed[0]['id']}/retry", headers=api.h.operator))
    assert result["ok"] and result["transform_status"] == "success"

    detail = ok(api.get(f"/runs/{failed[0]['id']}", headers=api.h.viewer))
    assert [a["status"] for a in detail["attempts"]] == ["failed", "success"]  # history kept
    assert detail["retryable"] is False and "replaced" in detail["retry_blocked_reason"]
    again = api.post(f"/runs/{failed[0]['id']}/retry", headers=api.h.operator)
    assert again.status_code == 400 and "replaced" in again.json()["detail"]
    assert scalar(api.db, "select count(*) from warehouse.fact_payments") > 0


# ------------------------------------------------------------------ flow 4
def test_invalid_data_quarantine_quality_report_and_reprocess(api, monkeypatch):
    """A too-strict refund rule quarantines every refund; after the rule is corrected,
    reprocessing lets the records into the warehouse. Raw is never changed."""
    register(api)
    strict = rules.Contract([
        f if f.name != "refund_amount" else rules.Field("refund_amount",
                                                        rules.decimal("1000000"))
        for f in rules.CONTRACTS["refunds"].fields])
    with monkeypatch.context() as mp:
        mp.setitem(rules.CONTRACTS, "refunds", strict)
        load(api)

    [vrun] = ok(api.get("/validation-runs", headers=api.h.viewer,
                        params={"dataset": "refunds"}))
    assert vrun["rows_quarantined"] == vrun["rows_checked"] > 0     # nothing got through
    assert scalar(api.db, "select count(*) from warehouse.fact_refunds") == 0
    failed_rules = ok(api.get("/quality/results", headers=api.h.viewer,
                              params={"validation_run_id": vrun["id"], "failed_only": True}))
    assert any(r["field"] == "refund_amount" for r in failed_rules)
    bad = ok(api.get("/quarantine", headers=api.h.viewer, params={"dataset": "refunds"}))
    assert bad and bad[0]["payload"] is None             # no personal data for viewers
    assert ok(api.get("/quarantine", headers=api.h.admin,
                      params={"dataset": "refunds"}))[0]["payload"]
    raw_before = scalar(api.db, "select count(*) from raw.refunds")

    # the rule is corrected (monkeypatch undone) -> reprocess
    ok(api.post("/pipeline/reprocess", headers=api.h.operator,
                json={"source": "shop_csv", "datasets": ["refunds"]}), 202)
    latest = ok(api.get("/validation-runs", headers=api.h.viewer,
                        params={"dataset": "refunds", "limit": 1}))[0]
    assert latest["status"] == "success" and latest["rows_quarantined"] < vrun["rows_quarantined"]
    builds = ok(api.get("/transform-runs", headers=api.h.viewer))
    assert builds[0]["status"] == "success"
    assert scalar(api.db, "select count(*) from raw.refunds") == raw_before   # raw unchanged
    refunds = scalar(api.db, "select count(*) from warehouse.fact_refunds")
    assert refunds > 0 and refunds == scalar(api.db, "select count(*) from staging.stg_refunds")


# ------------------------------------------------------------------ security
def test_roles_are_enforced_on_every_new_endpoint(api):
    register(api)
    viewer, nobody = api.h.viewer, {}
    for method, path, body in [
        ("put", "/sources/shop_csv/ingestion", {"mode": "incremental"}),
        ("post", "/pipeline/reprocess", {"source": "shop_csv"}),
        ("post", "/alerts/check-freshness", None),
        ("get", "/sources/shop_csv/datasets", None),
    ]:
        call = getattr(api, method)
        kwargs = {"json": body} if body is not None else {}
        assert call(path, headers=viewer, **kwargs).status_code == 403, path
        assert call(path, headers=nobody, **kwargs).status_code == 401, path
    for path in ("/overview", "/alerts", "/analytics/options", "/sources/shop_csv"):
        assert api.get(path).status_code == 401, path


def test_invalid_api_input_is_rejected(api):
    register(api)
    assert api.post("/pipeline/run", headers=api.h.operator,
                    json={"source": "shop_csv", "datasets": ["nope"]}).status_code == 422
    assert api.post("/pipeline/run", headers=api.h.operator,
                    json={"source": "shop_csv", "mode": "sideways"}).status_code == 422
    assert api.put("/sources/shop_csv/ingestion", headers=api.h.operator,
                   json={"schedule_minutes": "often"}).status_code == 422
    assert api.get("/analytics/sales", headers=api.h.viewer,
                   params={"segment": "x" * 51}).status_code == 422
