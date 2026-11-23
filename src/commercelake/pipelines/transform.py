"""Transform: run `dbt build` (staging + warehouse models and all their tests).

dbt is called in-process through its Python API (dbtRunner), so we get the
result of every model and test back as data and can record it in
meta.transform_runs, like ingestion and validation runs.

Same bookkeeping pattern as the other steps: the run is saved as "running"
first, then finished as "success" or "failed" with a safe error message.

ATOMIC SWAP (UC-08 "failed loads do not report success"): dbt builds into
`staging__build` / `warehouse__build`, never into the live schemas. Only when
EVERY model and test passed are the build schemas swapped in, in one database
transaction. A failed build leaves the live warehouse exactly as it was, so
dashboards never show half a build.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from commercelake.core.alerts import raise_alert
from commercelake.core.db import READER_ROLE, get_engine
from commercelake.core.models import TransformRun
from commercelake.core.security import redact

DEFAULT_DBT_DIR = Path(__file__).resolve().parents[3] / "dbt"

TRANSFORM_LOCK_ID = 727_001
LIVE_SCHEMAS = ("staging", "warehouse")
BUILD_SUFFIX = "__build"     # dbt/macros/generate_schema_name.sql adds it


@dataclass
class TransformSummary:
    transform_run_id: int
    status: str
    models_built: int = 0
    tests_passed: int = 0
    tests_failed: int = 0
    warnings: int = 0
    error: str | None = None
    duration_seconds: float = 0.0


class TransformFailed(Exception):
    def __init__(self, summary: TransformSummary) -> None:
        super().__init__(f"Transform {summary.transform_run_id} failed: {summary.error}")
        self.summary = summary


def dbt_dir() -> Path:
    return Path(os.environ.get("DBT_PROJECT_DIR", DEFAULT_DBT_DIR))


@contextmanager
def _dbt_connection_env(url: URL) -> Iterator[None]:
    """Point dbt (profiles.yml reads POSTGRES_* env vars) at the same database
    as `engine`, so tests and the app can never build into different databases."""
    values = {
        "POSTGRES_HOST": url.host or "localhost",
        "POSTGRES_PORT": str(url.port or 5432),
        "POSTGRES_USER": url.username or "",
        "POSTGRES_PASSWORD": url.password or "",
        "POSTGRES_DB": url.database or "",
        "DBT_SCHEMA_SUFFIX": BUILD_SUFFIX,
    }
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def run_transform(*, engine: Engine | None = None, prefect_flow_run_id: str | None = None,
                  project_dir: Path | None = None, verbose: bool = False) -> TransformSummary:
    """Run `dbt build`. Quiet by default (errors are still printed): the summary
    counts are recorded, and the full details are in dbt/target/run_results.json."""
    from dbt.cli.main import dbtRunner

    engine = engine or get_engine()
    project = project_dir or dbt_dir()

    with Session(engine) as session:
        run = TransformRun(status="running", prefect_flow_run_id=prefect_flow_run_id)
        session.add(run)
        session.commit()
        run_id, started = run.id, run.started_at
    summary = TransformSummary(run_id, "running")

    with engine.connect() as lock_conn:
        got_lock = lock_conn.scalar(text("select pg_try_advisory_lock(:id)"),
                                    {"id": TRANSFORM_LOCK_ID})
        try:
            if not got_lock:
                summary.status, summary.error = "failed", "Another transform is already running"
            else:
                _drop_build_schemas(engine)
                with _dbt_connection_env(engine.url):
                    args = ["build", "--project-dir", str(project),
                            "--profiles-dir", str(project)]
                    result = dbtRunner().invoke(args if verbose else ["--quiet", *args])
                _count(summary, result)
                if summary.status == "success":
                    swap_in_build(engine)
                else:
                    _drop_build_schemas(engine)
        except Exception as exc:  # dbt itself crashed (bad project, no database...)
            summary.status, summary.error = "failed", _short(str(exc) or type(exc).__name__)
        finally:
            if got_lock:
                lock_conn.scalar(text("select pg_advisory_unlock(:id)"),
                                 {"id": TRANSFORM_LOCK_ID})

    finished = datetime.now(UTC)
    summary.duration_seconds = round((finished - started).total_seconds(), 2)
    with Session(engine) as session:
        run = session.get(TransformRun, run_id)
        run.status = summary.status
        run.finished_at = finished
        run.models_built = summary.models_built
        run.tests_passed = summary.tests_passed
        run.tests_failed = summary.tests_failed
        run.warnings = summary.warnings
        run.error_message = summary.error
        session.commit()

    if summary.status != "success":
        raise_alert(engine, "transform_failed", ref_type="transform_run", ref_id=run_id,
                    message=f"Warehouse build {run_id} failed: {summary.error}. "
                            "The live warehouse was NOT changed.")
        raise TransformFailed(summary)
    return summary


def _drop_build_schemas(engine: Engine) -> None:
    with engine.begin() as conn:
        for schema in LIVE_SCHEMAS:
            conn.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}{BUILD_SUFFIX}" CASCADE')


def swap_in_build(engine: Engine) -> None:
    """Replace the live staging + warehouse schemas by the finished build, atomically.

    Readers see either the whole old warehouse or the whole new one. The read-only
    role gets its rights on the new schemas in the same transaction."""
    with engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL lock_timeout = '30s'")
        existing = set(conn.scalars(text("select nspname from pg_namespace")))
        for schema in LIVE_SCHEMAS:
            if f"{schema}{BUILD_SUFFIX}" not in existing:
                raise RuntimeError(f"Build schema {schema}{BUILD_SUFFIX} is missing")
        for schema in LIVE_SCHEMAS:
            if schema in existing:
                conn.exec_driver_sql(f'ALTER SCHEMA "{schema}" RENAME TO "{schema}__old"')
            conn.exec_driver_sql(f'ALTER SCHEMA "{schema}{BUILD_SUFFIX}" RENAME TO "{schema}"')
            if schema in existing:
                conn.exec_driver_sql(f'DROP SCHEMA "{schema}__old" CASCADE')
        has_reader = conn.scalar(text("select 1 from pg_roles where rolname = :r"),
                                 {"r": READER_ROLE})
        if has_reader:
            schemas = ", ".join(LIVE_SCHEMAS)
            conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA {schemas} TO {READER_ROLE}")
            conn.exec_driver_sql(f"GRANT SELECT ON ALL TABLES IN SCHEMA {schemas} "
                                 f"TO {READER_ROLE}")
            conn.exec_driver_sql(f"ALTER DEFAULT PRIVILEGES IN SCHEMA {schemas} "
                                 f"GRANT SELECT ON TABLES TO {READER_ROLE}")


def _count(summary: TransformSummary, result) -> None:
    """Turn dbt's result object into counts and a short error message."""
    problems = []
    for r in getattr(result.result, "results", None) or []:
        kind, status = r.node.resource_type, str(r.status)
        if kind == "model" and status == "success":
            summary.models_built += 1
        elif kind == "test" and status == "pass":
            summary.tests_passed += 1
        elif status == "warn":
            summary.warnings += 1
        elif status in ("fail", "error"):
            if kind == "test":
                summary.tests_failed += 1
            problems.append(f"{r.node.name}: {r.message or status}")

    if result.success:
        summary.status = "success"
        return
    summary.status = "failed"
    if problems:
        more = f" (+{len(problems) - 3} more)" if len(problems) > 3 else ""
        summary.error = _short("; ".join(problems[:3]) + more)
    else:
        summary.error = _short(str(result.exception or "dbt build failed"))


def _short(message: str, limit: int = 500) -> str:
    return redact(" ".join(message.split()))[:limit]
