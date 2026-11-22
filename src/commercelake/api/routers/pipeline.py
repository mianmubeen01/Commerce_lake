"""Start the pipeline or a transform (operator or admin). They run in the background:
the request returns 202 right away and the client follows GET /runs and
GET /transform-runs, where every step records its own result."""

from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from sqlalchemy import Engine, select

from commercelake.api.deps import DbEngine, DbSession, Operator, Page, Viewer
from commercelake.api.schemas import AcceptedOut, PipelineRunIn, TransformRunOut
from commercelake.core.checkpoints import get_checkpoint
from commercelake.core.datasets import DATASETS
from commercelake.core.models import TransformRun
from commercelake.core.sources import get_source
from commercelake.pipelines.run import run_pipeline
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
    if body.mode == "incremental":
        conn = session.connection()
        missing = [d for d in (body.datasets or DATASETS)
                   if get_checkpoint(conn, source.id, d) is None]
        if missing:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"No checkpoint yet for: {', '.join(missing)}. "
                                "Run a historical load first.")

    tasks.add_task(_pipeline_job, engine, body)
    what = ", ".join(body.datasets) if body.datasets else "all datasets"
    return AcceptedOut(message=f"Started {body.mode} load of {body.source} ({what})"
                               f"{' + transform' if body.with_transform else ''}. "
                               "Follow it with GET /runs and GET /transform-runs.")


@router.post("/transform", response_model=AcceptedOut, status_code=status.HTTP_202_ACCEPTED)
def start_transform(tasks: BackgroundTasks, engine: DbEngine, _: Operator) -> AcceptedOut:
    tasks.add_task(_transform_job, engine)
    return AcceptedOut(message="Started dbt build. Follow it with GET /transform-runs.")


@router.get("/transform-runs", response_model=list[TransformRunOut])
def list_transform_runs(session: DbSession, _: Viewer, page: Page) -> list[TransformRunOut]:
    return list(session.scalars(select(TransformRun).order_by(TransformRun.id.desc())
                                .limit(page.limit).offset(page.offset)))
