"""Integration tests: sources + historical ingestion against a real Postgres.

Run `make up` first; these are skipped if the database is not reachable.
"""

import argparse
import csv
import json
from functools import partial

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from commercelake.connectors import ApiConnector, build_connector
from commercelake.core.datasets import DATASETS
from commercelake.core.models import RAW_TABLES, Checkpoint, PipelineRun, Source
from commercelake.core.sources import (
    DuplicateSource,
    InvalidSourceConfig,
    SourceError,
    register_source,
    test_source,
)
from commercelake.generator.core import GeneratorConfig
from commercelake.mock_api.main import MockState, create_app
from commercelake.pipelines.ingest import IngestionFailed, record_hash, run_ingestion

SMALL = GeneratorConfig(n_customers=150, n_products=60, n_orders=300)


def csv_count(folder, dataset):
    with open(folder / f"{dataset}.csv", newline="", encoding="utf-8") as fh:
        return sum(1 for _ in csv.DictReader(fh))


def add_csv_source(engine, folder, name="shop_csv", tested=True):
    with Session(engine) as s:
        register_source(s, name, "csv", {"path": str(folder)})
        if tested:
            assert test_source(s, name).ok


def raw_count(engine, dataset, run_id=None):
    table = RAW_TABLES[dataset]
    query = select(func.count()).select_from(table)
    if run_id is not None:
        query = query.where(table.c.run_id == run_id)
    with engine.connect() as conn:
        return conn.scalar(query)


def get_run(engine, run_id) -> PipelineRun:
    with Session(engine) as s:
        run = s.get(PipelineRun, run_id)
        s.expunge(run)
        return run


# ------------------------------------------------------------- migrations
def test_migrations_match_the_models(engine):
    """Fails if someone changes models.py without writing a migration."""
    cfg = Config("alembic.ini")
    cfg.cmd_opts = argparse.Namespace(x=[f"db_url={engine.url.render_as_string(False)}"])
    command.check(cfg)  # raises if the database and the models differ


# ---------------------------------------------------------------- sources
def test_register_source_saves_checked_config(db, source_files):
    add_csv_source(db, source_files, tested=False)
    with Session(db) as s:
        src = s.scalar(select(Source))
        assert (src.name, src.source_type, src.status) == ("shop_csv", "csv", "registered")
        assert src.config == {"path": str(source_files), "batch_size": 1000}


def test_duplicate_source_name_is_rejected(db, source_files):
    add_csv_source(db, source_files, tested=False)
    with pytest.raises(DuplicateSource):
        add_csv_source(db, source_files, tested=False)


@pytest.mark.parametrize("name", ["Shop CSV", "../etc", "x", "1shop"])
def test_unsafe_source_names_are_rejected(db, name):
    with Session(db) as s, pytest.raises(InvalidSourceConfig):
        register_source(s, name, "csv", {"path": "data"})


def test_connection_test_is_recorded_and_reads_no_data(db, tmp_path):
    with Session(db) as s:
        register_source(s, "broken", "csv", {"path": str(tmp_path / "missing")})
        result = test_source(s, "broken")
        src = s.scalar(select(Source))
        assert not result.ok
        assert (src.status, src.last_test_ok) == ("error", False)
        assert src.last_tested_at is not None
        assert s.scalar(select(func.count()).select_from(PipelineRun)) == 0


def test_ingestion_needs_a_passing_connection_test(db, source_files, tmp_path):
    add_csv_source(db, source_files, tested=False)
    with pytest.raises(SourceError, match="no passing connection test"):
        run_ingestion("shop_csv", "orders", engine=db, raw_root=tmp_path)


# -------------------------------------------------------------- CSV ingest
def test_historical_csv_ingestion_stores_every_row(db, source_files, tmp_path):
    add_csv_source(db, source_files)
    for dataset in DATASETS:
        summary = run_ingestion("shop_csv", dataset, engine=db, raw_root=tmp_path)
        expected = csv_count(source_files, dataset)  # INCLUDING the bad rows
        assert summary.status == "success"
        assert summary.rows_read == summary.rows_stored == expected, dataset
        assert raw_count(db, dataset, summary.run_id) == expected

        run = get_run(db, summary.run_id)
        assert run.status == "success" and run.finished_at is not None
        assert run.error_message is None


def test_raw_rows_keep_payload_key_hash_and_position(db, source_files, tmp_path):
    add_csv_source(db, source_files)
    run_ingestion("shop_csv", "orders", engine=db, raw_root=tmp_path)
    manifest = json.loads((source_files / "_manifest.json").read_text())

    with db.connect() as conn:
        rows = {r.source_position: r for r in conn.execute(select(RAW_TABLES["orders"]))}

    first = rows[1]
    assert first.payload["order_id"] == first.record_key
    assert first.record_hash == record_hash(first.payload)
    assert first.source_location == "orders.csv"

    for m in manifest["bad_rows"]:
        if m["table"] == "orders" and m["issue"] == "missing_id":
            assert rows[m["row_number"]].record_key is None  # empty key stored as NULL


def test_landing_files_are_written(db, source_files, tmp_path):
    add_csv_source(db, source_files)
    summary = run_ingestion("shop_csv", "refunds", engine=db, raw_root=tmp_path)
    run_dir = tmp_path / "shop_csv" / "refunds" / f"run={summary.run_id}"
    lines = [line for f in sorted(run_dir.glob("*.jsonl")) for line in f.read_text().splitlines()]
    assert len(lines) == summary.rows_stored
    assert not list(tmp_path.rglob("*.partial"))


