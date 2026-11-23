"""Alerts: the Notification Service (UC-16, Workflow C).

Every alert is RECORDED first (meta.alerts), then DELIVERED to the configured
channel. Recording never depends on delivery: if the webhook is down, the
alert is still in the table with `delivered = false` and the reason.

Channels:
  log      the mock channel: one WARNING line in the app log (always on)
  webhook  also POST the alert as JSON to ALERT_WEBHOOK_URL (e.g. a Slack-style hook)

Alerts never raise: a broken notification must never break a pipeline.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from commercelake.core.config import get_settings
from commercelake.core.models import Alert
from commercelake.core.security import redact

log = logging.getLogger("commercelake.alerts")

KINDS = ("ingest_failed", "validation_failed", "transform_failed", "stale_data",
         "run_interrupted")


@dataclass(frozen=True)
class AlertChannel:
    name: str = "log"
    webhook_url: str | None = None


def configured_channel() -> AlertChannel:
    try:
        s = get_settings()
    except Exception:  # settings not available (e.g. unit tests without .env)
        return AlertChannel()
    if s.alert_channel == "webhook" and s.alert_webhook_url:
        return AlertChannel("webhook", s.alert_webhook_url)
    return AlertChannel()


def _deliver(alert: Alert, channel: AlertChannel) -> tuple[bool, str | None]:
    log.warning("ALERT [%s] %s %s%s: %s", alert.severity.upper(), alert.kind,
                alert.source or "", f".{alert.dataset}" if alert.dataset else "", alert.message)
    if channel.name != "webhook" or not channel.webhook_url:
        return True, None
    payload = {"id": alert.id, "at": alert.at.isoformat() if alert.at else None,
               "kind": alert.kind, "severity": alert.severity, "source": alert.source,
               "dataset": alert.dataset, "message": alert.message,
               "ref": {"type": alert.ref_type, "id": alert.ref_id},
               "text": f"[CommerceLake] {alert.severity.upper()}: {alert.message}"}
    try:
        response = httpx.post(channel.webhook_url, json=payload, timeout=5)
        response.raise_for_status()
        return True, None
    except Exception as exc:
        return False, redact(f"{type(exc).__name__}: {exc}")[:300]


def raise_alert(engine: Engine, kind: str, message: str, *, severity: str = "critical",
                source: str | None = None, dataset: str | None = None,
                ref_type: str | None = None, ref_id: int | None = None,
                channel: AlertChannel | None = None) -> int | None:
    """Record + deliver one alert. Returns its id (None if even recording failed)."""
    channel = channel or configured_channel()
    try:
        with Session(engine) as session:
            alert = Alert(kind=kind, severity=severity, source=source, dataset=dataset,
                          message=redact(message)[:1000], ref_type=ref_type, ref_id=ref_id,
                          channel=channel.name, at=datetime.now(UTC))
            session.add(alert)
            session.flush()
            alert.delivered, alert.delivery_error = _deliver(alert, channel)
            session.commit()
            return alert.id
    except Exception:
        log.exception("could not record alert %s: %s", kind, message)
        return None


def check_freshness(engine: Engine, max_age: timedelta | None = None,
                    channel: AlertChannel | None = None) -> list[int]:
    """Raise one `stale_data` alert per stale dataset, unless an OPEN (unacknowledged)
    stale alert for it already exists. Only datasets the source is configured to load
    are checked, and datasets that never loaded are not "stale" (nothing to go old)."""
    from commercelake.pipelines.monitor import freshness

    if max_age is None:
        try:
            max_age = timedelta(hours=get_settings().freshness_max_age_hours)
        except Exception:
            max_age = timedelta(hours=24)
    raised = []
    rows = [f for f in freshness(engine, max_age=max_age, configured_only=True)
            if f.status == "stale"]
    if not rows:
        return raised
    with Session(engine) as session:
        open_keys = set(session.execute(
            select(Alert.source, Alert.dataset)
            .where(Alert.kind == "stale_data", Alert.acknowledged_at.is_(None))).all())
    for f in rows:
        if (f.source, f.dataset) in open_keys:
            continue
        hours = f.age.total_seconds() / 3600 if f.age else 0
        alert_id = raise_alert(
            engine, "stale_data", severity="warning", source=f.source, dataset=f.dataset,
            message=(f"{f.source}.{f.dataset} is stale: newest good load is {hours:.1f} h old "
                     f"(limit {max_age.total_seconds() / 3600:.0f} h)"),
            channel=channel)
        if alert_id:
            raised.append(alert_id)
    return raised


def acknowledge(session: Session, alert_id: int, user_id: int | None) -> Alert | None:
    alert = session.get(Alert, alert_id)
    if alert is None:
        return None
    if alert.acknowledged_at is None:
        alert.acknowledged_at = datetime.now(UTC)
        alert.acknowledged_by_id = user_id
        session.commit()
    return alert
