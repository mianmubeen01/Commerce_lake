from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from commercelake.core.db import get_session

DbSession = Annotated[Session, Depends(get_session)]

app = FastAPI(title="CommerceLake API", version="0.1.0")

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
