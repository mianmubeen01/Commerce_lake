"""Shared FastAPI dependencies: who is calling (users + roles) and which database.

The client sends `Authorization: Bearer <access token>` (from POST /auth/login).
Roles, lowest to highest:  viewer (read)  <  operator (+ run pipelines)  <  admin
(+ manage users). The user and role are read from the DATABASE on every request,
so a role change or deactivation works on the very next request.
Fail closed: if JWT_SECRET is not configured, protected endpoints answer 503.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Query, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from commercelake.core.auth import ROLE_RANK, AuthError, TokenSettings, user_from_access_token
from commercelake.core.config import ApiSettings, get_api_settings
from commercelake.core.db import ReaderNotConfigured, get_engine, get_reader_engine
from commercelake.core.models import User

# HTTPBearer also makes Swagger (/docs) show an "Authorize" button for the token.
bearer = HTTPBearer(auto_error=False)
MIN_SECRET_LENGTH = 32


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


# ---- tokens + users -----------------------------------------------------------------
def token_settings(settings: Annotated[ApiSettings, Depends(get_api_settings)]) -> TokenSettings:
    secret = settings.jwt_secret.get_secret_value() if settings.jwt_secret else ""
    if len(secret) < MIN_SECRET_LENGTH or secret.startswith("change-me"):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Login is not configured (JWT_SECRET, at least 32 characters)")
    return TokenSettings(secret, settings.access_token_minutes, settings.refresh_token_days)


Tokens = Annotated[TokenSettings, Depends(token_settings)]
UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}


def logged_in_user(request: Request, session: DbSession, tokens: Tokens,
                   creds: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
                   ) -> User:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Log in first", UNAUTHORIZED)
    try:
        user = user_from_access_token(session, creds.credentials, tokens)
    except AuthError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc), UNAUTHORIZED) from None
    if user.must_change_password and request.url.path not in PASSWORD_CHANGE_PATHS:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Change your password first "
                            "(POST /auth/change-password)")
    return user


PASSWORD_CHANGE_PATHS = {"/auth/me", "/auth/change-password"}
CurrentUser = Annotated[User, Depends(logged_in_user)]


def require_role(minimum: str) -> Callable[..., User]:
    """Dependency factory: require at least `minimum` and return the logged-in user."""

    def check(user: CurrentUser) -> User:
        if ROLE_RANK[user.role] < ROLE_RANK[minimum]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"This needs the {minimum} role")
        return user

    return check


Viewer = Annotated[User, Depends(require_role("viewer"))]
Operator = Annotated[User, Depends(require_role("operator"))]
Admin = Annotated[User, Depends(require_role("admin"))]


class PageParams:
    """?limit=&offset= for every list endpoint (lists are newest first)."""

    def __init__(self, limit: Annotated[int, Query(ge=1, le=500)] = 50,
                 offset: Annotated[int, Query(ge=0)] = 0) -> None:
        self.limit, self.offset = limit, offset


Page = Annotated[PageParams, Depends()]
