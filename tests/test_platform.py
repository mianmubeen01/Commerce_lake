"""Ingestion settings (UC-03), alerts (UC-16), recovery of interrupted runs,
retry + rebuild (UC-10) and the atomic warehouse swap (UC-08)."""

from __future__ import annotations

import http.server
import json
import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from commercelake.api.deps import db_engine
from commercelake.api.main import app
from commercelake.core.alerts import AlertChannel, check_freshness, raise_alert
from commercelake.core.config import get_api_settings
from commercelake.core.models import Alert, PipelineRun, Source, TransformRun, ValidationRun
from commercelake.core.sources import (
    InvalidSourceConfig,
    configure_ingestion,
    register_source,
    required_parents,
    test_source,
)
from commercelake.generator.__main__ import main as generate_files
from commercelake.pipelines.run import (
    INTERRUPTED,
    recover_interrupted_runs,
    retry_run,
    run_pipeline,
)
from commercelake.pipelines.transform import run_transform

SIZE = ["--orders", "300", "--customers", "150", "--products", "60"]


def scalar(engine, sql):
    with engine.connect() as conn:
        return conn.scalar(text(sql))


@pytest.fixture
def shop(db, tmp_path):
    folder = tmp_path / "shop"
    generate_files(["--out", str(folder), *SIZE])
    with Session(db) as s:
        register_source(s, "shop_csv", "csv", {"path": str(folder)})
        assert test_source(s, "shop_csv").ok
    return folder


@pytest.fixture
def opts(db, tmp_path):
    return {"engine": db, "raw_root": tmp_path / "raw"}


# ------------------------------------------------------------ UC-03 configure
def test_parents_are_found_through_the_whole_chain():
    assert required_parents("order_items") == {"orders", "products", "customers"}
    assert required_parents("products") == set()


def test_saved_ingestion_settings_are_used_by_the_pipeline(db, shop, opts):
    with Session(db) as s:
        src = configure_ingestion(s, "shop_csv", datasets=["orders", "customers"],
                                  mode="historical", schedule_minutes=30)
        assert src.datasets == ["customers", "orders"]     # stored parents first
        assert (src.ingest_mode, src.schedule_minutes) == ("historical", 30)

    result = run_pipeline("shop_csv", "historical", **opts)   # no datasets given
    assert [r.dataset for r in result.datasets] == ["customers", "orders"]
    assert scalar(db, "select count(*) from raw.products") == 0


def test_choosing_every_dataset_is_stored_as_all(db, shop):
    from commercelake.core.datasets import DATASETS

    with Session(db) as s:
        src = configure_ingestion(s, "shop_csv", datasets=list(reversed(DATASETS)),
                                  mode="incremental", schedule_minutes=None)
        assert src.datasets is None


@pytest.mark.parametrize("change, message", [
    ({"datasets": ["orders"]}, "Also select customers"),
    ({"datasets": ["orders", "salaries"]}, "Unknown dataset"),
    ({"datasets": []}, "at least one"),
    ({"schedule_minutes": 1}, "between 5 minutes"),
    ({"schedule_minutes": 20_000}, "between 5 minutes"),
    ({"mode": "sometimes"}, "Mode must be"),
])
def test_invalid_settings_are_rejected_and_not_saved(db, shop, change, message):
    settings = {"datasets": None, "mode": "incremental", "schedule_minutes": None} | change
    with Session(db) as s:
        with pytest.raises(InvalidSourceConfig, match=message):
            configure_ingestion(s, "shop_csv", **settings)
        s.rollback()
        src = s.scalar(select(Source))
        assert (src.datasets, src.schedule_minutes) == (None, None)


def test_a_source_must_pass_its_test_before_it_is_configured(db, tmp_path):
    with Session(db) as s:
        register_source(s, "untested", "csv", {"path": str(tmp_path)})
        with pytest.raises(InvalidSourceConfig, match="Test the connection"):
            configure_ingestion(s, "untested", datasets=None, mode="incremental",
                                schedule_minutes=None)


def test_ingestion_settings_through_the_api(db, shop, authkit):
    app.dependency_overrides[db_engine] = lambda: db
    app.dependency_overrides[get_api_settings] = lambda: authkit.settings()
    try:
        c = TestClient(app)
        h = authkit.Headers(c, db)
        body = {"datasets": ["products", "inventory"], "mode": "historical",
                "schedule_minutes": 60}
        assert c.put("/sources/shop_csv/ingestion", headers=h.viewer,
                     json=body).status_code == 403
        saved = c.put("/sources/shop_csv/ingestion", headers=h.operator, json=body)
        assert saved.status_code == 200, saved.text
        assert saved.json()["datasets"] == ["products", "inventory"]
        bad = c.put("/sources/shop_csv/ingestion", headers=h.operator,
                    json={"datasets": ["payments"]})
        assert bad.status_code == 422 and "Also select" in bad.json()["detail"]
        listed = c.get("/sources/shop_csv/datasets", headers=h.operator).json()
        assert set(listed["available"]) >= {"orders", "products"}
        assert listed["selected"] == ["products", "inventory"]
    finally:
        app.dependency_overrides.clear()


