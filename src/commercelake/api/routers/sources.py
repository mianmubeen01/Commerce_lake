"""Sources: register (admin), test (operator) and list (UC-01, UC-02). Same functions as the CLI."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, status

from commercelake.api.deps import Admin, DbSession, Operator, Viewer
from commercelake.api.schemas import ConnectionTestOut, SourceIn, SourceOut
from commercelake.core.models import Source
from commercelake.core.security import redact
from commercelake.core.sources import list_sources, register_source, test_source

router = APIRouter(prefix="/sources", tags=["sources"])


def _hide_secrets(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: _hide_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide_secrets(v) for v in value]
    return value


def _out(source: Source) -> SourceOut:
    out = SourceOut.model_validate(source)
    out.config = _hide_secrets(out.config)
    return out


@router.get("", response_model=list[SourceOut])
def get_sources(session: DbSession, _: Viewer) -> list[SourceOut]:
    return [_out(s) for s in list_sources(session)]


@router.post("", response_model=SourceOut, status_code=status.HTTP_201_CREATED)
def add_source(body: SourceIn, session: DbSession, _: Admin) -> SourceOut:
    return _out(register_source(session, body.name, body.source_type, body.config))


@router.post("/{name}/test", response_model=ConnectionTestOut)
def run_connection_test(name: str, session: DbSession, _: Operator) -> ConnectionTestOut:
    result = test_source(session, name)
    return ConnectionTestOut(ok=result.ok, message=result.message)
