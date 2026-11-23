"""Register and test data sources (UC-01, UC-02).

This is plain Python with no web or CLI code, so the CLI now and the
API endpoints on Day 5 can both use the same functions.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from commercelake.connectors import ConnectionResult, Connector, build_connector, validate_config
from commercelake.core.models import Source
from commercelake.core.security import safe_error_message

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,99}$")

ConnectorFactory = Callable[[str, dict[str, Any]], Connector]


class SourceError(Exception):
    """Base for problems with source registration/testing (message safe to show)."""


class DuplicateSource(SourceError):
    pass


class SourceNotFound(SourceError):
    pass


class InvalidSourceConfig(SourceError):
    pass


def register_source(session: Session, name: str, source_type: str,
                    config: dict[str, Any]) -> Source:
    if not NAME_PATTERN.match(name):
        raise InvalidSourceConfig(
            "Name must be 2-100 chars: lowercase letters, digits and '_' (start with a letter)")
    try:
        checked = validate_config(source_type, config)
    except ValueError as exc:
        raise InvalidSourceConfig(f"Invalid {source_type} config: {exc}") from None

    if session.scalar(select(Source).where(Source.name == name)):
        raise DuplicateSource(f"A source named '{name}' already exists")

    source = Source(name=name, source_type=source_type, config=checked)
    session.add(source)
    session.commit()
    return source


MIN_SCHEDULE_MINUTES, MAX_SCHEDULE_MINUTES = 5, 7 * 24 * 60


def required_parents(dataset: str) -> set[str]:
    """Every dataset `dataset` references, directly or through its parents
    (order_items -> orders -> customers, ...). Validation needs them loaded first."""
    from commercelake.validation.rules import CONTRACTS

    found: set[str] = set()
    todo = list(CONTRACTS[dataset].parents)
    while todo:
        parent = todo.pop()
        if parent not in found:
            found.add(parent)
            todo.extend(CONTRACTS[parent].parents)
    return found


def configure_ingestion(session: Session, name: str, *, datasets: list[str] | None,
                        mode: str, schedule_minutes: int | None) -> Source:
    """Save which datasets to load, the default mode and the schedule (UC-03).

    Rejected (InvalidSourceConfig, nothing saved) when: the source has no passing
    connection test, a dataset is unknown or misses a dataset it references, the
    mode is unknown, or the schedule is outside 5 min .. 7 days."""
    from commercelake.core.datasets import DATASETS
    from commercelake.core.models import RUN_MODES

    source = get_source(session, name)
    if not source.last_test_ok:
        raise InvalidSourceConfig(f"Test the connection of '{name}' first; "
                                  "only a source that passed its test can be configured")
    if mode not in RUN_MODES:
        raise InvalidSourceConfig(f"Mode must be one of: {', '.join(RUN_MODES)}")
    if schedule_minutes is not None and not (
            MIN_SCHEDULE_MINUTES <= schedule_minutes <= MAX_SCHEDULE_MINUTES):
        raise InvalidSourceConfig(f"Schedule must be between {MIN_SCHEDULE_MINUTES} minutes "
                                  f"and {MAX_SCHEDULE_MINUTES // 1440} days")

    chosen: list[str] | None = None
    if datasets is not None:
        if not datasets:
            raise InvalidSourceConfig("Choose at least one dataset")
        unknown = sorted(set(datasets) - set(DATASETS))
        if unknown:
            raise InvalidSourceConfig(f"Unknown dataset(s): {', '.join(unknown)}")
        missing = sorted({p for d in datasets for p in required_parents(d)} - set(datasets))
        if missing:
            raise InvalidSourceConfig(
                f"Also select {', '.join(missing)}: the chosen datasets reference them, "
                "and references are validated against them")
        chosen = [d for d in DATASETS if d in set(datasets)]   # parents first
        if chosen == list(DATASETS):
            chosen = None                                       # "all" stays "all"

    source.datasets = chosen
    source.ingest_mode = mode
    source.schedule_minutes = schedule_minutes
    session.commit()
    return source


def datasets_of(source: Source) -> list[str]:
    """The datasets this source loads, parents first."""
    from commercelake.core.datasets import DATASETS

    wanted = set(source.datasets or DATASETS)
    return [d for d in DATASETS if d in wanted]


def get_source(session: Session, name: str) -> Source:
    source = session.scalar(select(Source).where(Source.name == name))
    if source is None:
        raise SourceNotFound(f"No source named '{name}'")
    return source


def list_sources(session: Session) -> list[Source]:
    return list(session.scalars(select(Source).order_by(Source.name)))


def test_source(session: Session, name: str,
                connector_factory: ConnectorFactory = build_connector) -> ConnectionResult:
    """Try to connect and record the result. Never reads or stores data."""
    source = get_source(session, name)
    try:
        result = connector_factory(source.source_type, source.config).test_connection()
    except Exception as exc: 
        result = ConnectionResult(False, f"Connection test error: {safe_error_message(exc)}")

    source.last_tested_at = datetime.now(UTC)
    source.last_test_ok = result.ok
    source.last_test_message = result.message
    source.status = "active" if result.ok else "error"
    session.commit()
    return result


test_source.__test__ = False  