# -------------------------------------------------------------------- alerts
class Hook(http.server.BaseHTTPRequestHandler):
    received: list[dict] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers["Content-Length"])
        Hook.received.append(json.loads(self.rfile.read(length)))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def webhook():
    Hook.received = []
    server = http.server.HTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/hook"
    server.shutdown()


def test_alert_is_recorded_and_sent_to_the_webhook(db, webhook):
    alert_id = raise_alert(db, "ingest_failed", "orders failed", source="shop_csv",
                           dataset="orders", channel=AlertChannel("webhook", webhook))
    with Session(db) as s:
        alert = s.get(Alert, alert_id)
        assert (alert.channel, alert.delivered, alert.delivery_error) == ("webhook", True, None)
    assert Hook.received[0]["kind"] == "ingest_failed"
    assert Hook.received[0]["text"].startswith("[CommerceLake] CRITICAL")


def test_a_broken_webhook_never_loses_the_alert(db):
    alert_id = raise_alert(db, "transform_failed", "build failed",
                           channel=AlertChannel("webhook", "http://127.0.0.1:9/nothing"))
    with Session(db) as s:
        alert = s.get(Alert, alert_id)
        assert alert.delivered is False and alert.delivery_error


def test_secrets_never_reach_an_alert(db, monkeypatch):
    monkeypatch.setenv("SHOP_API_KEY", "super-secret-key-1234")
    alert_id = raise_alert(db, "ingest_failed", "auth with super-secret-key-1234 failed")
    with Session(db) as s:
        assert "super-secret" not in s.get(Alert, alert_id).message


def test_a_failed_load_raises_an_alert(db, shop, opts):
    (shop / "payments.csv").unlink()
    result = run_pipeline("shop_csv", "historical", **opts)
    assert not result.ok
    with Session(db) as s:
        [alert] = s.scalars(select(Alert)).all()
    assert (alert.kind, alert.dataset, alert.ref_type) == ("ingest_failed", "payments",
                                                           "pipeline_run")
    assert "checkpoint did not move" in alert.message


def test_stale_data_alerts_once_until_acknowledged(db, shop, opts):
    assert run_pipeline("shop_csv", "historical", **opts).ok
    assert check_freshness(db, max_age=timedelta(hours=1)) == []      # fresh: no alert
    with db.begin() as conn:                                           # make it 2 days old
        conn.execute(update(ValidationRun).values(
            finished_at=datetime.now(UTC) - timedelta(days=2)))

    first = check_freshness(db, max_age=timedelta(hours=24))
    assert len(first) == 7                                             # one per dataset
    assert check_freshness(db, max_age=timedelta(hours=24)) == []      # no alert storm
    with db.begin() as conn:
        conn.execute(update(Alert).where(Alert.dataset == "orders")
                     .values(acknowledged_at=datetime.now(UTC)))
    again = check_freshness(db, max_age=timedelta(hours=24))
    with Session(db) as s:
        assert [s.get(Alert, i).dataset for i in again] == ["orders"]


def test_alerts_api_list_and_acknowledge(db, authkit):
    app.dependency_overrides[db_engine] = lambda: db
    app.dependency_overrides[get_api_settings] = lambda: authkit.settings()
    try:
        c = TestClient(app)
        h = authkit.Headers(c, db)
        alert_id = raise_alert(db, "stale_data", "old", severity="warning")
        listed = c.get("/alerts?open_only=true", headers=h.viewer).json()
        assert [a["id"] for a in listed] == [alert_id]
        assert c.post(f"/alerts/{alert_id}/ack", headers=h.viewer).status_code == 403
        acked = c.post(f"/alerts/{alert_id}/ack", headers=h.operator).json()
        assert acked["acknowledged_at"] and acked["acknowledged_by_id"]
        assert c.get("/alerts?open_only=true", headers=h.viewer).json() == []
    finally:
        app.dependency_overrides.clear()


