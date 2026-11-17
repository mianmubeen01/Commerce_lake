"""Validate one ingestion run: raw -> (valid | quarantine) + quality report.

Same pattern as ingest.py:
  1. BOOKKEEPING: the validation run is saved as "running" in its own commit.
  2. DATA: quarantine rows + quality results are written in ONE transaction.

Raw rows are NEVER changed or deleted. A raw row counts as "valid" when its
ingestion run has a successful validation AND it is not in quarantine.

On success, the checkpoint moves forward IN THE SAME TRANSACTION, using only
the valid records (see core/checkpoints.py for why).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import Connection, Engine, delete, exists, insert, select
from sqlalchemy.orm import Session

from commercelake.core.checkpoints import advance_checkpoint, max_cursor
from commercelake.core.datasets import get_dataset
from commercelake.core.db import get_engine
from commercelake.core.models import (
    RAW_TABLES,
    PipelineRun,
    QualityResult,
    QuarantineRecord,
    ValidationRun,
)
from commercelake.core.security import safe_error_message
from commercelake.core.sources import SourceError, get_source
from commercelake.validation.engine import RawRecord, validate_records
from commercelake.validation.rules import CONTRACTS

# More bad records than this (share of the run) = something is broken at the source.
DEFAULT_MAX_INVALID_RATE = 0.10
MIN_ROWS_FOR_ALARM = 50


class ValidationError(SourceError):
    """A problem that stops validation from starting (message safe to show)."""


@dataclass
class ValidationSummary:
    validation_run_id: int
    ingest_run_id: int
    source: str
    dataset: str
    status: str
    rows_checked: int = 0
    rows_valid: int = 0
    rows_quarantined: int = 0
    top_issues: list[tuple[str, int]] = field(default_factory=list)
    error: str | None = None
    checkpoint: str | None = None

    @property
    def invalid_rate(self) -> float:
        return self.rows_quarantined / self.rows_checked if self.rows_checked else 0.0


class ValidationFailed(Exception):
    def __init__(self, summary: ValidationSummary) -> None:
        super().__init__(f"Validation {summary.validation_run_id} failed: {summary.error}")
        self.summary = summary


def is_valid_clause(dataset: str):
    """SQL condition for "this raw row is valid". dbt staging uses the same rule."""
    raw = RAW_TABLES[dataset]
    validated = exists().where(ValidationRun.ingest_run_id == raw.c.run_id,
                               ValidationRun.status == "success")
    quarantined = exists().where(QuarantineRecord.dataset == dataset,
                                 QuarantineRecord.raw_id == raw.c.id)
    return validated & ~quarantined


def valid_keys(conn: Connection, source_id: int, dataset: str) -> set[str]:
    raw = RAW_TABLES[dataset]
    query = (select(raw.c.record_key).distinct()
             .where(raw.c.source_id == source_id, raw.c.record_key.is_not(None),
                    is_valid_clause(dataset)))
    return set(conn.scalars(query))


def run_validation(
    source_name: str,
    dataset: str,
    ingest_run_id: int | None = None,
    *,
    engine: Engine | None = None,
    max_invalid_rate: float = DEFAULT_MAX_INVALID_RATE,
    min_rows_for_alarm: int = MIN_ROWS_FOR_ALARM,
) -> ValidationSummary:
    engine = engine or get_engine()
    contract = CONTRACTS[dataset]

    # ---- 1. find the ingestion run and open the validation run ---------------------
    with Session(engine) as session:
        source = get_source(session, source_name)
        if ingest_run_id is None:
            ingest = session.scalar(
                select(PipelineRun)
                .where(PipelineRun.source_id == source.id, PipelineRun.dataset == dataset,
                       PipelineRun.status == "success")
                .order_by(PipelineRun.id.desc()).limit(1))
            if ingest is None:
                raise ValidationError(f"No successful ingestion of {source_name}.{dataset} yet")
        else:
            ingest = session.get(PipelineRun, ingest_run_id)
            if ingest is None or ingest.source_id != source.id or ingest.dataset != dataset:
                raise ValidationError(
                    f"Run {ingest_run_id} is not an ingestion of {source_name}.{dataset}")
            if ingest.status != "success":
                raise ValidationError(f"Run {ingest_run_id} has status '{ingest.status}'; "
                                      "only successful ingestions can be validated")

        # Parents must already have valid data, or every reference check would fail.
        with engine.connect() as conn:
            parent_keys = {p: valid_keys(conn, source.id, p) for p in contract.parents}
        empty = [p for p, keys in parent_keys.items() if not keys]
        if empty:
            raise ValidationError(
                f"Validate {', '.join(empty)} for {source_name} before {dataset} "
                "(its references are checked against them)")

        vrun = ValidationRun(ingest_run_id=ingest.id, source_id=source.id,
                             dataset=dataset, status="running")
        session.add(vrun)
        session.commit()
        vrun_id, source_id, ingest_id = vrun.id, source.id, ingest.id

    summary = ValidationSummary(vrun_id, ingest_id, source_name, dataset, "running")

    # ---- 2. check + write, all-or-nothing --------------------------------------------
    try:
        raw = RAW_TABLES[dataset]
        with engine.begin() as conn:
            rows = conn.execute(
                select(raw.c.id, raw.c.record_key, raw.c.record_hash, raw.c.payload,
                       raw.c.source_location, raw.c.source_position)
                .where(raw.c.run_id == ingest_id).order_by(raw.c.id)).all()
            location = {r.id: r.source_location for r in rows}
            records = [RawRecord(r.id, r.record_key, r.record_hash, r.payload,
                                 r.source_position) for r in rows]

            outcome = validate_records(dataset, records, parent_keys)

            # Re-validating the same ingestion run replaces its old quarantine entries.
            conn.execute(delete(QuarantineRecord).where(
                QuarantineRecord.dataset == dataset,
                QuarantineRecord.ingest_run_id == ingest_id))
            if outcome.quarantined:
                conn.execute(insert(QuarantineRecord), [
                    {"validation_run_id": vrun_id, "ingest_run_id": ingest_id,
                     "source_id": source_id, "dataset": dataset, "raw_id": rec.raw_id,
                     "record_key": rec.key, "source_location": location[rec.raw_id],
                     "source_position": rec.position, "payload": rec.payload,
                     "issues": [i.as_dict() for i in issues]}
                    for rec, issues in outcome.quarantined])
            if outcome.results:
                conn.execute(insert(QualityResult), [
                    {"validation_run_id": vrun_id, "rule": rule, "field": fld,
                     "checked": checked, "failed": failed}
                    for (rule, fld), (checked, failed) in sorted(outcome.results.items())])

            summary.rows_checked = outcome.checked
            summary.rows_valid = len(outcome.valid)
            summary.rows_quarantined = len(outcome.quarantined)
            summary.top_issues = Counter(
                f"{i.rule}:{i.field}" for _, issues in outcome.quarantined for i in issues
            ).most_common(5)

            if (summary.rows_checked >= min_rows_for_alarm
                    and summary.invalid_rate > max_invalid_rate):
                summary.status = "failed"
                summary.error = (f"{summary.invalid_rate:.1%} of records are invalid "
                                 f"(limit {max_invalid_rate:.0%}). Check the source.")
            else:
                summary.status = "success"
                newest = max_cursor(get_dataset(dataset), (r.payload for r in outcome.valid))
                if newest:
                    summary.checkpoint = advance_checkpoint(conn, source_id, dataset,
                                                            ingest_id, newest)
            _finish(conn, vrun_id, summary, error_type="TooManyInvalid"
                    if summary.status == "failed" else None)

    except Exception as exc:
        # The data transaction was rolled back. Record the failure separately.
        summary.status = "failed"
        summary.error = safe_error_message(exc)
        summary.rows_checked = summary.rows_valid = summary.rows_quarantined = 0
        with engine.begin() as conn:
            _finish(conn, vrun_id, summary, error_type=type(exc).__name__)
        raise ValidationFailed(summary) from exc

    if summary.status == "failed":
        raise ValidationFailed(summary)
    return summary


def _finish(conn: Connection, vrun_id: int, s: ValidationSummary, error_type: str | None) -> None:
    conn.execute(
        ValidationRun.__table__.update().where(ValidationRun.id == vrun_id).values(
            status=s.status, finished_at=datetime.now(UTC), rows_checked=s.rows_checked,
            rows_valid=s.rows_valid, rows_quarantined=s.rows_quarantined,
            error_type=error_type, error_message=s.error))
