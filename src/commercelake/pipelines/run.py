"""One dataset, end to end: ingest, then validate exactly that ingestion run.
Also: retry a failed run (UC-10).

Plain Python (no Prefect), so the CLI's --no-prefect mode and tests can use it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from commercelake.core.db import get_engine
from commercelake.core.models import PipelineRun, Source
from commercelake.core.sources import SourceError
from commercelake.pipelines.ingest import IngestionFailed, RunSummary, run_ingestion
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
    try:
        result.ingest = run_ingestion(source_name, dataset, mode,
                                      prefect_flow_run_id=prefect_flow_run_id,
                                      retry_of=retry_of, **options)
    except IngestionFailed as exc:
        result.ingest, result.problem = exc.summary, f"ingest failed: {exc.summary.error}"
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
    except ValidationError as exc:
        result.problem = f"validation not started: {exc}"
    return result


def retry_run(run_id: int, *, engine: Engine | None = None, **options: Any) -> DatasetResult:
    """Run a failed ingestion again: same source, dataset and mode.

    Safe because a failed run left no data and did not move the checkpoint, so an
    incremental retry reads from exactly the same point as the failed run.
    """
    engine = engine or get_engine()
    with Session(engine) as session:
        old = session.get(PipelineRun, run_id)
        if old is None:
            raise SourceError(f"No pipeline run with id {run_id}")
        if old.status == "running":
            raise SourceError(f"Run {run_id} is still running")
        if old.status == "success":
            raise SourceError(f"Run {run_id} succeeded; nothing to retry. "
                              "To re-check its data, use the validate command.")
        newer = session.scalar(
            select(PipelineRun.id).where(
                PipelineRun.source_id == old.source_id, PipelineRun.dataset == old.dataset,
                PipelineRun.status == "success", PipelineRun.id > old.id)
            .order_by(PipelineRun.id).limit(1))
        if newer:
            raise SourceError(f"Run {run_id} was already replaced by successful run {newer}")
        if old.attempt >= MAX_ATTEMPTS:
            raise SourceError(f"Run {run_id} is attempt {old.attempt} of {MAX_ATTEMPTS}. "
                              "Fix the cause, then start a new load.")
        source_name = session.get(Source, old.source_id).name
        session.expunge(old)

    return ingest_and_validate(source_name, old.dataset, old.mode, retry_of=old,
                               engine=engine, **options)
