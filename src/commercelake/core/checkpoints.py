"""Checkpoints: the "bookmark" for incremental loading, one per source + dataset.

Three rules keep incremental loading safe:

1. MOVE ONLY AFTER SUCCESS. The checkpoint is advanced inside the same database
   transaction that marks validation as successful. If anything fails, it stays.
2. ONLY FORWARD. A checkpoint never moves back (e.g. when re-validating an old run).
3. ONLY FROM VALID RECORDS. A bad value like "2026-13-45T25:61:00Z" sorts after
   every real date. If it set the checkpoint, all real data after it would be skipped.

Reading uses an INCLUSIVE boundary (cursor >= checkpoint): records at exactly the
checkpoint time are read again. That costs a few duplicate rows, which staging
removes; the alternative (>) can silently miss records that share a timestamp.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime

from sqlalchemy import Connection, func, select
from sqlalchemy.dialects.postgresql import insert

from commercelake.core.datasets import DatasetSpec
from commercelake.core.models import Checkpoint


def normalize_cursor(spec: DatasetSpec, value) -> str | None:
    """One text format per cursor type, so text comparison = time comparison.

    Timestamps -> "YYYY-MM-DDTHH:MM:SSZ" in UTC. Dates -> "YYYY-MM-DD".
    Returns None for empty or unparseable values (they never move a checkpoint).
    """
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    try:
        if spec.cursor_field.endswith("_date") and "T" not in text:
            return date.fromisoformat(text).isoformat()
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def max_cursor(spec: DatasetSpec, payloads: Iterable[dict]) -> str | None:
    values = [normalize_cursor(spec, p.get(spec.cursor_field)) for p in payloads]
    return max((v for v in values if v), default=None)


def get_checkpoint(conn: Connection, source_id: int, dataset: str) -> str | None:
    return conn.scalar(select(Checkpoint.cursor_value).where(
        Checkpoint.source_id == source_id, Checkpoint.dataset == dataset))


def advance_checkpoint(conn: Connection, source_id: int, dataset: str,
                       run_id: int, value: str) -> str:
    """Set the checkpoint to `value` if that is further than now. Returns the result.

    One SQL statement (an "upsert"), so two runs at the same time cannot
    move it backwards between a read and a write.
    """
    table = Checkpoint.__table__
    stmt = insert(table).values(source_id=source_id, dataset=dataset,
                                cursor_value=value, run_id=run_id)
    stmt = stmt.on_conflict_do_update(
        index_elements=[table.c.source_id, table.c.dataset],
        set_={"cursor_value": stmt.excluded.cursor_value, "run_id": stmt.excluded.run_id,
              "updated_at": func.now()},
        where=table.c.cursor_value.is_(None) | (stmt.excluded.cursor_value > table.c.cursor_value),
    )
    conn.execute(stmt)
    return get_checkpoint(conn, source_id, dataset)
