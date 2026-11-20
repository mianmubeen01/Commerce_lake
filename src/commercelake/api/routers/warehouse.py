"""Warehouse: list tables, run read-only SQL, export a table as CSV.

SECURITY: every query here runs as the database role `commercelake_reader`
(migration 0005), on its own connection pool. That role can only SELECT from
staging + warehouse, is read-only and stops queries after 5 seconds. THAT is
the protection. The text checks in check_sql() only give friendlier errors
for obvious mistakes; they are not a security boundary.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from datetime import date, datetime, time
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from commercelake.api.deps import ReaderEngine, Viewer
from commercelake.api.schemas import ColumnOut, QueryIn, QueryOut, TableOut
from commercelake.core.security import safe_error_message

router = APIRouter(prefix="/warehouse", tags=["warehouse"])

SCHEMAS = ("staging", "warehouse")
MAX_EXPORT_ROWS = 100_000
_COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)


class QueryRejected(Exception):
    """A query refused before it reaches the database (message safe to show)."""


def check_sql(sql: str) -> str:
    """Friendly checks only (see the module docstring). Returns the SQL to run."""
    sql = sql.strip()
    if sql.endswith(";"):
        sql = sql[:-1].rstrip()
    if ";" in sql:
        raise QueryRejected("Only one statement is allowed (remove the extra ';')")
    words = _COMMENTS.sub(" ", sql).split(None, 1)
    if not words or words[0].lower() not in ("select", "with"):
        raise QueryRejected("Only SELECT queries (or WITH ... SELECT) are allowed")
    return sql


def _reader_transaction(conn: Connection) -> None:
    conn.execute(text("SET LOCAL statement_timeout = '5s'"))
    conn.execute(text("SET LOCAL search_path = warehouse, staging"))


def _db_error(exc: DBAPIError) -> HTTPException:
    message = safe_error_message(exc.orig or exc)
    if "statement timeout" in message:
        message = "The query took longer than 5 seconds and was stopped"
    return HTTPException(status.HTTP_400_BAD_REQUEST, message)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return value
    return str(value)


def _tables(reader: Engine) -> dict[tuple[str, str], list[ColumnOut]]:
    """Tables the reader may see. information_schema only lists what this role can read."""
    with reader.connect() as conn:
        rows = conn.execute(text(
            "select table_schema, table_name, column_name, data_type "
            "from information_schema.columns where table_schema in ('staging', 'warehouse') "
            "order by table_schema, table_name, ordinal_position"))
        tables: dict[tuple[str, str], list[ColumnOut]] = {}
        for schema, table, column, data_type in rows:
            tables.setdefault((schema, table), []).append(ColumnOut(name=column,
                                                                    data_type=data_type))
    return tables


@router.get("/tables", response_model=list[TableOut])
def list_tables(reader: ReaderEngine, _: Viewer) -> list[TableOut]:
    return [TableOut(schema_name=s, table=t, columns=cols)
            for (s, t), cols in _tables(reader).items()]


@router.post("/query", response_model=QueryOut)
def run_query(body: QueryIn, reader: ReaderEngine, _: Viewer) -> QueryOut | Response:
    """Run one read-only SELECT on staging/warehouse. Tables are found without a
    schema name (`select * from fact_orders`). At most `limit` rows come back;
    `truncated` says there were more."""
    try:
        sql = check_sql(body.sql)
    except QueryRejected as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None

    try:
        with reader.connect() as conn, conn.begin() as tx:
            _reader_transaction(conn)
            result = conn.execution_options(stream_results=True).exec_driver_sql(
                sql.replace("%", "%%"))
            columns = list(result.keys())
            rows = result.fetchmany(body.limit + 1)
            result.close()
            tx.rollback()
    except DBAPIError as exc:
        raise _db_error(exc) from None

    truncated = len(rows) > body.limit
    rows = rows[:body.limit]
    if body.format == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(columns)
        writer.writerows(rows)
        return Response(buffer.getvalue(), media_type="text/csv",
                        headers={"X-Truncated": str(truncated).lower()})
    return QueryOut(columns=columns, rows=[[_jsonable(v) for v in r] for r in rows],
                    row_count=len(rows), truncated=truncated)


@router.get("/export/{schema}/{table}.csv")
def export_csv(schema: str, table: str, reader: ReaderEngine, _: Viewer,
               limit: Annotated[int, Query(ge=1, le=MAX_EXPORT_ROWS)] = MAX_EXPORT_ROWS,
               ) -> StreamingResponse:
    """Download a whole staging/warehouse table as CSV (up to 100,000 rows)."""
    if schema not in SCHEMAS or (schema, table) not in _tables(reader):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No table {schema}.{table}")
    quote = reader.dialect.identifier_preparer.quote
    sql = f"select * from {quote(schema)}.{quote(table)} limit {int(limit)}"

    def rows() -> Iterator[str]:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        with reader.connect() as conn, conn.begin() as tx:
            _reader_transaction(conn)
            result = conn.execution_options(stream_results=True).exec_driver_sql(sql)
            writer.writerow(result.keys())
            while batch := result.fetchmany(2000):
                writer.writerows(batch)
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate()
            yield buffer.getvalue()
            tx.rollback()

    return StreamingResponse(rows(), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{table}.csv"'})
