"""Freshness: how old is the newest GOOD data for each dataset? (FR monitoring)

"Good" = an ingestion run that succeeded AND whose validation succeeded.
A dataset is "stale" when that is older than `max_age`, or "never" if it has
never had good data. Dashboards built on stale data should say so.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from commercelake.core.datasets import DATASETS
from commercelake.core.db import get_engine
from commercelake.core.models import Checkpoint, Source, ValidationRun

DEFAULT_MAX_AGE = timedelta(hours=24)


@dataclass
class Freshness:
    source: str
    dataset: str
    last_good_at: datetime | None
    checkpoint: str | None
    age: timedelta | None
    status: str


def freshness(engine: Engine | None = None, max_age: timedelta = DEFAULT_MAX_AGE,
              now: datetime | None = None, configured_only: bool = False) -> list[Freshness]:
    """`configured_only`: only the datasets each source is set up to load (UC-03)."""
    engine = engine or get_engine()
    now = now or datetime.now(UTC)
    with Session(engine) as session:
        last_good = {(source_id, dataset): finished
                     for source_id, dataset, finished in session.execute(
                         select(ValidationRun.source_id, ValidationRun.dataset,
                                func.max(ValidationRun.finished_at))
                         .where(ValidationRun.status == "success")
                         .group_by(ValidationRun.source_id, ValidationRun.dataset))}
        checkpoints = {(c.source_id, c.dataset): c.cursor_value
                       for c in session.scalars(select(Checkpoint))}
        sources = session.scalars(select(Source).order_by(Source.name)).all()

        rows = []
        for source in sources:
            wanted = source.datasets if configured_only and source.datasets else DATASETS
            for dataset in [d for d in DATASETS if d in wanted]:
                at = last_good.get((source.id, dataset))
                age = now - at if at else None
                status = "never" if at is None else ("stale" if age > max_age else "fresh")
                rows.append(Freshness(source.name, dataset, at,
                                      checkpoints.get((source.id, dataset)), age, status))
    return rows
