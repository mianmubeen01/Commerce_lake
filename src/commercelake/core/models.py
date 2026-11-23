"""Database tables as SQLAlchemy models.

meta.*  -> our own bookkeeping (sources, runs, checkpoints)
raw.*   -> one table per dataset, records stored exactly as received

The Alembic migration creates these tables; a test checks that the migration
and these models never drift apart.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from commercelake.core.datasets import DATASETS

# Predictable constraint names, so future migrations can find and change them.
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


SOURCE_TYPES = ("csv", "api")
RUN_MODES = ("historical", "incremental")
RUN_STATUSES = ("running", "success", "failed")


class Source(Base):
    """A registered data source (UC-01). Holds NO secrets, only env var names."""

    __tablename__ = "sources"
    __table_args__ = (
        CheckConstraint(f"source_type IN {SOURCE_TYPES}", name="source_type"),
        CheckConstraint(f"ingest_mode IN {RUN_MODES}", name="ingest_mode"),
        CheckConstraint("schedule_minutes IS NULL OR schedule_minutes BETWEEN 5 AND 10080",
                        name="schedule_minutes"),
        {"schema": "meta"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    source_type: Mapped[str] = mapped_column(String(20))
    config: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Ingestion settings (UC-03). datasets=None means "all datasets".
    datasets: Mapped[list[str] | None] = mapped_column(JSONB)
    ingest_mode: Mapped[str] = mapped_column(String(20), server_default="incremental")
    schedule_minutes: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), server_default="registered")
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_ok: Mapped[bool | None]
    last_test_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PipelineRun(Base):
    """One execution of a pipeline for one source + dataset (UC-04, UC-09)."""

    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint(f"mode IN {RUN_MODES}", name="mode"),
        CheckConstraint(f"status IN {RUN_STATUSES}", name="status"),
        Index("ix_pipeline_runs_source_dataset", "source_id", "dataset", "started_at"),
        {"schema": "meta"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("meta.sources.id"))
    dataset: Mapped[str] = mapped_column(String(50))
    mode: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), server_default="running")
    attempt: Mapped[int] = mapped_column(Integer, server_default="1")
    retry_of_run_id: Mapped[int | None] = mapped_column(ForeignKey("meta.pipeline_runs.id"))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rows_read: Mapped[int] = mapped_column(Integer, server_default="0")
    rows_stored: Mapped[int] = mapped_column(Integer, server_default="0")
    error_type: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(Text)
    prefect_flow_run_id: Mapped[str | None] = mapped_column(String(64))
    cursor_from: Mapped[str | None] = mapped_column(String(64))


class Checkpoint(Base):
    """The 'bookmark' per source + dataset: how far we have safely processed.

    Rules and helpers: core/checkpoints.py.
    """

    __tablename__ = "checkpoints"
    __table_args__ = {"schema": "meta"}

    source_id: Mapped[int] = mapped_column(ForeignKey("meta.sources.id"), primary_key=True)
    dataset: Mapped[str] = mapped_column(String(50), primary_key=True)
    cursor_value: Mapped[str | None] = mapped_column(String(64))
    run_id: Mapped[int | None] = mapped_column(ForeignKey("meta.pipeline_runs.id"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ValidationRun(Base):
    """One validation of one ingestion run (UC-05/UC-06)."""

    __tablename__ = "validation_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {RUN_STATUSES}", name="status"),
        Index("ix_validation_runs_ingest_run", "ingest_run_id"),
        {"schema": "meta"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ingest_run_id: Mapped[int] = mapped_column(ForeignKey("meta.pipeline_runs.id"))
    source_id: Mapped[int] = mapped_column(ForeignKey("meta.sources.id"))
    dataset: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20), server_default="running")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rows_checked: Mapped[int] = mapped_column(Integer, server_default="0")
    rows_valid: Mapped[int] = mapped_column(Integer, server_default="0")
    rows_quarantined: Mapped[int] = mapped_column(Integer, server_default="0")
    error_type: Mapped[str | None] = mapped_column(String(100))
    error_message: Mapped[str | None] = mapped_column(Text)


class QualityResult(Base):
    """How many records each rule checked and how many failed, per validation run."""

    __tablename__ = "quality_results"
    __table_args__ = {"schema": "meta"}

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    validation_run_id: Mapped[int] = mapped_column(
        ForeignKey("meta.validation_runs.id", ondelete="CASCADE"), index=True)
    rule: Mapped[str] = mapped_column(String(100))
    field: Mapped[str] = mapped_column(String(100))
    checked: Mapped[int] = mapped_column(Integer)
    failed: Mapped[int] = mapped_column(Integer)


class QuarantineRecord(Base):
    """A raw record that failed validation, with every reason. Raw itself is untouched."""

    __tablename__ = "records"
    __table_args__ = (
        # One quarantine entry per raw row (re-validating replaces it).
        UniqueConstraint("dataset", "raw_id", name="uq_records_dataset_raw_id"),
        Index("ix_quarantine_records_dataset_ingest_run", "dataset", "ingest_run_id"),
        {"schema": "quarantine"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    validation_run_id: Mapped[int] = mapped_column(ForeignKey("meta.validation_runs.id"))
    ingest_run_id: Mapped[int] = mapped_column(ForeignKey("meta.pipeline_runs.id"))
    source_id: Mapped[int] = mapped_column(ForeignKey("meta.sources.id"))
    dataset: Mapped[str] = mapped_column(String(50))
    raw_id: Mapped[int] = mapped_column(BigInteger)   
    record_key: Mapped[str | None] = mapped_column(String(200))
    source_location: Mapped[str | None] = mapped_column(Text)
    source_position: Mapped[int | None] = mapped_column(Integer)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    quarantined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())


class TransformRun(Base):
    """One `dbt build` (staging + warehouse models and their tests)."""

    __tablename__ = "transform_runs"
    __table_args__ = (
        CheckConstraint(f"status IN {RUN_STATUSES}", name="status"),
        {"schema": "meta"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    status: Mapped[str] = mapped_column(String(20), server_default="running")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    models_built: Mapped[int] = mapped_column(Integer, server_default="0")
    tests_passed: Mapped[int] = mapped_column(Integer, server_default="0")
    tests_failed: Mapped[int] = mapped_column(Integer, server_default="0")
    warnings: Mapped[int] = mapped_column(Integer, server_default="0")
    error_message: Mapped[str | None] = mapped_column(Text)
    prefect_flow_run_id: Mapped[str | None] = mapped_column(String(64))


ROLES = ("admin", "operator", "viewer")


class User(Base):
    """A person who can log in. Only an Argon2 HASH of the password is stored."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(f"role IN {ROLES}", name="role"),
        # Emails are saved lower-case, so this also stops "Ana@x.com" next to "ana@x.com".
        CheckConstraint("email = lower(email)", name="email_lower"),
        {"schema": "meta"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String(20))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    must_change_password: Mapped[bool] = mapped_column(Boolean, server_default="true")
    token_version: Mapped[int] = mapped_column(Integer, server_default="0")
    failed_logins: Mapped[int] = mapped_column(Integer, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("meta.users.id"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())


class RefreshToken(Base):
    """One refresh token. Only its SHA-256 is stored, so a database leak gives no
    usable tokens. Every refresh replaces the token; tokens of one login share a
    family_id, so a reused (stolen) token can end the whole login at once."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        Index("ix_refresh_tokens_user_id", "user_id"),
        Index("ix_refresh_tokens_family_id", "family_id"),
        {"schema": "meta"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("meta.users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    family_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    """Who did what to whom: user management and security events."""

    __tablename__ = "audit_log"
    __table_args__ = ({"schema": "meta"},)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("meta.users.id"))
    action: Mapped[str] = mapped_column(String(50))
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("meta.users.id"))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")


ALERT_SEVERITIES = ("critical", "warning", "info")


class Alert(Base):
    """One alert event (UC-16, Notification Service): something an engineer should see.

    Recorded first, then delivered to the configured channel (log or webhook).
    `delivered` says whether the channel accepted it."""

    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint(f"severity IN {ALERT_SEVERITIES}", name="severity"),
        Index("ix_alerts_open", "kind", "source", "dataset", "acknowledged_at"),
        {"schema": "meta"},
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    kind: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(20))
    source: Mapped[str | None] = mapped_column(String(100))
    dataset: Mapped[str | None] = mapped_column(String(50))
    message: Mapped[str] = mapped_column(Text)
    ref_type: Mapped[str | None] = mapped_column(String(40))
    ref_id: Mapped[int | None] = mapped_column(BigInteger)
    channel: Mapped[str] = mapped_column(String(20))
    delivered: Mapped[bool] = mapped_column(Boolean, server_default="false")
    delivery_error: Mapped[str | None] = mapped_column(Text)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    acknowledged_by_id: Mapped[int | None] = mapped_column(ForeignKey("meta.users.id"))


def _raw_table(dataset: str) -> Table:
    """Every raw table has the same shape. The record itself is in `payload`."""
    return Table(
        dataset,
        Base.metadata,
        Column("id", BigInteger, primary_key=True),
        Column("source_id", ForeignKey("meta.sources.id"), nullable=False),
        Column("run_id", ForeignKey("meta.pipeline_runs.id"), nullable=False),
        Column("record_key", String(200)),          
        Column("record_hash", String(64), nullable=False),
        Column("payload", JSONB, nullable=False),
        Column("source_location", Text),          
        Column("source_position", Integer),        
        Column("ingested_at", DateTime(timezone=True), server_default=func.now(),
               nullable=False),
        Index(f"ix_raw_{dataset}_source_key", "source_id", "record_key"),
        Index(f"ix_raw_{dataset}_run", "run_id"),
        schema="raw",
    )


RAW_TABLES: dict[str, Table] = {name: _raw_table(name) for name in DATASETS}