# -------------------------------------------------------- interrupted runs
def test_runs_stuck_in_running_are_marked_failed_and_retryable(db, shop, opts):
    with Session(db) as s:
        source_id = s.scalar(select(Source.id))
        old = PipelineRun(source_id=source_id, dataset="orders", mode="historical",
                          status="running", started_at=datetime.now(UTC) - timedelta(hours=3))
        young = PipelineRun(source_id=source_id, dataset="customers", mode="historical",
                            status="running")
        s.add_all([old, young, TransformRun(status="running",
                                            started_at=datetime.now(UTC) - timedelta(hours=2))])
        s.commit()
        old_id, young_id = old.id, young.id

    counts = recover_interrupted_runs(db, older_than=timedelta(minutes=60))
    assert counts == {"pipeline_runs": 1, "validation_runs": 0, "transform_runs": 1}
    with Session(db) as s:
        assert s.get(PipelineRun, old_id).status == "failed"
        assert s.get(PipelineRun, old_id).error_message == INTERRUPTED
        assert s.get(PipelineRun, young_id).status == "running"   # maybe another process
        assert s.scalar(select(Alert.kind)) == "run_interrupted"

    # the interrupted run is a normal failed run: it can be retried
    assert retry_run(old_id, **opts).ingest.status == "success"


# ------------------------------------------------------- retry + rebuild
def test_retry_rebuilds_the_warehouse_once_everything_is_good(db, shop, opts):
    backup = (shop / "refunds.csv").read_text()
    (shop / "refunds.csv").unlink()
    first = run_pipeline("shop_csv", "historical", with_transform=True, **opts)
    assert first.transform is None                         # skipped: refunds failed
    failed = next(r for r in first.datasets if r.dataset == "refunds")

    (shop / "refunds.csv").write_text(backup)              # the source is back
    result = retry_run(failed.ingest.run_id, with_transform=True, **opts)
    assert result.ok and result.transform.status == "success"
    assert scalar(db, "select count(*) from warehouse.fact_refunds") > 0


def test_retry_does_not_rebuild_while_another_dataset_is_still_broken(db, shop, opts):
    backups = {d: (shop / f"{d}.csv").read_text() for d in ("refunds", "inventory")}
    for d in backups:
        (shop / f"{d}.csv").unlink()
    first = run_pipeline("shop_csv", "historical", with_transform=True, **opts)
    refunds = next(r for r in first.datasets if r.dataset == "refunds")
    (shop / "refunds.csv").write_text(backups["refunds"])

    result = retry_run(refunds.ingest.run_id, with_transform=True, **opts)
    assert result.ok and result.transform is None
    assert "inventory" in result.transform_problem
    assert scalar(db, "select count(*) from meta.transform_runs") == 0


# ----------------------------------------------------------- atomic swap
def test_a_failed_build_leaves_the_live_warehouse_untouched(db, shop, opts):
    assert run_pipeline("shop_csv", "historical", with_transform=True, **opts).ok
    before = scalar(db, "select count(*) from warehouse.fact_payments")
    built_at = scalar(db, "select max(finished_at) from meta.transform_runs")

    # A second payment for a paid order: valid record, but breaks a dbt business test.
    lines = (shop / "payments.csv").read_text().splitlines()
    paid = next(line for line in lines[1:] if ",succeeded," in line and line.startswith("PAY-0"))
    extra = paid.split(",")
    extra[0], extra[2] = "PAY-990001", "1.00"
    (shop / "payments.csv").write_text("\n".join(lines + [",".join(extra)]) + "\n")
    second = run_pipeline("shop_csv", "historical", datasets=["payments"], **opts)
    assert second.ok

    with pytest.raises(Exception, match="failed"):
        run_transform(engine=db)
    assert scalar(db, "select count(*) from warehouse.fact_payments") == before
    assert scalar(db, "select count(*) from warehouse.fact_payments "
                      "where payment_id = 'PAY-990001'") == 0
    assert scalar(db, "select count(*) from pg_namespace where nspname like '%__build'") == 0
    assert scalar(db, "select max(finished_at) from meta.transform_runs "
                      "where status = 'success'") == built_at
    assert scalar(db, "select kind from meta.alerts order by id desc limit 1") == \
        "transform_failed"


def test_the_reader_can_still_read_after_a_swap(db, shop, opts):
    from commercelake.core.config import get_settings
    from commercelake.core.db import reader_engine_for

    assert run_pipeline("shop_csv", "historical", with_transform=True, **opts).ok
    run_transform(engine=db)                               # a second swap
    reader = reader_engine_for(db, get_settings().reader_password.get_secret_value())
    try:
        assert scalar(reader, "select count(*) from warehouse.fact_orders") == 300
        assert scalar(reader, "select count(*) from staging.stg_orders") == 300
    finally:
        reader.dispose()
