"""API tests against a real Postgres: auth, sources, runs, quality, pipeline.

The SQL endpoint and CSV export are in test_api_warehouse.py.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from commercelake.api.deps import db_engine
from commercelake.api.main import app
from commercelake.core.config import ApiSettings, get_api_settings
from commercelake.core.sources import register_source, test_source
from commercelake.generator.__main__ import main as generate_files

ADMIN = {"X-API-Key": "test-admin-key"}
VIEWER = {"X-API-Key": "test-viewer-key"}
SIZE = ["--orders", "200", "--customers", "100", "--products", "40"]


def keys(admin="test-admin-key", viewer="test-viewer-key") -> ApiSettings:
    return ApiSettings(admin_api_key=admin, viewer_api_key=viewer)


@pytest.fixture
def client(db):
    app.dependency_overrides[db_engine] = lambda: db
    app.dependency_overrides[get_api_settings] = keys
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """A generated CSV shop. Runs inside tmp_path so landing files stay out of the repo."""
    folder = tmp_path / "shop"
    generate_files(["--out", str(folder), *SIZE])
    monkeypatch.chdir(tmp_path)
    return folder


def add_tested_source(client, folder) -> None:
    body = {"name": "shop_csv", "source_type": "csv", "config": {"path": str(folder)}}
    assert client.post("/sources", json=body, headers=ADMIN).status_code == 201
    assert client.post("/sources/shop_csv/test", headers=ADMIN).json()["ok"]


# ------------------------------------------------------------------ auth
def test_health_is_public(client):
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}, {"X-API-Key": ""}])
def test_missing_or_wrong_key_is_401(client, headers):
    assert client.get("/runs", headers=headers).status_code == 401


def test_viewer_can_read_but_not_act(client):
    assert client.get("/runs", headers=VIEWER).status_code == 200
    body = {"name": "x_src", "source_type": "csv", "config": {"path": "/tmp"}}
    assert client.post("/sources", json=body, headers=VIEWER).status_code == 403
    assert client.post("/transform", headers=VIEWER).status_code == 403
    assert client.post("/pipeline/run", json={"source": "x"}, headers=VIEWER).status_code == 403


def test_no_keys_configured_means_closed_not_open(client):
    app.dependency_overrides[get_api_settings] = lambda: keys(admin=None, viewer=None)
    response = client.get("/runs")
    assert response.status_code == 503
    assert response.json()["detail"] == "API keys are not configured"
    assert client.get("/runs", headers=ADMIN).status_code == 503


def test_swagger_shows_the_api_key_header(client):
    schemes = client.get("/openapi.json").json()["components"]["securitySchemes"]
    assert schemes["APIKeyHeader"] == {"type": "apiKey", "in": "header", "name": "X-API-Key"}


# ------------------------------------------------------------------ sources
def test_register_list_and_test_a_source(client, shop):
    add_tested_source(client, shop)
    [source] = client.get("/sources", headers=VIEWER).json()
    assert source["name"] == "shop_csv" and source["status"] == "active"
    assert source["last_test_ok"] is True


def test_duplicate_source_is_409_and_unknown_is_404(client, shop):
    add_tested_source(client, shop)
    body = {"name": "shop_csv", "source_type": "csv", "config": {"path": str(shop)}}
    assert client.post("/sources", json=body, headers=ADMIN).status_code == 409
    assert client.post("/sources/nope/test", headers=ADMIN).status_code == 404


def test_bad_source_config_is_422(client):
    body = {"name": "Bad Name!", "source_type": "csv", "config": {"path": "/tmp"}}
    assert client.post("/sources", json=body, headers=ADMIN).status_code == 422


def test_source_list_hides_secret_values(client, db, monkeypatch):
    monkeypatch.setenv("SHOP_API_KEY", "super-secret-value-123")
    with Session(db) as s:
        register_source(s, "shop_api", "api", {"base_url": "http://x:8001",
                                               "api_key_env": "SHOP_API_KEY"})
    # Someone stored the VALUE instead of the name by mistake: it must still not leak.
    with db.begin() as conn:
        conn.exec_driver_sql("update meta.sources set config = config || "
                             "'{\"note\": \"key super-secret-value-123\"}'")
    response = client.get("/sources", headers=VIEWER)
    assert "super-secret-value-123" not in response.text
    assert response.json()[0]["config"]["api_key_env"] == "SHOP_API_KEY"


# ------------------------------------------------------------------ pipeline + runs
def test_pipeline_run_then_runs_and_quality(client, shop):
    add_tested_source(client, shop)
    response = client.post("/pipeline/run", headers=ADMIN, json={
        "source": "shop_csv", "mode": "historical", "with_transform": False})
    assert response.status_code == 202
    # TestClient waits for background tasks, so the runs are finished here.

    runs = client.get("/runs", headers=VIEWER, params={"limit": 500}).json()
    assert len(runs) == 7 and {r["status"] for r in runs} == {"success"}
    assert runs[0]["id"] > runs[-1]["id"]                    # newest first

    detail = client.get(f"/runs/{runs[0]['id']}", headers=VIEWER).json()
    assert detail["validation"]["status"] == "success"
    assert client.get("/runs", headers=VIEWER, params={"dataset": "orders"}).json()[0][
        "dataset"] == "orders"
    assert len(client.get("/checkpoints", headers=VIEWER).json()) == 7
    assert {f["status"] for f in client.get("/freshness", headers=VIEWER).json()} == {"fresh"}
    assert len(client.get("/validation-runs", headers=VIEWER).json()) == 7
    failed = client.get("/quality/results", headers=VIEWER,
                        params={"failed_only": True, "limit": 500}).json()
    assert failed and all(r["failed"] > 0 for r in failed)


def test_quarantine_payload_only_for_admin(client, shop):
    add_tested_source(client, shop)
    client.post("/pipeline/run", headers=ADMIN, json={
        "source": "shop_csv", "mode": "historical", "with_transform": False})

    as_viewer = client.get("/quarantine", headers=VIEWER).json()
    as_admin = client.get("/quarantine", headers=ADMIN).json()
    assert as_viewer and all(r["payload"] is None for r in as_viewer)
    assert all(r["issues"] for r in as_viewer)                # reasons are still shown
    assert all(isinstance(r["payload"], dict) for r in as_admin)


def test_pipeline_refuses_what_would_fail_invisibly(client, shop):
    """These problems happen before a run row exists, so they must be refused up front."""
    body = {"name": "shop_csv", "source_type": "csv", "config": {"path": str(shop)}}
    client.post("/sources", json=body, headers=ADMIN)
    run = {"source": "shop_csv", "mode": "historical"}
    assert client.post("/pipeline/run", json=run, headers=ADMIN).status_code == 400  # untested
    client.post("/sources/shop_csv/test", headers=ADMIN)

    incremental = {"source": "shop_csv", "mode": "incremental"}
    response = client.post("/pipeline/run", json=incremental, headers=ADMIN)
    assert response.status_code == 400 and "historical load first" in response.json()["detail"]
    bad = {"source": "shop_csv", "datasets": ["orders", "nope"]}
    assert client.post("/pipeline/run", json=bad, headers=ADMIN).status_code == 422
    unknown = {"source": "nope"}
    assert client.post("/pipeline/run", json=unknown, headers=ADMIN).status_code == 404


def test_retry(client, db, shop):
    assert client.post("/runs/999999/retry", headers=ADMIN).status_code == 404

    with Session(db) as s:
        register_source(s, "shop_csv", "csv", {"path": str(shop)})
        assert test_source(s, "shop_csv").ok
    products = shop / "products.csv"
    saved = products.read_text()
    products.unlink()
    client.post("/pipeline/run", headers=ADMIN, json={
        "source": "shop_csv", "mode": "historical", "datasets": ["products"],
        "with_transform": False})
    [failed] = client.get("/runs", headers=VIEWER, params={"status": "failed"}).json()

    products.write_text(saved)                     # the cause is fixed: retry works
    result = client.post(f"/runs/{failed['id']}/retry", headers=ADMIN).json()
    assert result["ok"] and result["validation_status"] == "success"
    again = client.post(f"/runs/{failed['id']}/retry", headers=ADMIN)
    assert again.status_code == 400 and "already replaced" in again.json()["detail"]
