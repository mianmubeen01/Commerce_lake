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
