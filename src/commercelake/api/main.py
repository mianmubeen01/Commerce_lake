"""CommerceLake backend API. Routers call the same functions as the CLI;
there is no business logic here. Docs: http://localhost:8000/docs"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from commercelake.api.routers import (
    alerts,
    analytics,
    auth,
    overview,
    pipeline,
    quality,
    runs,
    sources,
    users,
    warehouse,
)
from commercelake.core.auth import AuthError, NotAllowed, UserError, UserExists, UserNotFound
from commercelake.core.config import get_api_settings
from commercelake.core.db import get_session
from commercelake.core.security import safe_error_message
from commercelake.core.sources import (
    DuplicateSource,
    InvalidSourceConfig,
    SourceError,
    SourceNotFound,
)

DbSession = Annotated[Session, Depends(get_session)]

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """On start: runs left 'running' by a previous (crashed/restarted) API process can
    never finish. Mark them failed so they show up as retryable, not stuck forever."""
    try:
        from commercelake.core.config import get_settings
        from commercelake.pipelines.run import recover_interrupted_runs

        minutes = get_settings().stuck_run_minutes
        counts = recover_interrupted_runs(older_than=timedelta(minutes=minutes))
        if any(counts.values()):
            log.warning("marked interrupted runs as failed: %s", counts)
    except Exception:  # never block the API start (e.g. database not ready yet)
        log.exception("could not check for interrupted runs")
    yield


app = FastAPI(title="CommerceLake API", version="0.3.0", lifespan=lifespan,
              description="E-commerce data platform: sources, pipelines, data quality, "
                          "warehouse, analytics. Log in with POST /auth/login, then "
                          "click Authorize and paste the access_token.")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_api_settings().frontend_origin],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Content-Disposition", "X-Truncated"],
)

for module in (auth, users, overview, sources, runs, quality, pipeline, warehouse, analytics,
               alerts):
    app.include_router(module.router)

ERROR_STATUS = {SourceNotFound: 404, DuplicateSource: 409, InvalidSourceConfig: 422}


ERROR_STATUS |= {AuthError: 401, NotAllowed: 403, UserNotFound: 404, UserExists: 409}


@app.exception_handler(SourceError)
@app.exception_handler(AuthError)
@app.exception_handler(NotAllowed)
@app.exception_handler(UserError)
def domain_error(_: Request, exc: Exception) -> JSONResponse:
    code = next((c for kind, c in ERROR_STATUS.items() if isinstance(exc, kind)), 400)
    headers = {"WWW-Authenticate": "Bearer"} if code == 401 else None
    return JSONResponse(status_code=code, content={"detail": safe_error_message(exc)},
                        headers=headers)

# The data layers we expect the database init script to have created.
EXPECTED_SCHEMAS = {"meta", "raw", "quarantine", "staging", "warehouse"}


@app.get("/health")
def health(session: DbSession) -> JSONResponse:
    """Check that the API can reach Postgres and that all data layers exist."""
    try:
        rows = session.execute(
            text("SELECT schema_name FROM information_schema.schemata")
        ).scalars()
        missing = sorted(EXPECTED_SCHEMAS - set(rows))
    except Exception as exc:  # any DB error means "not healthy"
        # Return only the error type, never the full message:
        # it can contain the connection string.
        return JSONResponse(
            status_code=503,
            content={"status": "error", "database": "unreachable", "error": type(exc).__name__},
        )

    if missing:
        return JSONResponse(
            status_code=503,
            content={"status": "error", "database": "ok", "missing_schemas": missing},
        )
    return JSONResponse(content={"status": "ok", "database": "ok"})
