"""Alerts (UC-16, Notification Service): list, acknowledge, check freshness now."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from commercelake.api.deps import DbEngine, DbSession, Operator, Page, Viewer
from commercelake.api.schemas import AlertOut
from commercelake.core import alerts
from commercelake.core.models import Alert

router = APIRouter(tags=["alerts"])


@router.get("/alerts", response_model=list[AlertOut])
def list_alerts(session: DbSession, _: Viewer, page: Page, open_only: bool = False,
                kind: str | None = None, severity: str | None = None) -> list[Alert]:
    query = select(Alert)
    if open_only:
        query = query.where(Alert.acknowledged_at.is_(None))
    if kind:
        query = query.where(Alert.kind == kind)
    if severity:
        query = query.where(Alert.severity == severity)
    return list(session.scalars(query.order_by(Alert.id.desc())
                                .limit(page.limit).offset(page.offset)))


@router.post("/alerts/{alert_id}/ack", response_model=AlertOut)
def acknowledge_alert(alert_id: int, session: DbSession, user: Operator) -> Alert:
    """Mark an alert as seen/handled. A new stale-data alert for the same dataset can
    only be raised after the open one was acknowledged (no alert storms)."""
    alert = alerts.acknowledge(session, alert_id, user.id)
    if alert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No alert with id {alert_id}")
    return alert


@router.post("/alerts/check-freshness", response_model=list[AlertOut])
def check_freshness_now(engine: DbEngine, session: DbSession, _: Operator,
                        max_age_hours: Annotated[float, Query(gt=0)] = 24) -> list[Alert]:
    """Raise stale-data alerts now (the scheduler does this after every load)."""
    ids = alerts.check_freshness(engine, max_age=timedelta(hours=max_age_hours))
    return list(session.scalars(select(Alert).where(Alert.id.in_(ids)))) if ids else []
