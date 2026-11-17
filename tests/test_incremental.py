"""Integration tests: incremental loading, checkpoints, retry, freshness.

Story used by most tests: the shop is loaded "as of 30 September" (historical),
then time moves to 31 October and an incremental run picks up the changes.
"""

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from commercelake.connectors import ApiConnector, build_connector
from commercelake.core.checkpoints import get_checkpoint
from commercelake.core.datasets import DATASETS
from commercelake.core.models import RAW_TABLES, PipelineRun
from commercelake.core.sources import SourceError, register_source, test_source
from commercelake.generator.__main__ import main as generate_files
from commercelake.generator.core import GeneratorConfig
from commercelake.generator.timeline import cutoff
from commercelake.mock_api.main import MockState, create_app
from commercelake.pipelines.monitor import freshness
from commercelake.pipelines.run import MAX_ATTEMPTS, ingest_and_validate, retry_run
from commercelake.pipelines.validate import run_validation

SIZE = ["--orders", "300", "--customers", "150", "--products", "60"]
SMALL = GeneratorConfig(n_customers=150, n_products=60, n_orders=300)
SEP_30 = date(2026, 9, 30)


def write_shop(folder, as_of=None):
    generate_files(["--out", str(folder), *SIZE] + (["--as-of", str(as_of)] if as_of else []))


def checkpoint(db, dataset, source_id=1):
    with db.connect() as conn:
        return get_checkpoint(conn, source_id, dataset)


def load_all(source, mode, **options):
    results = [ingest_and_validate(source, d, mode, **options) for d in DATASETS]
    assert all(r.ok for r in results), [r.problem for r in results if not r.ok]
    return {r.dataset: r for r in results}


@pytest.fixture
def csv_shop(db, tmp_path):
    """A CSV source whose folder we can rewrite to move time forward."""
    folder = tmp_path / "shop"
    write_shop(folder, SEP_30)
    with Session(db) as s:
        register_source(s, "shop_csv", "csv", {"path": str(folder)})
        assert test_source(s, "shop_csv").ok
    return folder


@pytest.fixture
def opts(db, tmp_path):
    return {"engine": db, "raw_root": tmp_path / "raw"}


# ------------------------------------------------------------------ checkpoints
def test_historical_load_sets_checkpoints_from_valid_data(csv_shop, db, opts):
    load_all("shop_csv", "historical", **opts)
    for dataset in DATASETS:
        value = checkpoint(db, dataset)
        assert value is not None, dataset
        assert value <= cutoff(SEP_30)[: len(value)], dataset  # never past the data


def test_incremental_needs_a_checkpoint(csv_shop, db, opts):
    result = ingest_and_validate("shop_csv", "orders", "incremental", **opts)
    assert not result.ok and result.ingest is None
    assert result.problem.startswith("not started: No checkpoint")


def test_one_dataset_not_starting_does_not_stop_the_others(csv_shop, db, opts):
    """products has a checkpoint, customers does not: products must still load."""
    ingest_and_validate("shop_csv", "products", **opts)
    results = {d: ingest_and_validate("shop_csv", d, "incremental", **opts)
               for d in ["products", "customers"]}
    assert results["products"].ok
    assert "No checkpoint" in results["customers"].problem


def test_incremental_reads_only_changes(csv_shop, db, opts):
    first = load_all("shop_csv", "historical", **opts)
    start = checkpoint(db, "orders")

    write_shop(csv_shop)  # time moves to 31 October
    second = load_all("shop_csv", "incremental", **opts)

    orders = second["orders"]
    assert orders.ingest.cursor_from == start
    assert 0 < orders.ingest.rows_read < first["orders"].ingest.rows_read
    assert checkpoint(db, "orders") > start

    raw = RAW_TABLES["orders"]
    with db.connect() as conn:
        new_rows = conn.execute(select(raw.c.payload)
                                .where(raw.c.run_id == orders.ingest.run_id)).scalars().all()
        old_ids = set(conn.scalars(select(raw.c.record_key)
                                   .where(raw.c.run_id == first["orders"].ingest.run_id)))
    valid = [r for r in new_rows if r["order_id"]]
    assert all(r["updated_at"] >= start for r in valid if r["updated_at"][:4] == "2026")
    # Some orders are NEW, and some are OLD orders that changed (e.g. got a refund).
    assert any(r["order_id"] not in old_ids for r in valid)
    assert any(r["order_id"] in old_ids for r in valid)


def test_incremental_with_no_changes_reads_only_the_boundary(csv_shop, db, opts):
    load_all("shop_csv", "historical", **opts)
    before = checkpoint(db, "orders")
    again = ingest_and_validate("shop_csv", "orders", "incremental", **opts)
    assert again.ok
    assert again.ingest.rows_read <= 5          # only records AT the checkpoint time
    assert checkpoint(db, "orders") == before   # nothing newer: checkpoint stays


def test_checkpoint_never_moves_backwards(csv_shop, db, opts):
    first = load_all("shop_csv", "historical", **opts)
    write_shop(csv_shop)
    load_all("shop_csv", "incremental", **opts)
    newest = checkpoint(db, "orders")

    run_validation("shop_csv", "orders", first["orders"].ingest.run_id, engine=db)  # old run
    assert checkpoint(db, "orders") == newest


