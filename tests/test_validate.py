"""Integration tests: validation against a real Postgres (run `make up` first)."""

import csv
import json
from collections import Counter

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from commercelake.core.datasets import DATASETS
from commercelake.core.models import (
    RAW_TABLES,
    QualityResult,
    QuarantineRecord,
    ValidationRun,
)
from commercelake.core.sources import register_source, test_source
from commercelake.pipelines.ingest import run_ingestion
from commercelake.pipelines.validate import (
    ValidationError,
    ValidationFailed,
    is_valid_clause,
    run_validation,
)


@pytest.fixture
def loaded(db, source_files, tmp_path):
    """A CSV source with every dataset ingested (not yet validated)."""
    with Session(db) as s:
        register_source(s, "shop_csv", "csv", {"path": str(source_files)})
        assert test_source(s, "shop_csv").ok
    return {d: run_ingestion("shop_csv", d, engine=db, raw_root=tmp_path).run_id
            for d in DATASETS}


def validate_all(db, **kwargs):
    return {d: run_validation("shop_csv", d, engine=db, **kwargs) for d in DATASETS}


def count(db, model_or_table, *where):
    with db.connect() as conn:
        return conn.scalar(select(func.count()).select_from(model_or_table).where(*where))


def manifest(folder):
    return json.loads((folder / "_manifest.json").read_text())


# ------------------------------------------------------------- happy path
def test_validation_quarantines_exactly_the_manifest_rows(loaded, db, source_files):
    results = validate_all(db)
    expected = Counter(m["table"] for m in manifest(source_files)["bad_rows"])

    for dataset, summary in results.items():
        assert summary.status == "success"
        assert summary.rows_quarantined == expected.get(dataset, 0), dataset
        assert summary.rows_valid + summary.rows_quarantined == summary.rows_checked

    with db.connect() as conn:
        stored = set(conn.execute(select(QuarantineRecord.dataset,
                                         QuarantineRecord.source_position)).all())
    wanted = {(m["table"], m["row_number"]) for m in manifest(source_files)["bad_rows"]
              if m["issue"] != "duplicate_row"}  # duplicates: the LATER copy is quarantined
    assert wanted <= stored


def test_raw_is_never_changed(loaded, db, source_files):
    before = {d: count(db, RAW_TABLES[d]) for d in DATASETS}
    validate_all(db)
    assert {d: count(db, RAW_TABLES[d]) for d in DATASETS} == before


def test_valid_rows_are_raw_minus_quarantine(loaded, db):
    validate_all(db)
    for dataset in DATASETS:
        valid = count(db, RAW_TABLES[dataset], is_valid_clause(dataset))
        bad = count(db, QuarantineRecord, QuarantineRecord.dataset == dataset)
        assert valid + bad == count(db, RAW_TABLES[dataset]), dataset


def test_not_validated_rows_are_not_valid(loaded, db):
    """Raw rows only count as valid after a successful validation."""
    assert count(db, RAW_TABLES["products"], is_valid_clause("products")) == 0


def test_quarantine_keeps_payload_and_reasons(loaded, db):
    validate_all(db)
    with Session(db) as s:
        row = s.scalar(select(QuarantineRecord).where(
            QuarantineRecord.dataset == "order_items",
            QuarantineRecord.record_key.like("ITM-9%"),
            text("issues @> '[{\"rule\": \"integer>=1\"}]'")).limit(1))
        assert row.payload["quantity"] in ("-2", -2)
        assert row.issues[0]["field"] == "quantity"
        assert row.source_location == "order_items.csv"


def test_quality_results_add_up(loaded, db):
    summary = run_validation("shop_csv", "products", engine=db)
    with Session(db) as s:
        results = s.scalars(select(QualityResult).where(
            QualityResult.validation_run_id == summary.validation_run_id)).all()
        failed = {(q.rule, q.field): q.failed for q in results}
        assert failed[("decimal>0", "price")] > 0
        assert failed[("required", "name")] > 0
        assert all(q.failed <= q.checked for q in results)


# ------------------------------------------------------------- safety rules
def test_children_need_validated_parents(loaded, db):
    with pytest.raises(ValidationError, match="Validate customers .* before orders"):
        run_validation("shop_csv", "orders", engine=db)


def test_failed_ingestion_cannot_be_validated(loaded, db):
    with db.begin() as conn:
        conn.execute(text("UPDATE meta.pipeline_runs SET status = 'failed' WHERE id = :i"),
                     {"i": loaded["products"]})
    with pytest.raises(ValidationError, match="only successful ingestions"):
        run_validation("shop_csv", "products", loaded["products"], engine=db)


def test_revalidation_replaces_old_quarantine_entries(loaded, db):
    first = run_validation("shop_csv", "products", engine=db)
    second = run_validation("shop_csv", "products", engine=db)
    assert second.rows_quarantined == first.rows_quarantined
    assert count(db, QuarantineRecord) == first.rows_quarantined  # not doubled
    assert count(db, ValidationRun) == 2                          # history kept


def test_too_many_bad_rows_fails_the_run(loaded, db):
    with pytest.raises(ValidationFailed) as err:
        run_validation("shop_csv", "products", engine=db, max_invalid_rate=0.001)
    summary = err.value.summary
    assert summary.status == "failed" and "limit" in summary.error

    with Session(db) as s:
        vrun = s.get(ValidationRun, summary.validation_run_id)
        assert vrun.status == "failed" and vrun.error_type == "TooManyInvalid"
    # Bad rows are kept so you can see WHY...
    assert count(db, QuarantineRecord) == summary.rows_quarantined
    # ...but nothing from a failed validation counts as valid,
    assert count(db, RAW_TABLES["products"], is_valid_clause("products")) == 0
    # so children cannot use it as their parent (inventory only needs products).
    with pytest.raises(ValidationError, match="Validate products for shop_csv before inventory"):
        run_validation("shop_csv", "inventory", engine=db)


def test_alarm_ignores_tiny_loads(loaded, db):
    """1 bad row in 3 is 33%, but 3 rows are too few to say the source is broken."""
    summary = run_validation("shop_csv", "products", engine=db, max_invalid_rate=0.001,
                             min_rows_for_alarm=10_000)
    assert summary.status == "success" and summary.rows_quarantined > 0


def test_a_crash_rolls_back_and_is_recorded(loaded, db, monkeypatch):
    from commercelake.pipelines import validate as module

    def broken(*args, **kwargs):
        raise RuntimeError("rules engine exploded")

    monkeypatch.setattr(module, "validate_records", broken)
    with pytest.raises(ValidationFailed) as err:
        run_validation("shop_csv", "products", engine=db)

    assert count(db, QuarantineRecord) == 0 and count(db, QualityResult) == 0
    with Session(db) as s:
        vrun = s.get(ValidationRun, err.value.summary.validation_run_id)
        assert (vrun.status, vrun.error_type) == ("failed", "RuntimeError")
        assert vrun.error_message == "rules engine exploded"


def test_csv_and_quarantine_counts_match_file(loaded, db, source_files):
    """Sanity check against the raw files themselves."""
    validate_all(db)
    with open(source_files / "orders.csv", newline="", encoding="utf-8") as fh:
        empty_ids = sum(1 for r in csv.DictReader(fh) if not r["order_id"])
    missing = count(db, QuarantineRecord, QuarantineRecord.dataset == "orders",
                    QuarantineRecord.record_key.is_(None))
    assert missing == empty_ids
