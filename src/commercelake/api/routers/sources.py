"""Sources: register (admin), test + configure ingestion (operator) and list (UC-01..03).
Same functions as the CLI."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, status

from commercelake.api.deps import Admin, DbSession, Operator, Viewer
from commercelake.api.schemas import (
    AvailableDatasetsOut,
    ConnectionTestOut,
    IngestionConfigIn,
    SourceIn,
    SourceOut,
)
from commercelake.connectors import build_connector
from commercelake.core.models import Source
from commercelake.core.security import redact, safe_error_message
from commercelake.core.sources import (
    configure_ingestion,
    datasets_of,
    get_source,
    list_sources,
    register_source,
    test_source,
)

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


@router.get("/{name}", response_model=SourceOut)
def get_one_source(name: str, session: DbSession, _: Viewer) -> SourceOut:
    return _out(get_source(session, name))


@router.post("/{name}/test", response_model=ConnectionTestOut)
def run_connection_test(name: str, session: DbSession, _: Operator) -> ConnectionTestOut:
    result = test_source(session, name)
    return ConnectionTestOut(ok=result.ok, message=result.message)


@router.get("/{name}/datasets", response_model=AvailableDatasetsOut)
def available_datasets(name: str, session: DbSession, _: Operator) -> AvailableDatasetsOut:
    """Datasets the source offers right now (asks the source; reads no records)."""
    source = get_source(session, name)
    try:
        available = build_connector(source.source_type, source.config).list_datasets()
    except Exception as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY,
                            f"Could not list the datasets: {safe_error_message(exc)}") from None
    return AvailableDatasetsOut(source=name, available=available, selected=datasets_of(source))


@router.put("/{name}/ingestion", response_model=SourceOut)
def save_ingestion_config(name: str, body: IngestionConfigIn, session: DbSession,
                          _: Operator) -> SourceOut:
    """UC-03: choose datasets, default mode and schedule. Invalid settings are rejected
    (422) and nothing is saved."""
    return _out(configure_ingestion(session, name, datasets=body.datasets, mode=body.mode,
                                    schedule_minutes=body.schedule_minutes))
