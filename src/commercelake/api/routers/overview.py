"""One call for the home page: platform health at a glance."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select

from commercelake.api.deps import DbEngine, DbSession, Viewer
from commercelake.core.models import (
    Alert,
    PipelineRun,
    QuarantineRecord,
    Source,
    TransformRun,
    ValidationRun,
)
from commercelake.pipelines.monitor import freshness

router = APIRouter(tags=["overview"])


@router.get("/overview")
def overview(session: DbSession, engine: DbEngine, _: Viewer) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(hours=24)
    runs = dict(session.execute(select(PipelineRun.status, func.count())
                                .where(PipelineRun.started_at >= since)
                                .group_by(PipelineRun.status)).all())
    last_transform = session.scalar(select(TransformRun).order_by(TransformRun.id.desc())
                                    .limit(1))
    last_good_transform = session.scalar(select(TransformRun.finished_at)
                                         .where(TransformRun.status == "success")
                                         .order_by(TransformRun.id.desc()).limit(1))
    fresh = freshness(engine, configured_only=True)
    checked, quarantined = session.execute(
        select(func.coalesce(func.sum(ValidationRun.rows_checked), 0),
               func.coalesce(func.sum(ValidationRun.rows_quarantined), 0))
        .where(ValidationRun.status == "success")).one()
    recent_failures = session.execute(
        select(PipelineRun.id, Source.name, PipelineRun.dataset, PipelineRun.error_message,
               PipelineRun.started_at).join(Source)
        .where(PipelineRun.status == "failed").order_by(PipelineRun.id.desc()).limit(5)).all()
    return {
        "sources": {
            "total": session.scalar(select(func.count()).select_from(Source)),
            "healthy": session.scalar(select(func.count()).select_from(Source)
                                      .where(Source.last_test_ok.is_(True))),
        },
        "runs_24h": {"success": runs.get("success", 0), "failed": runs.get("failed", 0),
                     "running": runs.get("running", 0)},
        "open_alerts": session.scalar(select(func.count()).select_from(Alert)
                                      .where(Alert.acknowledged_at.is_(None))),
        "freshness": {s: sum(1 for f in fresh if f.status == s)
                      for s in ("fresh", "stale", "never")},
        "quality": {"rows_checked": int(checked), "rows_quarantined": int(quarantined),
                    "quarantine_total": session.scalar(
                        select(func.count()).select_from(QuarantineRecord)),
                    "valid_rate": round(1 - quarantined / checked, 4) if checked else None},
        "last_transform": None if last_transform is None else {
            "id": last_transform.id, "status": last_transform.status,
            "started_at": last_transform.started_at, "finished_at": last_transform.finished_at,
            "models_built": last_transform.models_built,
            "tests_passed": last_transform.tests_passed,
            "tests_failed": last_transform.tests_failed,
            "error_message": last_transform.error_message},
        "warehouse_updated_at": last_good_transform,
        "recent_failures": [{"run_id": r.id, "source": r.name, "dataset": r.dataset,
                             "error": r.error_message, "at": r.started_at}
                            for r in recent_failures],
    }
