"""CommerceLake backend API. Routers call the same functions as the CLI;
there is no business logic here. Docs: http://localhost:8000/docs"""

from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from commercelake.api.routers import pipeline, quality, runs, sources, warehouse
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

app = FastAPI(title="CommerceLake API", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_api_settings().frontend_origin],
    allow_methods=["GET", "POST"],
    allow_headers=["X-API-Key", "Content-Type"],
)

for module in (sources, runs, quality, pipeline, warehouse):
    app.include_router(module.router)

ERROR_STATUS = {SourceNotFound: 404, DuplicateSource: 409, InvalidSourceConfig: 422}


@app.exception_handler(SourceError)
def source_error(_: Request, exc: SourceError) -> JSONResponse:
    code = next((c for kind, c in ERROR_STATUS.items() if isinstance(exc, kind)), 400)
    return JSONResponse(status_code=code, content={"detail": safe_error_message(exc)})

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
