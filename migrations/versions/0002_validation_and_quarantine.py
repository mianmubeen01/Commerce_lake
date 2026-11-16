"""validation and quarantine

Creates:
  meta.validation_runs      one row per validation of an ingestion run
  meta.quality_results      checked/failed counts per rule (UC-06)
  quarantine.records        raw records that failed, with their issues

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now():
    return sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "validation_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("ingest_run_id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("dataset", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), server_default="running", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("rows_checked", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_valid", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_quarantined", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_type", sa.String(100)),
        sa.Column("error_message", sa.Text()),
        sa.CheckConstraint("status IN ('running', 'success', 'failed')",
                           name=op.f("ck_validation_runs_status")),
        sa.ForeignKeyConstraint(["ingest_run_id"], ["meta.pipeline_runs.id"],
                                name=op.f("fk_validation_runs_ingest_run_id_pipeline_runs")),
        sa.ForeignKeyConstraint(["source_id"], ["meta.sources.id"],
                                name=op.f("fk_validation_runs_source_id_sources")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_validation_runs")),
        schema="meta",
    )
    op.create_index("ix_validation_runs_ingest_run", "validation_runs", ["ingest_run_id"],
                    schema="meta")

    op.create_table(
        "quality_results",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("validation_run_id", sa.BigInteger(), nullable=False),
        sa.Column("rule", sa.String(100), nullable=False),
        sa.Column("field", sa.String(100), nullable=False),
        sa.Column("checked", sa.Integer(), nullable=False),
        sa.Column("failed", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["validation_run_id"], ["meta.validation_runs.id"],
                                name=op.f("fk_quality_results_validation_run_id_validation_runs"),
                                ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_quality_results")),
        schema="meta",
    )
    op.create_index(op.f("ix_meta_quality_results_validation_run_id"), "quality_results",
                    ["validation_run_id"], schema="meta")

    op.create_table(
        "records",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("validation_run_id", sa.BigInteger(), nullable=False),
        sa.Column("ingest_run_id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("dataset", sa.String(50), nullable=False),
        sa.Column("raw_id", sa.BigInteger(), nullable=False),
        sa.Column("record_key", sa.String(200)),
        sa.Column("source_location", sa.Text()),
        sa.Column("source_position", sa.Integer()),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("issues", JSONB(), nullable=False),
        sa.Column("quarantined_at", sa.DateTime(timezone=True), server_default=_now(),
                  nullable=False),
        sa.ForeignKeyConstraint(["ingest_run_id"], ["meta.pipeline_runs.id"],
                                name=op.f("fk_records_ingest_run_id_pipeline_runs")),
        sa.ForeignKeyConstraint(["source_id"], ["meta.sources.id"],
                                name=op.f("fk_records_source_id_sources")),
        sa.ForeignKeyConstraint(["validation_run_id"], ["meta.validation_runs.id"],
                                name=op.f("fk_records_validation_run_id_validation_runs")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_records")),
        sa.UniqueConstraint("dataset", "raw_id", name="uq_records_dataset_raw_id"),
        schema="quarantine",
    )
    op.create_index("ix_quarantine_records_dataset_ingest_run", "records",
                    ["dataset", "ingest_run_id"], schema="quarantine")


def downgrade() -> None:
    op.drop_table("records", schema="quarantine")
    op.drop_table("quality_results", schema="meta")
    op.drop_table("validation_runs", schema="meta")
