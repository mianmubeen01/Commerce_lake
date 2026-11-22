"""API tests against a real Postgres: roles, sources, runs, quality, pipeline.

Login itself (tokens, refresh, lockout, user management) is in test_auth.py.
The SQL endpoint and CSV export are in test_api_warehouse.py.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from commercelake.api.deps import db_engine
from commercelake.api.main import app
from commercelake.core.config import get_api_settings
from commercelake.core.sources import register_source, test_source
from commercelake.generator.__main__ import main as generate_files

SIZE = ["--orders", "200", "--customers", "100", "--products", "40"]


@pytest.fixture
def client(db, authkit):
    app.dependency_overrides[db_engine] = lambda: db
    app.dependency_overrides[get_api_settings] = lambda: authkit.settings()
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def h(client, db, authkit):
    """Logged-in headers: h.admin, h.operator, h.viewer."""
    return authkit.Headers(client, db)


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """A generated CSV shop. Runs inside tmp_path so landing files stay out of the repo."""
    folder = tmp_path / "shop"
    generate_files(["--out", str(folder), *SIZE])
    monkeypatch.chdir(tmp_path)
    return folder


def add_tested_source(client, h, folder) -> None:
    body = {"name": "shop_csv", "source_type": "csv", "config": {"path": str(folder)}}
    assert client.post("/sources", json=body, headers=h.admin).status_code == 201
    assert client.post("/sources/shop_csv/test", headers=h.operator).json()["ok"]


# ------------------------------------------------------------------ roles
def test_health_is_public(client):
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer nonsense"},
                                     {"Authorization": "Basic YWRtaW46eA=="}])
def test_no_or_bad_token_is_401(client, headers):
    response = client.get("/runs", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_viewer_can_read_but_not_act(client, h):
    assert client.get("/runs", headers=h.viewer).status_code == 200
    assert client.post("/transform", headers=h.viewer).status_code == 403
    assert client.post("/pipeline/run", json={"source": "x"}, headers=h.viewer).status_code == 403
    assert client.post("/sources/x/test", headers=h.viewer).status_code == 403
    assert client.get("/users", headers=h.viewer).status_code == 403


def test_operator_can_run_but_not_manage(client, h):
    assert client.post("/transform", headers=h.operator).status_code == 202
    body = {"name": "x_src", "source_type": "csv", "config": {"path": "/tmp"}}
    assert client.post("/sources", json=body, headers=h.operator).status_code == 403
    assert client.get("/users", headers=h.operator).status_code == 403
    assert client.post("/users", headers=h.operator, json={
        "email": "new@example.com", "full_name": "New", "role": "admin"}).status_code == 403


@pytest.mark.parametrize("secret", [
    None, "too-short", "change-me-to-a-long-random-value-at-least-32-chars"])
def test_no_usable_jwt_secret_means_closed_not_open(client, h, authkit, secret):
    app.dependency_overrides[get_api_settings] = lambda: authkit.settings(jwt_secret=secret)
    assert client.get("/runs", headers=h.admin).status_code == 503
    login = client.post("/auth/login", json={"email": "admin@example.com",
                                             "password": authkit.PASSWORD})
    assert login.status_code == 503


def test_swagger_shows_the_bearer_scheme(client):
    schemes = client.get("/openapi.json").json()["components"]["securitySchemes"]
    assert schemes["HTTPBearer"] == {"type": "http", "scheme": "bearer"}


# ------------------------------------------------------------------ sources
def test_register_list_and_test_a_source(client, h, shop):
    add_tested_source(client, h, shop)
    [source] = client.get("/sources", headers=h.viewer).json()
    assert source["name"] == "shop_csv" and source["status"] == "active"
    assert source["last_test_ok"] is True


def test_duplicate_source_is_409_and_unknown_is_404(client, h, shop):
    add_tested_source(client, h, shop)
    body = {"name": "shop_csv", "source_type": "csv", "config": {"path": str(shop)}}
    assert client.post("/sources", json=body, headers=h.admin).status_code == 409
    assert client.post("/sources/nope/test", headers=h.admin).status_code == 404


def test_bad_source_config_is_422(client, h):
    body = {"name": "Bad Name!", "source_type": "csv", "config": {"path": "/tmp"}}
    assert client.post("/sources", json=body, headers=h.admin).status_code == 422


def test_source_list_hides_secret_values(client, h, db, monkeypatch):
    monkeypatch.setenv("SHOP_API_KEY", "super-secret-value-123")
    with Session(db) as s:
        register_source(s, "shop_api", "api", {"base_url": "http://x:8001",
                                               "api_key_env": "SHOP_API_KEY"})
    # Someone stored the VALUE instead of the name by mistake: it must still not leak.
    with db.begin() as conn:
        conn.exec_driver_sql("update meta.sources set config = config || "
                             "'{\"note\": \"key super-secret-value-123\"}'")
    response = client.get("/sources", headers=h.viewer)
    assert "super-secret-value-123" not in response.text
    assert response.json()[0]["config"]["api_key_env"] == "SHOP_API_KEY"


# ------------------------------------------------------------------ pipeline + runs
def test_pipeline_run_then_runs_and_quality(client, h, shop):
    add_tested_source(client, h, shop)
    response = client.post("/pipeline/run", headers=h.admin, json={
        "source": "shop_csv", "mode": "historical", "with_transform": False})
    assert response.status_code == 202
    # TestClient waits for background tasks, so the runs are finished here.

    runs = client.get("/runs", headers=h.viewer, params={"limit": 500}).json()
    assert len(runs) == 7 and {r["status"] for r in runs} == {"success"}
    assert runs[0]["id"] > runs[-1]["id"]                    # newest first

    detail = client.get(f"/runs/{runs[0]['id']}", headers=h.viewer).json()
    assert detail["validation"]["status"] == "success"
    assert client.get("/runs", headers=h.viewer, params={"dataset": "orders"}).json()[0][
        "dataset"] == "orders"
    assert len(client.get("/checkpoints", headers=h.viewer).json()) == 7
    assert {f["status"] for f in client.get("/freshness", headers=h.viewer).json()} == {"fresh"}
    assert len(client.get("/validation-runs", headers=h.viewer).json()) == 7
    failed = client.get("/quality/results", headers=h.viewer,
                        params={"failed_only": True, "limit": 500}).json()
    assert failed and all(r["failed"] > 0 for r in failed)


def test_quarantine_payload_only_for_admin(client, h, shop):
    add_tested_source(client, h, shop)
    client.post("/pipeline/run", headers=h.admin, json={
        "source": "shop_csv", "mode": "historical", "with_transform": False})

    as_viewer = client.get("/quarantine", headers=h.viewer).json()
    as_admin = client.get("/quarantine", headers=h.admin).json()
    assert as_viewer and all(r["payload"] is None for r in as_viewer)
    assert all(r["issues"] for r in as_viewer)                # reasons are still shown
    assert all(isinstance(r["payload"], dict) for r in as_admin)


def test_pipeline_refuses_what_would_fail_invisibly(client, h, shop):
    """These problems happen before a run row exists, so they must be refused up front."""
    body = {"name": "shop_csv", "source_type": "csv", "config": {"path": str(shop)}}
    client.post("/sources", json=body, headers=h.admin)
    run = {"source": "shop_csv", "mode": "historical"}
    assert client.post("/pipeline/run", json=run, headers=h.admin).status_code == 400  # untested
    client.post("/sources/shop_csv/test", headers=h.admin)

    incremental = {"source": "shop_csv", "mode": "incremental"}
    response = client.post("/pipeline/run", json=incremental, headers=h.admin)
    assert response.status_code == 400 and "historical load first" in response.json()["detail"]
    bad = {"source": "shop_csv", "datasets": ["orders", "nope"]}
    assert client.post("/pipeline/run", json=bad, headers=h.admin).status_code == 422
    unknown = {"source": "nope"}
    assert client.post("/pipeline/run", json=unknown, headers=h.admin).status_code == 404


def test_retry(client, h, db, shop):
    assert client.post("/runs/999999/retry", headers=h.admin).status_code == 404

    with Session(db) as s:
        register_source(s, "shop_csv", "csv", {"path": str(shop)})
        assert test_source(s, "shop_csv").ok
    products = shop / "products.csv"
    saved = products.read_text()
    products.unlink()
    client.post("/pipeline/run", headers=h.admin, json={
        "source": "shop_csv", "mode": "historical", "datasets": ["products"],
        "with_transform": False})
    [failed] = client.get("/runs", headers=h.viewer, params={"status": "failed"}).json()

    products.write_text(saved)                     # the cause is fixed: retry works
    result = client.post(f"/runs/{failed['id']}/retry", headers=h.admin).json()
    assert result["ok"] and result["validation_status"] == "success"
    again = client.post(f"/runs/{failed['id']}/retry", headers=h.admin)
    assert again.status_code == 400 and "already replaced" in again.json()["detail"]
