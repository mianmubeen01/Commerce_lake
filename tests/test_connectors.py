"""Connector tests. No database needed: the mock API runs in-process."""

import csv
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from commercelake.connectors import (
    ApiConnector,
    AuthenticationFailed,
    CsvConnector,
    SourceUnavailable,
    validate_config,
)
from commercelake.generator.core import GeneratorConfig
from commercelake.mock_api.main import MockState, create_app

SMALL = GeneratorConfig(n_customers=150, n_products=60, n_orders=300)


def csv_rows(folder, dataset):
    with open(folder / f"{dataset}.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture
def mock_state(shop_key):
    return MockState(api_key=shop_key)


@pytest.fixture
def api(mock_state):
    """An ApiConnector talking to the mock API in memory (no network)."""
    client = TestClient(create_app(mock_state, SMALL))
    return ApiConnector("http://testserver", "SHOP_API_KEY", page_size=50,
                        client=client, sleep=lambda s: None)


# ------------------------------------------------------------------- CSV
def test_csv_reads_every_row_in_batches(source_files):
    connector = CsvConnector(source_files, batch_size=100)
    batches = list(connector.extract("orders"))
    expected = csv_rows(source_files, "orders")

    assert [len(b.records) for b in batches][:-1] == [100] * (len(batches) - 1)
    assert [r for b in batches for r in b.records] == expected
    assert [p for b in batches for p in b.positions] == list(range(1, len(expected) + 1))


def test_csv_positions_match_the_generator_manifest(source_files):
    manifest = json.loads((source_files / "_manifest.json").read_text())
    rows = {p: r for b in CsvConnector(source_files).extract("orders")
            for p, r in zip(b.positions, b.records, strict=True)}
    for m in manifest["bad_rows"]:
        if m["table"] == "orders" and m["issue"] == "missing_id":
            assert rows[m["row_number"]]["order_id"] == ""


def test_csv_since_returns_only_newer_rows(source_files):
    since = "2026-09-01T00:00:00Z"
    got = [r for b in CsvConnector(source_files).extract("orders", since=since) for r in b.records]
    assert got and all(r["updated_at"] >= since for r in got)


def test_csv_missing_folder_fails_connection_test(tmp_path):
    result = CsvConnector(tmp_path / "nope").test_connection()
    assert not result.ok and "not found" in result.message.lower()


def test_csv_missing_file_raises(tmp_path):
    with pytest.raises(SourceUnavailable):
        list(CsvConnector(tmp_path).extract("orders"))


# ------------------------------------------------------------------- API
def test_api_reads_all_pages_without_gaps_or_overlaps(api, source_files):
    batches = list(api.extract("orders"))
    records = [r for b in batches for r in b.records]
    positions = [p for b in batches for p in b.positions]

    assert len(records) == len(csv_rows(source_files, "orders"))
    assert positions == list(range(1, len(records) + 1))
    assert batches[0].location == "orders?page=1"


def test_api_and_csv_return_the_same_records(api, source_files):
    """Same generator behind both sources. The API sends typed JSON (ints, strings),
    CSV sends only text, so compare as text and ignore order."""
    def as_text(rows):
        return sorted(json.dumps({k: str(v) for k, v in r.items()}, sort_keys=True)
                      for r in rows)

    for dataset in ["orders", "order_items", "payments"]:
        from_api = [r for b in api.extract(dataset) for r in b.records]
        assert as_text(from_api) == as_text(csv_rows(source_files, dataset)), dataset


@pytest.mark.parametrize("page_size", [1, 7, 300, 1000])
def test_api_page_edges(mock_state, page_size):
    """Exact page multiples and tiny pages are where off-by-one bugs hide."""
    client = TestClient(create_app(mock_state, SMALL))
    connector = ApiConnector("http://testserver", "SHOP_API_KEY", page_size=page_size,
                             client=client, sleep=lambda s: None)
    total = client.get("/datasets", headers={"X-API-Key": mock_state.api_key}).json()
    expected = {d["name"]: d["total"] for d in total["datasets"]}["refunds"]
    assert sum(len(b.records) for b in connector.extract("refunds")) == expected


def test_api_since_filter(api):
    since = "2026-09-01T00:00:00Z"
    got = [r for b in api.extract("orders", since=since) for r in b.records]
    assert got and all(r["updated_at"] >= since for r in got)  # inclusive boundary


def test_since_boundary_is_inclusive_in_both_connectors(api, source_files):
    """A record exactly AT the checkpoint must be read again, never skipped."""
    rows = [r for b in CsvConnector(source_files).extract("orders") for r in b.records]
    at = sorted(r["updated_at"] for r in rows if r["order_id"])[-1]  # the newest real value
    from_csv = [r for b in CsvConnector(source_files).extract("orders", since=at)
                for r in b.records]
    from_api = [r for b in api.extract("orders", since=at) for r in b.records]
    assert any(r["updated_at"] == at for r in from_csv)
    assert any(r["updated_at"] == at for r in from_api)


def test_api_wrong_key_is_an_authentication_failure(api, monkeypatch):
    monkeypatch.setenv("SHOP_API_KEY", "wrong-key")
    result = api.test_connection()
    assert not result.ok and "Authentication failed" in result.message
    with pytest.raises(AuthenticationFailed):
        list(api.extract("orders"))


def test_api_that_reports_down_fails_the_connection_test(api, mock_state):
    """The API answers, but says it is down: that is NOT a passing test."""
    mock_state.down = True
    result = api.test_connection()
    assert not result.ok and "reports status 'down'" in result.message


def test_api_outage_fails_after_retries_and_hides_the_key(api, mock_state, shop_key):
    mock_state.down = True
    with pytest.raises(SourceUnavailable) as err:
        list(api.extract("orders"))
    assert "after 3 attempts" in str(err.value)
    assert shop_key not in str(err.value)


def test_api_retries_temporary_errors_then_succeeds(shop_key):
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] <= 2:
            return httpx.Response(503)
        return httpx.Response(200, json={"data": [{"order_id": "ORD-1"}], "has_more": False})

    waits = []
    connector = ApiConnector(
        "http://shop", "SHOP_API_KEY",
        client=httpx.Client(base_url="http://shop", transport=httpx.MockTransport(handler)),
        sleep=waits.append,
    )
    records = [r for b in connector.extract("orders") for r in b.records]
    assert records == [{"order_id": "ORD-1"}]
    assert waits == [1.0, 2.0]  # exponential backoff


def test_api_network_error_is_source_unavailable(shop_key):
    def handler(request):
        raise httpx.ConnectError("connection refused")

    connector = ApiConnector(
        "http://shop", "SHOP_API_KEY", max_attempts=2,
        client=httpx.Client(base_url="http://shop", transport=httpx.MockTransport(handler)),
        sleep=lambda s: None,
    )
    assert not connector.test_connection().ok
    with pytest.raises(SourceUnavailable, match="network error"):
        list(connector.extract("orders"))


# ---------------------------------------------------------------- config
def test_config_rejects_a_secret_value():
    with pytest.raises(ValueError):
        validate_config("api", {"base_url": "http://x", "api_key_env": "K",
                                "api_key": "plain-text-secret"})


def test_config_rejects_credentials_in_url():
    with pytest.raises(ValueError, match="credentials"):
        validate_config("api", {"base_url": "http://user:pass@host", "api_key_env": "K"})


def test_config_fills_defaults():
    assert validate_config("csv", {"path": "data"}) == {"path": "data", "batch_size": 1000}
