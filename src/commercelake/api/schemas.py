"""Request and response shapes of the API.

Response models list exactly which fields leave the API, so a new database
column is never shown by accident. They also document the API in /docs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- sources --------------------------------------------------------------------
class SourceIn(BaseModel):
    name: str = Field(examples=["shop_csv"])
    source_type: Literal["csv", "api"]
    config: dict[str, Any] = Field(examples=[{"path": "data/source/csv"}])


class SourceOut(Out):
    name: str
    source_type: str
    config: dict[str, Any]
    datasets: list[str] | None = Field(description="Datasets to load; null = all")
    ingest_mode: str
    schedule_minutes: int | None
    status: str
    last_tested_at: datetime | None
    last_test_ok: bool | None
    last_test_message: str | None
    created_at: datetime


class ConnectionTestOut(BaseModel):
    ok: bool
    message: str


class IngestionConfigIn(BaseModel):
    """UC-03: what to load and how. Saved only if everything is valid."""
    datasets: list[str] | None = Field(default=None, examples=[["customers", "orders"]],
                                       description="null = all datasets")
    mode: Literal["historical", "incremental"] = "incremental"
    schedule_minutes: int | None = Field(default=None, examples=[60],
                                         description="null = not scheduled; 5..10080")


class AvailableDatasetsOut(BaseModel):
    source: str
    available: list[str]
    selected: list[str]


# ---- runs -----------------------------------------------------------------------
class ValidationRunOut(Out):
    id: int
    ingest_run_id: int
    source: str
    dataset: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    rows_checked: int
    rows_valid: int
    rows_quarantined: int
    error_type: str | None
    error_message: str | None


class RunOut(Out):
    id: int
    source: str
    dataset: str
    mode: str
    status: str
    attempt: int
    retry_of_run_id: int | None
    started_at: datetime
    finished_at: datetime | None
    rows_read: int
    rows_stored: int
    error_type: str | None
    error_message: str | None
    cursor_from: str | None


class RunDetailOut(RunOut):
    validation: ValidationRunOut | None
    source_type: str | None = None
    failed_step: Literal["ingest", "validate"] | None = Field(
        default=None, description="Which task failed (UC-18)")
    retryable: bool = False
    retry_blocked_reason: str | None = None
    checkpoint: CheckpointOut | None = None
    attempts: list[RunOut] = Field(default_factory=list,
                                   description="The whole retry chain, oldest first")
    failed_rules: list[QualityResultOut] = Field(default_factory=list)


class DatasetResultOut(BaseModel):
    """What one ingest (+ validation) did: e.g. the result of a retry."""
    dataset: str
    ok: bool
    problem: str | None
    run_id: int | None
    rows_stored: int | None
    validation_status: str | None
    rows_valid: int | None
    rows_quarantined: int | None
    checkpoint: str | None
    transform_status: str | None = None
    transform_problem: str | None = None


class CheckpointOut(BaseModel):
    source: str
    dataset: str
    cursor_value: str | None
    run_id: int | None
    updated_at: datetime


class FreshnessOut(BaseModel):
    source: str
    dataset: str
    status: Literal["fresh", "stale", "never"]
    last_good_at: datetime | None
    age_hours: float | None
    checkpoint: str | None


# ---- quality --------------------------------------------------------------------
class QualityResultOut(Out):
    id: int
    validation_run_id: int
    rule: str
    field: str
    checked: int
    failed: int


class QuarantineOut(BaseModel):
    id: int
    validation_run_id: int
    ingest_run_id: int
    source: str
    dataset: str
    raw_id: int
    record_key: str | None
    source_location: str | None
    source_position: int | None
    issues: list[dict[str, Any]]
    quarantined_at: datetime
    # Only for admins: a raw record can hold personal data (names, emails).
    payload: dict[str, Any] | None = None


# ---- pipeline + transform ---------------------------------------------------------
class PipelineRunIn(BaseModel):
    source: str = Field(examples=["shop_csv"])
    mode: Literal["historical", "incremental"] | None = Field(
        default=None, description="Default: the source's configured mode")
    datasets: list[str] | None = Field(default=None,
                                       description="Default: the source's configured datasets")
    with_transform: bool = True


class ReprocessIn(BaseModel):
    """Workflow D: re-validate blocked runs after a rule fix, then rebuild."""
    source: str = Field(examples=["shop_csv"])
    datasets: list[str] | None = None
    with_transform: bool = True


class AlertOut(Out):
    id: int
    at: datetime
    kind: str
    severity: str
    source: str | None
    dataset: str | None
    message: str
    ref_type: str | None
    ref_id: int | None
    channel: str
    delivered: bool
    delivery_error: str | None
    acknowledged_at: datetime | None
    acknowledged_by_id: int | None


class AcceptedOut(BaseModel):
    accepted: bool = True
    message: str


class TransformRunOut(Out):
    id: int
    status: str
    started_at: datetime
    finished_at: datetime | None
    models_built: int
    tests_passed: int
    tests_failed: int
    warnings: int
    error_message: str | None


# ---- warehouse --------------------------------------------------------------------
class ColumnOut(BaseModel):
    name: str
    data_type: str


class TableOut(BaseModel):
    schema_name: str
    table: str
    columns: list[ColumnOut]


class QueryIn(BaseModel):
    sql: str = Field(min_length=1, max_length=20_000,
                     examples=["select order_date, net_revenue from fact_orders limit 10"])
    limit: int = Field(default=200, ge=1, le=1000)
    format: Literal["json", "csv"] = "json"


class QueryOut(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool


def columns_of(obj: Any, **extra: Any) -> dict[str, Any]:
    """A database row as a dict (all its columns), plus extra fields like `source`."""
    return {c.key: getattr(obj, c.key) for c in obj.__table__.columns} | extra


# ---- auth + users -----------------------------------------------------------------
class LoginIn(BaseModel):
    email: str = Field(max_length=254, examples=["admin@example.com"])
    password: str = Field(max_length=128)


class UserOut(Out):
    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
    must_change_password: bool
    locked_until: datetime | None
    last_login_at: datetime | None
    created_at: datetime


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Seconds until the access token expires")
    user: UserOut


class ChangePasswordIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class UserCreateIn(BaseModel):
    email: str = Field(max_length=254, examples=["ana@example.com"])
    full_name: str = Field(max_length=200, examples=["Ana Tamm"])
    role: Literal["admin", "operator", "viewer"] = "viewer"


class UserUpdateIn(BaseModel):
    role: Literal["admin", "operator", "viewer"] | None = None
    is_active: bool | None = None


class NewUserOut(BaseModel):
    user: UserOut
    temporary_password: str = Field(description="Shown ONCE. Give it to the user safely; "
                                                "they must change it at first login.")


class TemporaryPasswordOut(BaseModel):
    temporary_password: str


class AuditOut(Out):
    id: int
    at: datetime
    actor_user_id: int | None
    action: str
    target_user_id: int | None
    details: dict[str, Any]


RunDetailOut.model_rebuild()
