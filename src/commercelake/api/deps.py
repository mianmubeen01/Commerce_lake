"""Shared FastAPI dependencies: who is calling (roles) and which database to use.

Roles: the client sends `X-API-Key: <key>`.
  viewer -> every GET endpoint
  admin  -> everything, including the POST actions
Fail closed: if no keys are configured, protected endpoints answer 503.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Security, status
from fastapi.security import APIKeyHeader
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from commercelake.core.config import ApiSettings, get_api_settings
from commercelake.core.db import ReaderNotConfigured, get_engine, get_reader_engine

ROLE_RANK = {"viewer": 1, "admin": 2}

# APIKeyHeader also makes Swagger (/docs) show an "Authorize" button for the key.
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _matches(given: str, configured) -> bool:
    return configured is not None and secrets.compare_digest(
        given.encode(), configured.get_secret_value().encode())


def role_for_key(key: str | None, settings: ApiSettings) -> str | None:
    if not key:
        return None
    if _matches(key, settings.admin_api_key):
        return "admin"
    if _matches(key, settings.viewer_api_key):
        return "viewer"
    return None


def require_role(minimum: str) -> Callable[..., str]:
    """Dependency factory: require at least `minimum` and return the caller's role."""

    def check(key: Annotated[str | None, Security(api_key_header)],
              settings: Annotated[ApiSettings, Depends(get_api_settings)]) -> str:
        if settings.admin_api_key is None and settings.viewer_api_key is None:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                                "API keys are not configured")
        role = role_for_key(key, settings)
        if role is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or wrong X-API-Key")
        if ROLE_RANK[role] < ROLE_RANK[minimum]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"This needs the {minimum} role")
        return role

    return check


Viewer = Annotated[str, Depends(require_role("viewer"))]
Admin = Annotated[str, Depends(require_role("admin"))]


# ---- databases (functions, so tests can swap them with dependency_overrides) ----
def db_engine() -> Engine:
    return get_engine()


def reader_engine() -> Engine:
    try:
        return get_reader_engine()
    except ReaderNotConfigured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "The SQL reader is not configured (READER_PASSWORD)") from None


def db_session(engine: Annotated[Engine, Depends(db_engine)]) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


DbEngine = Annotated[Engine, Depends(db_engine)]
ReaderEngine = Annotated[Engine, Depends(reader_engine)]
DbSession = Annotated[Session, Depends(db_session)]


class PageParams:
    """?limit=&offset= for every list endpoint (lists are newest first)."""

    def __init__(self, limit: Annotated[int, Query(ge=1, le=500)] = 50,
                 offset: Annotated[int, Query(ge=0)] = 0) -> None:
        self.limit, self.offset = limit, offset


Page = Annotated[PageParams, Depends()]
