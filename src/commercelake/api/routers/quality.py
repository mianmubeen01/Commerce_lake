"""Data quality: validation runs, per-rule results and quarantined records."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from commercelake.api.deps import DbSession, Page, Viewer
from commercelake.api.schemas import (
    QualityResultOut,
    QuarantineOut,
    ValidationRunOut,
    columns_of,
)
from commercelake.core.models import QualityResult, QuarantineRecord, Source, ValidationRun

router = APIRouter(tags=["quality"])


@router.get("/validation-runs", response_model=list[ValidationRunOut])
def list_validation_runs(session: DbSession, _: Viewer, page: Page,
                         source: str | None = None, dataset: str | None = None,
                         run_status: Annotated[str | None, Query(alias="status")] = None,
                         ) -> list[ValidationRunOut]:
    query = select(ValidationRun, Source.name).join(Source)
    if source:
        query = query.where(Source.name == source)
    if dataset:
        query = query.where(ValidationRun.dataset == dataset)
    if run_status:
        query = query.where(ValidationRun.status == run_status)
    rows = session.execute(query.order_by(ValidationRun.id.desc())
                           .limit(page.limit).offset(page.offset))
    return [ValidationRunOut.model_validate(columns_of(v, source=name)) for v, name in rows]


@router.get("/quality/results", response_model=list[QualityResultOut])
def list_quality_results(session: DbSession, _: Viewer, page: Page,
                         validation_run_id: int | None = None,
                         failed_only: bool = False) -> list[QualityResultOut]:
    query = select(QualityResult)
    if validation_run_id is not None:
        query = query.where(QualityResult.validation_run_id == validation_run_id)
    if failed_only:
        query = query.where(QualityResult.failed > 0)
    return list(session.scalars(query.order_by(QualityResult.id.desc())
                                .limit(page.limit).offset(page.offset)))


@router.get("/quarantine", response_model=list[QuarantineOut])
def list_quarantine(session: DbSession, user: Viewer, page: Page,
                    dataset: str | None = None,
                    validation_run_id: int | None = None) -> list[QuarantineOut]:
    """Records that failed validation, with every reason. The raw payload is
    shown only to admins, because it can contain personal data."""
    query = select(QuarantineRecord, Source.name).join(Source)
    if dataset:
        query = query.where(QuarantineRecord.dataset == dataset)
    if validation_run_id is not None:
        query = query.where(QuarantineRecord.validation_run_id == validation_run_id)
    rows = session.execute(query.order_by(QuarantineRecord.id.desc())
                           .limit(page.limit).offset(page.offset))
    out = []
    for record, name in rows:
        data = columns_of(record, source=name)
        if user.role != "admin":
            data["payload"] = None
        out.append(QuarantineOut.model_validate(data))
    return out
