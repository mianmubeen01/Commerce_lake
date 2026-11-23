"""Start the pipeline or a transform (operator or admin). They run in the background:
the request returns 202 right away and the client follows GET /runs and
GET /transform-runs, where every step records its own result."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from sqlalchemy import Engine, select

from commercelake.api.deps import DbEngine, DbSession, Operator, Page, Viewer
from commercelake.api.schemas import AcceptedOut, PipelineRunIn, ReprocessIn, TransformRunOut
from commercelake.core.checkpoints import get_checkpoint
from commercelake.core.datasets import DATASETS
from commercelake.core.models import TransformRun
from commercelake.core.sources import datasets_of, get_source
from commercelake.pipelines.run import reprocess, run_pipeline
from commercelake.pipelines.transform import TransformFailed, run_transform

router = APIRouter(tags=["pipeline"])
log = logging.getLogger(__name__)


def _pipeline_job(engine: Engine, body: PipelineRunIn) -> None:
    try:
        result = run_pipeline(body.source, body.mode, body.datasets,
                              with_transform=body.with_transform, engine=engine)
        log.info("pipeline %s %s finished ok=%s", body.source, body.mode, result.ok)
    except Exception:
        log.exception("pipeline %s %s crashed", body.source, body.mode)


def _reprocess_job(engine: Engine, body: ReprocessIn) -> None:
    try:
        result = reprocess(body.source, body.datasets, with_transform=body.with_transform,
                           engine=engine)
        log.info("reprocess %s finished ok=%s problems=%s", body.source, result.ok,
                 result.problems)
    except Exception:
        log.exception("reprocess %s crashed", body.source)


def _transform_job(engine: Engine) -> None:
    try:
        run_transform(engine=engine)
    except TransformFailed as exc:
        log.warning("transform %s failed: %s", exc.summary.transform_run_id, exc.summary.error)
    except Exception:
        log.exception("transform crashed")


@router.post("/pipeline/run", response_model=AcceptedOut,
             status_code=status.HTTP_202_ACCEPTED)
def start_pipeline(body: PipelineRunIn, tasks: BackgroundTasks, session: DbSession,
                   engine: DbEngine, _: Operator) -> AcceptedOut:
    source = get_source(session, body.source)
    if not source.last_test_ok:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Source '{body.source}' has no passing connection test. "
                            f"Call POST /sources/{body.source}/test first.")
    unknown = sorted(set(body.datasets or []) - set(DATASETS))
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Unknown dataset(s): {', '.join(unknown)}")
    # Not given = what the source is configured for (UC-03).
    body = body.model_copy(update={"mode": body.mode or source.ingest_mode,
                                   "datasets": body.datasets or datasets_of(source)})
    if body.mode == "incremental":
        conn = session.connection()
        missing = [d for d in body.datasets
                   if get_checkpoint(conn, source.id, d) is None]
        if missing:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"No checkpoint yet for: {', '.join(missing)}. "
                                "Run a historical load first.")

    tasks.add_task(_pipeline_job, engine, body)
    what = ("all datasets" if body.datasets == list(DATASETS) else ", ".join(body.datasets))
    return AcceptedOut(message=f"Started {body.mode} load of {body.source} ({what})"
                               f"{' + transform' if body.with_transform else ''}. "
                               "Follow it with GET /runs and GET /transform-runs.")


@router.post("/pipeline/reprocess", response_model=AcceptedOut,
             status_code=status.HTTP_202_ACCEPTED)
def start_reprocess(body: ReprocessIn, tasks: BackgroundTasks, session: DbSession,
                    engine: DbEngine, _: Operator) -> AcceptedOut:
    """Workflow D: after fixing a validation rule or mapping, re-validate the runs that
    have quarantined records (parents first) and rebuild the warehouse."""
    get_source(session, body.source)
    unknown = sorted(set(body.datasets or []) - set(DATASETS))
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Unknown dataset(s): {', '.join(unknown)}")
    tasks.add_task(_reprocess_job, engine, body)
    return AcceptedOut(message=f"Started re-validation of {body.source}"
                               f"{' + transform' if body.with_transform else ''}. "
                               "Follow it with GET /validation-runs.")


@router.post("/transform", response_model=AcceptedOut, status_code=status.HTTP_202_ACCEPTED)
def start_transform(tasks: BackgroundTasks, engine: DbEngine, _: Operator) -> AcceptedOut:
    tasks.add_task(_transform_job, engine)
    return AcceptedOut(message="Started dbt build. Follow it with GET /transform-runs.")


@router.get("/transform-runs", response_model=list[TransformRunOut])
def list_transform_runs(session: DbSession, _: Viewer, page: Page) -> list[TransformRunOut]:
    return list(session.scalars(select(TransformRun).order_by(TransformRun.id.desc())
                                .limit(page.limit).offset(page.offset)))
