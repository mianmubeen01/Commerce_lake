"""Historical ingestion: source -> raw layer, with a run record (UC-04).

Two separate database transactions, on purpose:

1. BOOKKEEPING (meta.pipeline_runs): committed at the start ("running") and
   at the end ("success"/"failed"). It must survive a failure, so a failed
   run is always visible.
2. DATA (raw.<dataset>): ALL rows of the run are inserted in ONE transaction.
   If anything fails, the whole data transaction is rolled back, so a failed
   run never leaves half its data behind. That makes a retry safe and simple.

This module has no Prefect code; flows.py wraps it. Tests call it directly.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, insert
from sqlalchemy.orm import Session

from commercelake.connectors import Batch, build_connector
from commercelake.core.datasets import get_dataset, record_key
from commercelake.core.db import get_engine
from commercelake.core.models import RAW_TABLES, PipelineRun
from commercelake.core.security import safe_error_message
from commercelake.core.sources import ConnectorFactory, SourceError, get_source

DEFAULT_RAW_ROOT = Path("data/raw")


@dataclass
class RunSummary:
    run_id: int
    source: str
    dataset: str
    status: str
    rows_read: int
    rows_stored: int
    duration_seconds: float
    error: str | None = None


class IngestionFailed(Exception):
    """Raised after a failed run has been recorded. Carries the summary."""

    def __init__(self, summary: RunSummary) -> None:
        super().__init__(f"Run {summary.run_id} failed: {summary.error}")
        self.summary = summary


def record_hash(record: dict) -> str:
    """Fingerprint of a record. Same content -> same hash, whatever the key order."""
    canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def run_ingestion(
    source_name: str,
    dataset: str,
    mode: str = "historical",
    *,
    engine: Engine | None = None,
    connector_factory: ConnectorFactory = build_connector,
    raw_root: Path = DEFAULT_RAW_ROOT,
    prefect_flow_run_id: str | None = None,
) -> RunSummary:
    if mode != "historical":
        raise ValueError("Only mode='historical' exists so far (incremental comes on Day 4)")
    spec = get_dataset(dataset)
    engine = engine or get_engine()

    # ---- 1. check the source and open the run record --------------------------------
    with Session(engine) as session:
        source = get_source(session, source_name)
        if not source.last_test_ok:
            raise SourceError(
                f"Source '{source_name}' has no passing connection test. "
                f"Run: python -m commercelake.cli sources test {source_name}")
        source_id, source_type, config = source.id, source.source_type, dict(source.config)

        run = PipelineRun(source_id=source_id, dataset=dataset, mode=mode,
                          status="running", prefect_flow_run_id=prefect_flow_run_id)
        session.add(run)
        session.commit()
        run_id, started = run.id, run.started_at

    landing = raw_root / source_name / dataset
    partial_dir = landing / f"run={run_id}.partial"
    rows_read = 0

    # ---- 2. extract + store, all-or-nothing --------------------------------------------
    try:
        connector = connector_factory(source_type, config)
        table = RAW_TABLES[dataset]
        partial_dir.mkdir(parents=True, exist_ok=True)

        with engine.begin() as conn:  # one transaction: commit at the end, rollback on error
            for part, batch in enumerate(connector.extract(dataset), start=1):
                positions = batch.positions or [None] * len(batch.records)
                rows = [
                    {
                        "source_id": source_id,
                        "run_id": run_id,
                        "record_key": record_key(spec, record),
                        "record_hash": record_hash(record),
                        "payload": record,
                        "source_location": batch.location,
                        "source_position": position,
                    }
                    for record, position in zip(batch.records, positions, strict=True)
                ]
                conn.execute(insert(table), rows)
                _write_landing_file(partial_dir / f"part-{part:05d}.jsonl", batch)
                rows_read += len(rows)

        # Data is committed: now make the landing files "final" too.
        final_dir = landing / f"run={run_id}"
        partial_dir.rename(final_dir)

    except Exception as exc:
        shutil.rmtree(partial_dir, ignore_errors=True)
        # rows_stored = 0: the data transaction was rolled back, nothing was kept.
        summary = _finish(engine, run_id, source_name, dataset, started,
                          "failed", rows_read, 0, exc)
        raise IngestionFailed(summary) from exc

    return _finish(engine, run_id, source_name, dataset, started,
                   "success", rows_read, rows_read, None)


def _write_landing_file(path: Path, batch: Batch) -> None:
    """Keep an exact copy of what the source sent (JSON Lines: one record per line)."""
    with open(path, "w", encoding="utf-8") as fh:
        for record in batch.records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _finish(engine: Engine, run_id: int, source: str, dataset: str, started: datetime,
            status: str, rows_read: int, rows_stored: int,
            exc: BaseException | None) -> RunSummary:
    finished = datetime.now(UTC)
    error = safe_error_message(exc) if exc else None
    with Session(engine) as session:
        run = session.get(PipelineRun, run_id)
        run.status = status
        run.finished_at = finished
        run.rows_read = rows_read
        run.rows_stored = rows_stored
        run.error_type = type(exc).__name__ if exc else None
        run.error_message = error
        session.commit()
    return RunSummary(
        run_id=run_id, source=source, dataset=dataset, status=status,
        rows_read=rows_read, rows_stored=rows_stored,
        duration_seconds=round((finished - started).total_seconds(), 3), error=error,
    )
