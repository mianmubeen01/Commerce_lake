"""One dataset, end to end: ingest, then validate exactly that ingestion run.
Also: retry a failed run (UC-10), and the whole pipeline (all datasets + dbt).

Plain Python (no Prefect), so the CLI's --no-prefect mode and tests can use it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from commercelake.core.alerts import raise_alert
from commercelake.core.datasets import DATASETS
from commercelake.core.db import get_engine
from commercelake.core.models import PipelineRun, Source, TransformRun, ValidationRun
from commercelake.core.sources import SourceError, datasets_of, get_source
from commercelake.pipelines.ingest import IngestionFailed, RunSummary, run_ingestion
from commercelake.pipelines.transform import TransformFailed, TransformSummary, run_transform
from commercelake.pipelines.validate import (
    ValidationError,
    ValidationFailed,
    ValidationSummary,
    run_validation,
)

MAX_ATTEMPTS = 5


@dataclass
class DatasetResult:
    dataset: str
    ingest: RunSummary | None = None
    validation: ValidationSummary | None = None
    problem: str | None = None
    # Only set by retry_run(with_transform=True): the warehouse rebuild after the retry.
    transform: TransformSummary | None = None
    transform_problem: str | None = None

    @property
    def ok(self) -> bool:
        return self.problem is None


def ingest_and_validate(source_name: str, dataset: str, mode: str = "historical",
                        validate: bool = True,
                        prefect_flow_run_id: str | None = None,
                        retry_of: PipelineRun | None = None,
                        **options: Any) -> DatasetResult:
    """Ingest one dataset, then validate exactly that ingestion run.

    `options` (engine, raw_root, connector_factory) are passed through; tests use them.
    """
    result = DatasetResult(dataset)
    engine = options.get("engine") or get_engine()
    try:
        result.ingest = run_ingestion(source_name, dataset, mode,
                                      prefect_flow_run_id=prefect_flow_run_id,
                                      retry_of=retry_of, **options)
    except IngestionFailed as exc:
        result.ingest, result.problem = exc.summary, f"ingest failed: {exc.summary.error}"
        raise_alert(engine, "ingest_failed", source=source_name, dataset=dataset,
                    ref_type="pipeline_run", ref_id=exc.summary.run_id,
                    message=f"{mode} load of {source_name}.{dataset} failed (run "
                            f"{exc.summary.run_id}): {exc.summary.error}. The checkpoint did "
                            "not move; retry the run when the source is back.")
        return result
    except SourceError as exc:
        result.problem = f"not started: {exc}"
        return result
    if not validate:
        return result
    try:
        result.validation = run_validation(source_name, dataset, result.ingest.run_id,
                                           engine=options.get("engine"))
    except ValidationFailed as exc:
        result.validation, result.problem = exc.summary, f"validation failed: {exc.summary.error}"
        raise_alert(engine, "validation_failed", source=source_name, dataset=dataset,
                    ref_type="validation_run", ref_id=exc.summary.validation_run_id,
                    message=f"Validation of {source_name}.{dataset} (ingest run "
                            f"{exc.summary.ingest_run_id}) failed: {exc.summary.error}")
    except ValidationError as exc:
        result.problem = f"validation not started: {exc}"
    return result


class NotRetryable(SourceError):
    """The run cannot be retried; the message says why (UC-10 A1)."""


def retry_eligibility(session: Session, run_id: int) -> str | None:
    """None when run `run_id` can be retried, else the reason why not."""
    old = session.get(PipelineRun, run_id)
    if old is None:
        return f"No pipeline run with id {run_id}"
    if old.status == "running":
        return f"Run {run_id} is still running"
    if old.status == "success":
        return (f"Run {run_id} succeeded; nothing to retry. "
                "To re-check its data, use the validate command.")
    newer = session.scalar(
        select(PipelineRun.id).where(
            PipelineRun.source_id == old.source_id, PipelineRun.dataset == old.dataset,
            PipelineRun.status == "success", PipelineRun.id > old.id)
        .order_by(PipelineRun.id).limit(1))
    if newer:
        return f"Run {run_id} was already replaced by successful run {newer}"
    if old.attempt >= MAX_ATTEMPTS:
        return (f"Run {run_id} is attempt {old.attempt} of {MAX_ATTEMPTS}. "
                "Fix the cause, then start a new load.")
    return None


def retry_run(run_id: int, *, engine: Engine | None = None, with_transform: bool = False,
              **options: Any) -> DatasetResult:
    """Run a failed ingestion again: same source, dataset and mode.

    Safe because a failed run left no data and did not move the checkpoint, so an
    incremental retry reads from exactly the same point as the failed run.

    `with_transform`: after a successful retry, rebuild the warehouse, but only when
    EVERY dataset of the source is now in a good state (latest run + validation
    succeeded), so the warehouse never mixes new orders with old order items.
    """
    engine = engine or get_engine()
    with Session(engine) as session:
        reason = retry_eligibility(session, run_id)
        if reason:
            raise NotRetryable(reason)
        old = session.get(PipelineRun, run_id)
        source_name = session.get(Source, old.source_id).name
        session.expunge(old)

    result = ingest_and_validate(source_name, old.dataset, old.mode, retry_of=old,
                                 engine=engine, **options)
    if not with_transform or not result.ok:
        return result
    behind = datasets_not_ready(engine, source_name)
    if behind:
        result.transform_problem = (f"skipped: {', '.join(behind)} not loaded successfully "
                                    "yet, so the warehouse keeps its last good state")
        return result
    try:
        result.transform = run_transform(engine=engine)
    except TransformFailed as exc:
        result.transform, result.transform_problem = exc.summary, f"failed: {exc.summary.error}"
    return result


def datasets_not_ready(engine: Engine, source_name: str) -> list[str]:
    """Datasets of the source whose LATEST run is not a successful, validated load."""
    with Session(engine) as session:
        source = get_source(session, source_name)
        behind = []
        for dataset in datasets_of(source):
            latest = session.scalar(
                select(PipelineRun).where(PipelineRun.source_id == source.id,
                                          PipelineRun.dataset == dataset)
                .order_by(PipelineRun.id.desc()).limit(1))
            ok = latest is not None and latest.status == "success" and session.scalar(
                select(ValidationRun.status).where(ValidationRun.ingest_run_id == latest.id)
                .order_by(ValidationRun.id.desc()).limit(1)) == "success"
            if not ok:
                behind.append(dataset)
    return behind


INTERRUPTED = "Interrupted: the process stopped before the run finished (e.g. a restart)"


def recover_interrupted_runs(engine: Engine | None = None,
                             older_than: timedelta = timedelta(minutes=60)) -> dict[str, int]:
    """Mark runs stuck in 'running' for longer than `older_than` as failed.

    A background job dies with its process; its row would stay 'running' forever and
    block nothing but confuse everyone. Failed runs can be retried as usual. The age
    limit keeps runs of OTHER live processes (scheduler, CLI) untouched."""
    engine = engine or get_engine()
    cutoff = datetime.now(UTC) - older_than
    now = datetime.now(UTC)
    counts = {}
    with engine.begin() as conn:
        for name, table in (("pipeline_runs", PipelineRun), ("validation_runs", ValidationRun),
                            ("transform_runs", TransformRun)):
            values = {"status": "failed", "finished_at": now, "error_message": INTERRUPTED}
            if hasattr(table, "error_type"):
                values["error_type"] = "Interrupted"
            ids = conn.scalars(update(table).where(table.status == "running",
                                                   table.started_at < cutoff)
                               .values(**values).returning(table.id)).all()
            counts[name] = len(ids)
    if any(counts.values()):
        raise_alert(engine, "run_interrupted", severity="warning",
                    message=f"Marked interrupted runs as failed: {counts}. Retry them if needed.")
    return counts


@dataclass
class PipelineResult:
    datasets: list[DatasetResult]
    transform: TransformSummary | None = None
    transform_problem: str | None = None

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.datasets) and self.transform_problem is None


def run_pipeline(source_name: str, mode: str = "historical",
                 datasets: list[str] | None = None, with_validation: bool = True,
                 with_transform: bool = False, prefect_flow_run_id: str | None = None,
                 **options: Any) -> PipelineResult:
    """Load (and validate) datasets parents-first, then optionally run dbt.

    The transform runs ONLY when every dataset succeeded. Otherwise the
    warehouse keeps its last good, consistent state: it never mixes today's
    orders with yesterday's order items.
    """
    if datasets is None:   # what the source is configured to load (UC-03)
        engine = options.get("engine") or get_engine()
        with Session(engine) as session:
            datasets = datasets_of(get_source(session, source_name))
    wanted = set(datasets)
    ordered = [d for d in DATASETS if d in wanted]
    result = PipelineResult([
        ingest_and_validate(source_name, d, mode, with_validation, prefect_flow_run_id,
                            **options)
        for d in ordered
    ])
    if not with_transform:
        return result

    failed = [r.dataset for r in result.datasets if not r.ok]
    if failed:
        result.transform_problem = (f"skipped: {', '.join(failed)} had problems, "
                                    "so the warehouse keeps its last good state")
        return result
    try:
        result.transform = run_transform(engine=options.get("engine"),
                                         prefect_flow_run_id=prefect_flow_run_id)
    except TransformFailed as exc:
        result.transform, result.transform_problem = exc.summary, f"failed: {exc.summary.error}"
    return result


@dataclass
class ReprocessResult:
    validations: list[ValidationSummary]
    problems: list[str]
    transform: TransformSummary | None = None
    transform_problem: str | None = None

    @property
    def ok(self) -> bool:
        return not self.problems and self.transform_problem is None


def runs_to_reprocess(session: Session, source_id: int, dataset: str) -> list[int]:
    """Successful ingestion runs whose data is (partly) blocked: their latest validation
    failed, or quarantined some records. Those are the ones worth re-validating."""
    runs = session.scalars(select(PipelineRun.id).where(
        PipelineRun.source_id == source_id, PipelineRun.dataset == dataset,
        PipelineRun.status == "success").order_by(PipelineRun.id)).all()
    todo = []
    for run_id in runs:
        latest = session.scalar(select(ValidationRun).where(ValidationRun.ingest_run_id == run_id)
                                .order_by(ValidationRun.id.desc()).limit(1))
        if latest is None or latest.status != "success" or latest.rows_quarantined > 0:
            todo.append(run_id)
    return todo


def reprocess(source_name: str, datasets: list[str] | None = None, *,
              with_transform: bool = True, engine: Engine | None = None) -> ReprocessResult:
    """Workflow D: after a mapping or rule was corrected, validate the affected
    ingestion runs again (parents first) and rebuild the warehouse.

    Raw is never changed; re-validating replaces the run's quarantine entries, so
    records that pass the corrected rule flow into staging on the next build."""
    engine = engine or get_engine()
    with Session(engine) as session:
        source = get_source(session, source_name)
        wanted = set(datasets or datasets_of(source))
        plan = [(d, runs_to_reprocess(session, source.id, d)) for d in DATASETS if d in wanted]

    result = ReprocessResult([], [])
    for dataset, run_ids in plan:
        for run_id in run_ids:
            try:
                result.validations.append(run_validation(source_name, dataset, run_id,
                                                         engine=engine))
            except ValidationFailed as exc:
                result.validations.append(exc.summary)
                result.problems.append(f"{dataset} run {run_id}: {exc.summary.error}")
            except ValidationError as exc:
                result.problems.append(f"{dataset} run {run_id}: {exc}")
    if not with_transform:
        return result
    if result.problems:
        result.transform_problem = "skipped: some validations failed"
        return result
    try:
        result.transform = run_transform(engine=engine)
    except TransformFailed as exc:
        result.transform, result.transform_problem = exc.summary, f"failed: {exc.summary.error}"
    return result
