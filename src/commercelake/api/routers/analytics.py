"""Sales + customer dashboards and report exports (UC-11, UC-12, UC-14).

All numbers come from commercelake/analytics/queries.py, on the warehouse, through
the read-only reader role. A CSV export runs the SAME function with the SAME
filters as the dashboard, so exported records match the displayed ones.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import Connection
from sqlalchemy.exc import DBAPIError

from commercelake.analytics import queries as q
from commercelake.api.deps import ReaderEngine, Viewer
from commercelake.api.routers.warehouse import _db_error, _reader_transaction

router = APIRouter(prefix="/analytics", tags=["analytics"])

Start = Annotated[date | None, Query(description="First order date (inclusive)")]
End = Annotated[date | None, Query(description="Last order date (inclusive)")]
Segment = Annotated[str | None, Query(max_length=50, examples=["consumer"])]
Grain = Annotated[Literal["day", "week", "month"], Query()]


def _run(reader, fn, start, end, segment, grain="month") -> Any:
    try:
        with reader.connect() as conn, conn.begin() as tx:
            _reader_transaction(conn)
            try:
                filters = q.resolve_filters(conn, start, end, segment, grain)
            except ValueError as exc:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
            out = fn(conn, filters)
            tx.rollback()
            return out, filters
    except DBAPIError as exc:
        if "does not exist" in str(exc.orig):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                "The warehouse is not built yet. Run the pipeline "
                                "(POST /pipeline/run) or a transform first.") from None
        raise _db_error(exc) from None


@router.get("/options")
def filter_options(reader: ReaderEngine, _: Viewer) -> dict[str, Any]:
    """Segments, categories and the date range that has data (for filter controls)."""
    out, _f = _run(reader, lambda conn, f: q.options(conn), None, None, None)
    return out


@router.get("/sales")
def sales(reader: ReaderEngine, _: Viewer, start: Start = None, end: End = None,
          segment: Segment = None, grain: Grain = "month") -> dict[str, Any]:
    """Total orders, gross / net revenue, refunds, AOV, revenue by product and period.
    `previous` holds the same KPIs for the period of equal length just before."""
    out, _f = _run(reader, q.sales_dashboard, start, end, segment, grain)
    return out


@router.get("/customers")
def customers(reader: ReaderEngine, _: Viewer, start: Start = None, end: End = None,
              segment: Segment = None) -> dict[str, Any]:
    """Total / new / returning customers, repeat purchase rate, customer revenue, cohorts."""
    out, _f = _run(reader, q.customer_dashboard, start, end, segment)
    return out


@router.get("/reports")
def list_reports(_: Viewer) -> list[dict[str, str]]:
    return [{"name": name, "description": desc} for name, (_fn, desc) in q.REPORTS.items()]


@router.get("/export/{report}.csv")
def export_report(report: str, reader: ReaderEngine, _: Viewer, start: Start = None,
                  end: End = None, segment: Segment = None,
                  grain: Grain = "month") -> Response:
    """Download a report as CSV, with the same filters as the dashboard (UC-14)."""
    if report not in q.REPORTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND,
                            f"No report '{report}'. Known: {', '.join(q.REPORTS)}")
    fn = q.REPORTS[report][0]

    def exact(conn: Connection, f: q.Filters) -> list[dict[str, Any]]:
        return fn(conn, f)

    rows, f = _run(reader, exact, start, end, segment, grain)
    buffer = io.StringIO()
    columns = list(rows[0]) if rows else []
    writer = csv.writer(buffer)
    writer.writerow(["# report", report, "start", f.start.isoformat(), "end", f.end.isoformat(),
                     "segment", f.segment or "all", "grain", f.grain])
    writer.writerow(columns)
    for row in rows:
        writer.writerow([row[c] for c in columns])
    filename = f"{report}_{f.start.isoformat()}_{f.end.isoformat()}" \
               f"{'_' + f.segment if f.segment else ''}.csv"
    return Response(buffer.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
