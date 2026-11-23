"""Pipeline runs, retry (UC-09, UC-10), checkpoints and freshness."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from commercelake.api.deps import DbEngine, DbSession, Operator, Page, Viewer
from commercelake.api.schemas import (
    CheckpointOut,
    DatasetResultOut,
    FreshnessOut,
    QualityResultOut,
    RunDetailOut,
    RunOut,
    ValidationRunOut,
    columns_of,
)
from commercelake.core.models import Checkpoint, PipelineRun, QualityResult, Source, ValidationRun
from commercelake.pipelines.monitor import freshness
from commercelake.pipelines.run import DatasetResult, retry_eligibility, retry_run

router = APIRouter(tags=["runs"])


@router.get("/runs", response_model=list[RunOut])
def list_runs(session: DbSession, _: Viewer, page: Page,
              source: str | None = None, dataset: str | None = None,
              run_status: Annotated[str | None, Query(alias="status")] = None) -> list[RunOut]:
    query = select(PipelineRun, Source.name).join(Source)
    if source:
        query = query.where(Source.name == source)
    if dataset:
        query = query.where(PipelineRun.dataset == dataset)
    if run_status:
        query = query.where(PipelineRun.status == run_status)
    rows = session.execute(query.order_by(PipelineRun.id.desc())
                           .limit(page.limit).offset(page.offset))
    return [RunOut.model_validate(columns_of(run, source=name)) for run, name in rows]


@router.get("/runs/{run_id}", response_model=RunDetailOut)
def get_run(run_id: int, session: DbSession, _: Viewer) -> RunDetailOut:
    """Everything needed to investigate a run (UC-18): the error, which step failed,
    the validation and its failed rules, the source + checkpoint, the retry chain,
    and whether (or why not) it can be retried."""
    row = session.execute(select(PipelineRun, Source).join(Source)
                          .where(PipelineRun.id == run_id)).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No pipeline run with id {run_id}")
    run, source = row
    name = source.name
    vrun = session.scalar(select(ValidationRun).where(ValidationRun.ingest_run_id == run_id)
                          .order_by(ValidationRun.id.desc()).limit(1))
    validation = ValidationRunOut.model_validate(columns_of(vrun, source=name)) if vrun else None
    failed_rules = []
    if vrun:
        failed_rules = [QualityResultOut.model_validate(q) for q in session.scalars(
            select(QualityResult).where(QualityResult.validation_run_id == vrun.id,
                                        QualityResult.failed > 0)
            .order_by(QualityResult.failed.desc()))]

    failed_step = None
    if run.status == "failed":
        failed_step = "ingest"
    elif vrun is not None and vrun.status == "failed":
        failed_step = "validate"

    checkpoint = session.get(Checkpoint, (run.source_id, run.dataset))
    chain = _retry_chain(session, run)
    reason = retry_eligibility(session, run_id) if run.status == "failed" else (
        "Only failed ingestion runs can be retried")
    return RunDetailOut.model_validate(columns_of(
        run, source=name, validation=validation, source_type=source.source_type,
        failed_step=failed_step, retryable=reason is None, retry_blocked_reason=reason,
        checkpoint=CheckpointOut(source=name, dataset=checkpoint.dataset,
                                 cursor_value=checkpoint.cursor_value, run_id=checkpoint.run_id,
                                 updated_at=checkpoint.updated_at) if checkpoint else None,
        attempts=[RunOut.model_validate(columns_of(r, source=name)) for r in chain],
        failed_rules=failed_rules))


def _retry_chain(session, run: PipelineRun) -> list[PipelineRun]:
    """All attempts linked to this run (first try .. latest retry), oldest first."""
    root = run
    while root.retry_of_run_id:
        root = session.get(PipelineRun, root.retry_of_run_id)
    chain, todo = [], [root]
    while todo:
        current = todo.pop()
        chain.append(current)
        todo.extend(session.scalars(select(PipelineRun)
                                    .where(PipelineRun.retry_of_run_id == current.id)))
    return sorted(chain, key=lambda r: r.id)


@router.post("/runs/{run_id}/retry", response_model=DatasetResultOut)
def retry(run_id: int, session: DbSession, engine: DbEngine, _: Operator,
          with_transform: bool = True) -> DatasetResultOut:
    """Run a failed ingestion again (one dataset, so it runs while you wait).
    With `with_transform` (default), the warehouse is rebuilt afterwards when every
    dataset of the source is in a good state again."""
    if session.get(PipelineRun, run_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No pipeline run with id {run_id}")
    return dataset_result_out(retry_run(run_id, engine=engine, with_transform=with_transform))


def dataset_result_out(r: DatasetResult) -> DatasetResultOut:
    v = r.validation
    return DatasetResultOut(
        dataset=r.dataset, ok=r.ok, problem=r.problem,
        run_id=r.ingest.run_id if r.ingest else None,
        rows_stored=r.ingest.rows_stored if r.ingest else None,
        validation_status=v.status if v else None,
        rows_valid=v.rows_valid if v else None,
        rows_quarantined=v.rows_quarantined if v else None,
        checkpoint=v.checkpoint if v else None,
        transform_status=r.transform.status if r.transform else None,
        transform_problem=r.transform_problem)


@router.get("/checkpoints", response_model=list[CheckpointOut])
def list_checkpoints(session: DbSession, _: Viewer) -> list[CheckpointOut]:
    rows = session.execute(select(Checkpoint, Source.name).join(Source)
                           .order_by(Source.name, Checkpoint.dataset))
    return [CheckpointOut(source=name, dataset=c.dataset, cursor_value=c.cursor_value,
                          run_id=c.run_id, updated_at=c.updated_at) for c, name in rows]


@router.get("/freshness", response_model=list[FreshnessOut])
def get_freshness(engine: DbEngine, _: Viewer,
                  max_age_hours: Annotated[float, Query(gt=0)] = 24) -> list[FreshnessOut]:
    return [FreshnessOut(source=f.source, dataset=f.dataset, status=f.status,
                         last_good_at=f.last_good_at, checkpoint=f.checkpoint,
                         age_hours=round(f.age.total_seconds() / 3600, 2) if f.age else None)
            for f in freshness(engine, max_age=timedelta(hours=max_age_hours))]