def test_bad_or_future_dates_never_move_the_checkpoint(csv_shop, db, opts):
    load_all("shop_csv", "historical", **opts)
    before = checkpoint(db, "orders")

    lines = (csv_shop / "orders.csv").read_text().splitlines()
    good = lines[1].split(",")
    future, broken = list(good), list(good)
    future[0], future[-1] = "ORD-990001", "2099-01-01T00:00:00Z"
    broken[0], broken[-1] = "ORD-990002", "2026-13-45T25:61:00Z"
    (csv_shop / "orders.csv").write_text(
        "\n".join(lines + [",".join(future), ",".join(broken)]) + "\n")

    result = ingest_and_validate("shop_csv", "orders", "incremental", **opts)
    assert result.ok and result.validation.rows_quarantined >= 2
    assert checkpoint(db, "orders") == before


def test_skipping_validation_does_not_move_the_checkpoint(csv_shop, db, opts):
    load_all("shop_csv", "historical", **opts)
    before = checkpoint(db, "orders")
    write_shop(csv_shop)
    result = ingest_and_validate("shop_csv", "orders", "incremental", validate=False, **opts)
    assert result.ok and result.validation is None
    assert checkpoint(db, "orders") == before


# ------------------------------------------------------------------ retry (API)
@pytest.fixture
def api_shop(db, shop_key):
    state = MockState(api_key=shop_key, as_of=SEP_30)
    client = TestClient(create_app(state, SMALL))

    def factory(source_type, config):
        if source_type != "api":
            return build_connector(source_type, config)
        return ApiConnector(client=client, sleep=lambda s: None,
                            base_url=config["base_url"], api_key_env=config["api_key_env"],
                            page_size=config["page_size"], max_attempts=config["max_attempts"])

    with Session(db) as s:
        register_source(s, "shop_api", "api",
                        {"base_url": "http://testserver", "api_key_env": "SHOP_API_KEY"})
        assert test_source(s, "shop_api", connector_factory=factory).ok

    def move_clock(as_of=None):
        query = f"?as_of={as_of}" if as_of else ""
        client.post(f"/_admin/clock{query}", headers={"X-API-Key": shop_key})

    return state, factory, move_clock


def test_failed_incremental_keeps_checkpoint_and_retry_resumes(api_shop, db, opts):
    """Workflow C: the source goes down during an incremental run, then recovers."""
    state, factory, move_clock = api_shop
    load_all("shop_api", "historical", connector_factory=factory, **opts)
    start = checkpoint(db, "orders")

    move_clock()           # 31 October: there are changes to load...
    state.down = True      # ...but the source is down
    failed = ingest_and_validate("shop_api", "orders", "incremental",
                                 connector_factory=factory, **opts)
    assert not failed.ok and failed.ingest.status == "failed"
    assert checkpoint(db, "orders") == start          # did not move

    state.down = False
    retried = retry_run(failed.ingest.run_id, connector_factory=factory, **opts)
    assert retried.ok
    assert retried.ingest.cursor_from == start        # resumed from the same point
    assert checkpoint(db, "orders") > start

    with Session(db) as s:
        run = s.get(PipelineRun, retried.ingest.run_id)
        assert (run.mode, run.attempt, run.retry_of_run_id) == \
            ("incremental", 2, failed.ingest.run_id)


def test_retry_refuses_runs_that_need_no_retry(api_shop, db, opts):
    state, factory, _ = api_shop
    ok = ingest_and_validate("shop_api", "products", connector_factory=factory, **opts)
    with pytest.raises(SourceError, match="succeeded"):
        retry_run(ok.ingest.run_id, connector_factory=factory, **opts)

    state.down = True
    failed = ingest_and_validate("shop_api", "products", connector_factory=factory, **opts)
    state.down = False
    ingest_and_validate("shop_api", "products", connector_factory=factory, **opts)
    with pytest.raises(SourceError, match="already replaced"):
        retry_run(failed.ingest.run_id, connector_factory=factory, **opts)

    with pytest.raises(SourceError, match="No pipeline run"):
        retry_run(999_999, **opts)


def test_retry_gives_up_after_max_attempts(api_shop, db, opts):
    state, factory, _ = api_shop
    state.down = True
    failed = ingest_and_validate("shop_api", "products", connector_factory=factory, **opts)
    with db.begin() as conn:
        conn.execute(text("UPDATE meta.pipeline_runs SET attempt = :a WHERE id = :i"),
                     {"a": MAX_ATTEMPTS, "i": failed.ingest.run_id})
    with pytest.raises(SourceError, match="Fix the cause"):
        retry_run(failed.ingest.run_id, connector_factory=factory, **opts)


# ------------------------------------------------------------------ freshness
def test_freshness_reports_fresh_stale_and_never(csv_shop, db, opts):
    ingest_and_validate("shop_csv", "products", **opts)
    rows = {f.dataset: f for f in freshness(db)}
    assert rows["products"].status == "fresh"
    assert rows["products"].checkpoint is not None
    assert rows["orders"].status == "never"

    later = {f.dataset: f for f in freshness(db, now=rows["products"].last_good_at
                                             + timedelta(hours=25))}
    assert later["products"].status == "stale"