def test_old_landing_folders_never_block_a_run(db, source_files, tmp_path):
    """After `make reset` run ids restart at 1, but data/raw/ still has old folders."""
    add_csv_source(db, source_files)
    old = tmp_path / "shop_csv" / "refunds" / "run=1"
    old.mkdir(parents=True)
    (old / "part-00001.jsonl").write_text("old data\n")
    stale_partial = tmp_path / "shop_csv" / "refunds" / "run=1.partial"
    stale_partial.mkdir()
    (stale_partial / "part-00099.jsonl").write_text("half-written\n")

    summary = run_ingestion("shop_csv", "refunds", engine=db, raw_root=tmp_path)

    assert summary.status == "success" and summary.run_id == 1
    new_files = sorted(p.name for p in old.iterdir())
    assert "part-00099.jsonl" not in new_files              # stale partial was cleared
    moved = list((tmp_path / "shop_csv" / "refunds").glob("run=1.old-*"))
    assert len(moved) == 1                                   # old folder kept, aside
    assert (moved[0] / "part-00001.jsonl").read_text() == "old data\n"


def test_running_twice_keeps_both_runs_in_raw(db, source_files, tmp_path):
    """Raw is an append-only log. Duplicates across runs are removed later, in staging."""
    add_csv_source(db, source_files)
    first = run_ingestion("shop_csv", "products", engine=db, raw_root=tmp_path)
    second = run_ingestion("shop_csv", "products", engine=db, raw_root=tmp_path)
    assert raw_count(db, "products") == first.rows_stored + second.rows_stored


# -------------------------------------------------------------- API ingest
@pytest.fixture
def mock_state(shop_key):
    return MockState(api_key=shop_key)


@pytest.fixture
def api_source(db, mock_state):
    client = TestClient(create_app(mock_state, SMALL))

    def factory(source_type, config):
        if source_type != "api":
            return build_connector(source_type, config)
        return ApiConnector(client=client, sleep=lambda s: None,
                            base_url=config["base_url"], api_key_env=config["api_key_env"],
                            page_size=config["page_size"], max_attempts=config["max_attempts"])

    with Session(db) as s:
        register_source(s, "shop_api", "api",
                        {"base_url": "http://testserver", "api_key_env": "SHOP_API_KEY",
                         "page_size": 100})
        assert test_source(s, "shop_api", connector_factory=factory).ok
    return partial(run_ingestion, "shop_api", engine=db, connector_factory=factory)


def test_historical_api_ingestion_stores_every_row(api_source, source_files, tmp_path, db):
    summary = api_source("orders", raw_root=tmp_path)
    assert summary.status == "success"
    assert summary.rows_stored == csv_count(source_files, "orders")
    with db.connect() as conn:
        locations = conn.scalars(select(RAW_TABLES["orders"].c.source_location).distinct())
        assert "orders?page=1" in set(locations)


def test_failed_run_is_recorded_and_leaves_no_data(api_source, mock_state, shop_key, db,
                                                    tmp_path):
    """Workflow C: the source API is down."""
    mock_state.down = True
    with pytest.raises(IngestionFailed) as err:
        api_source("orders", raw_root=tmp_path)

    run = get_run(db, err.value.summary.run_id)
    assert run.status == "failed"                      # never reported as success
    assert run.rows_stored == 0
    assert run.error_type == "SourceUnavailable"
    assert "after 3 attempts" in run.error_message
    assert shop_key not in run.error_message           # no secrets stored
    assert raw_count(db, "orders", run.id) == 0        # nothing half-written
    assert not list(tmp_path.rglob("*.partial"))       # no half-written files
    with Session(db) as s:
        assert s.scalar(select(func.count()).select_from(Checkpoint)) == 0


def test_failure_in_the_middle_rolls_back_earlier_batches(api_source, mock_state, db,
                                                          tmp_path, monkeypatch):
    """Pages 1-2 succeed, then the API goes down: pages 1-2 must NOT stay in raw."""
    from commercelake.connectors import api_connector

    original_get = api_connector.ApiConnector._get

    def flaky_get(self, path, params=None):
        if params and params.get("page") == 3:
            mock_state.down = True
        return original_get(self, path, params)

    monkeypatch.setattr(api_connector.ApiConnector, "_get", flaky_get)
    with pytest.raises(IngestionFailed) as err:
        api_source("orders", raw_root=tmp_path)

    summary = err.value.summary
    assert summary.rows_read == 200        # two pages of 100 were read...
    assert summary.rows_stored == 0        # ...but none were kept
    assert raw_count(db, "orders") == 0


def test_retry_after_outage_succeeds(api_source, mock_state, db, tmp_path):
    mock_state.down = True
    with pytest.raises(IngestionFailed):
        api_source("payments", raw_root=tmp_path)
    mock_state.down = False
    ok = api_source("payments", raw_root=tmp_path)
    assert ok.status == "success"
    assert raw_count(db, "payments") == ok.rows_stored  # only the good run's rows

    with db.connect() as conn:
        statuses = conn.scalars(text("SELECT status FROM meta.pipeline_runs ORDER BY id")).all()
    assert statuses == ["failed", "success"]           # history is kept
