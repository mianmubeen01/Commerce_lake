"""Tests for the /health endpoint.

These tests do not need a real database: we replace the DB session
with a fake one (FastAPI "dependency override").
"""

from fastapi.testclient import TestClient

from commercelake.api.main import app
from commercelake.core.db import get_session


class FakeResult:
    def __init__(self, names):
        self._names = names

    def scalars(self):
        return iter(self._names)


class FakeSession:
    def __init__(self, names=None, fail=False):
        self.names = names or []
        self.fail = fail

    def execute(self, _query):
        if self.fail:
            raise ConnectionError("postgresql://user:secret@host/db")
        return FakeResult(self.names)


def client_with(session):
    app.dependency_overrides[get_session] = lambda: session
    return TestClient(app)


def teardown_function():
    app.dependency_overrides.clear()


def test_health_ok_when_all_schemas_exist():
    session = FakeSession(["meta", "raw", "quarantine", "staging", "warehouse", "public"])
    response = client_with(session).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_reports_missing_schemas():
    response = client_with(FakeSession(["meta", "raw"])).get("/health")
    assert response.status_code == 503
    assert response.json()["missing_schemas"] == ["quarantine", "staging", "warehouse"]


def test_health_does_not_leak_connection_details():
    response = client_with(FakeSession(fail=True)).get("/health")
    assert response.status_code == 503
    assert "secret" not in response.text
