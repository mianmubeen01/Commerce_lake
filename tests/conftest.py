"""Shared test setup.

Integration tests use a SEPARATE database, "<your db>_test", on the same
Postgres server (make up). It is created and migrated automatically, and
emptied before every test, so your real data is never touched.
If Postgres is not reachable, integration tests are skipped (not failed).
"""

from __future__ import annotations

import argparse

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from commercelake.core.config import get_settings
from commercelake.core.datasets import DATASETS
from commercelake.generator.__main__ import main as generate_files


def _test_db_url() -> str:
    url = make_url(get_settings().database_url)
    return url.set(database=f"{url.database}_test").render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def engine():
    test_url = _test_db_url()
    server_url = make_url(test_url).set(database="postgres")
    try:
        admin = create_engine(server_url, isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            name = make_url(test_url).database
            exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name})
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{name}"'))
        admin.dispose()
    except Exception as exc:  # no database running -> skip, don't fail
        pytest.skip(f"PostgreSQL not reachable ({type(exc).__name__}); run `make up` first")

    cfg = Config("alembic.ini")
    cfg.cmd_opts = argparse.Namespace(x=[f"db_url={test_url}"])
    command.upgrade(cfg, "head")

    eng = create_engine(test_url)
    yield eng
    eng.dispose()


def empty_all_tables(engine) -> None:
    """Empty every table the pipeline writes (dbt rebuilds its own tables)."""
    raw = ", ".join(f"raw.{name}" for name in DATASETS)
    with engine.begin() as conn:
        conn.execute(text(
            f"TRUNCATE {raw}, quarantine.records, meta.quality_results, "
            "meta.validation_runs, meta.checkpoints, meta.pipeline_runs, meta.sources, "
            "meta.transform_runs, meta.alerts, meta.refresh_tokens, meta.audit_log, meta.users "
            "RESTART IDENTITY CASCADE"))


@pytest.fixture(scope="session")
def clean_tables():
    """The cleanup function itself, for fixtures that are not per-test (scope="module")."""
    return empty_all_tables


@pytest.fixture
def db(engine):
    """Empty all CommerceLake tables before each integration test."""
    empty_all_tables(engine)
    return engine


@pytest.fixture(scope="session")
def source_files(tmp_path_factory):
    """A small generated dataset (with bad rows) shared by all tests."""
    out = tmp_path_factory.mktemp("source_csv")
    generate_files(["--out", str(out), "--orders", "300", "--customers", "150",
                    "--products", "60"])
    return out


@pytest.fixture
def shop_key(monkeypatch):
    key = "test-shop-key-123456"
    monkeypatch.setenv("SHOP_API_KEY", key)
    return key


def pytest_collection_modifyitems(items):
    """Any test that uses the database is automatically marked 'integration',
    so `pytest -m "not integration"` runs only the fast tests."""
    for item in items:
        if "engine" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.integration)


# ---------------------------------------------------------------- API login helpers
TEST_JWT_SECRET = "test-jwt-secret-" + "x" * 40
PASSWORD = "Correct-Horse-Battery-9"


def api_settings(**changes):
    from commercelake.core.config import ApiSettings

    return ApiSettings(**({"jwt_secret": TEST_JWT_SECRET} | changes))


def make_user(engine, role: str, email: str | None = None, password: str = PASSWORD,
              must_change_password: bool = False):
    from commercelake.core.auth import create_user

    with Session(engine, expire_on_commit=False) as s:
        return create_user(s, email=email or f"{role}@example.com", full_name=role.title(),
                           role=role, password=password,
                           must_change_password=must_change_password)


def login(client, email: str, password: str = PASSWORD) -> dict[str, str]:
    """Log in through the API and return the Authorization header."""
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


class Headers:
    """Authorization headers for one user of each role: h.admin, h.operator, h.viewer."""

    def __init__(self, client, engine) -> None:
        for role in ("admin", "operator", "viewer"):
            make_user(engine, role)
            setattr(self, role, login(client, f"{role}@example.com"))


@pytest.fixture(scope="session")
def authkit():
    """Login helpers for API tests (tests cannot import from conftest.py)."""
    import types

    return types.SimpleNamespace(settings=api_settings, make_user=make_user, login=login,
                                 Headers=Headers, PASSWORD=PASSWORD)
