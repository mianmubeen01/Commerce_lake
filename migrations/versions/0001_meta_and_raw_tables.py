"""meta and raw tables

Creates:
  meta.sources, meta.pipeline_runs, meta.checkpoints
  raw.<dataset> for the 7 datasets (all with the same shape)

Revision ID: 0001
Revises:
Create Date: 2026-11-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RAW_DATASETS = [
    "customers", "inventory", "order_items", "orders", "payments", "products", "refunds",
]
SCHEMAS = ["meta", "raw", "quarantine", "staging", "warehouse"]


def _now():
    return sa.text("now()")


def upgrade() -> None:
    for schema in SCHEMAS:
        op.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")

    op.create_table(
        "sources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("source_type", sa.String(20), nullable=False),
        sa.Column("config", JSONB(), nullable=False),
        sa.Column("status", sa.String(20), server_default="registered", nullable=False),
        sa.Column("last_tested_at", sa.DateTime(timezone=True)),
        sa.Column("last_test_ok", sa.Boolean()),
        sa.Column("last_test_message", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.CheckConstraint("source_type IN ('csv', 'api')", name=op.f("ck_sources_source_type")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sources")),
        sa.UniqueConstraint("name", name=op.f("uq_sources_name")),
        schema="meta",
    )

    op.create_table(
        "pipeline_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("dataset", sa.String(50), nullable=False),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), server_default="running", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="1", nullable=False),
        sa.Column("retry_of_run_id", sa.BigInteger()),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("rows_read", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_stored", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_type", sa.String(100)),
        sa.Column("error_message", sa.Text()),
        sa.Column("prefect_flow_run_id", sa.String(64)),
        sa.CheckConstraint("mode IN ('historical', 'incremental')",
                           name=op.f("ck_pipeline_runs_mode")),
        sa.CheckConstraint("status IN ('running', 'success', 'failed')",
                           name=op.f("ck_pipeline_runs_status")),
        sa.ForeignKeyConstraint(["retry_of_run_id"], ["meta.pipeline_runs.id"],
                                name=op.f("fk_pipeline_runs_retry_of_run_id_pipeline_runs")),
        sa.ForeignKeyConstraint(["source_id"], ["meta.sources.id"],
                                name=op.f("fk_pipeline_runs_source_id_sources")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pipeline_runs")),
        schema="meta",
    )
    op.create_index("ix_pipeline_runs_source_dataset", "pipeline_runs",
                    ["source_id", "dataset", "started_at"], schema="meta")

    op.create_table(
        "checkpoints",
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("dataset", sa.String(50), nullable=False),
        sa.Column("cursor_value", sa.String(64)),
        sa.Column("run_id", sa.BigInteger()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=_now(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["meta.pipeline_runs.id"],
                                name=op.f("fk_checkpoints_run_id_pipeline_runs")),
        sa.ForeignKeyConstraint(["source_id"], ["meta.sources.id"],
                                name=op.f("fk_checkpoints_source_id_sources")),
        sa.PrimaryKeyConstraint("source_id", "dataset", name=op.f("pk_checkpoints")),
        schema="meta",
    )

    for name in RAW_DATASETS:
        op.create_table(
            name,
            sa.Column("id", sa.BigInteger(), nullable=False),
            sa.Column("source_id", sa.Integer(), nullable=False),
            sa.Column("run_id", sa.BigInteger(), nullable=False),
            sa.Column("record_key", sa.String(200)),
            sa.Column("record_hash", sa.String(64), nullable=False),
            sa.Column("payload", JSONB(), nullable=False),
            sa.Column("source_location", sa.Text()),
            sa.Column("source_position", sa.Integer()),
            sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=_now(),
                      nullable=False),
            sa.ForeignKeyConstraint(["run_id"], ["meta.pipeline_runs.id"],
                                    name=op.f(f"fk_{name}_run_id_pipeline_runs")),
            sa.ForeignKeyConstraint(["source_id"], ["meta.sources.id"],
                                    name=op.f(f"fk_{name}_source_id_sources")),
            sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
            schema="raw",
        )
        op.create_index(f"ix_raw_{name}_run", name, ["run_id"], schema="raw")
        op.create_index(f"ix_raw_{name}_source_key", name, ["source_id", "record_key"],
                        schema="raw")


def downgrade() -> None:
    for name in RAW_DATASETS:
        op.drop_table(name, schema="raw")  
    op.drop_table("checkpoints", schema="meta")
    op.drop_table("pipeline_runs", schema="meta")
    op.drop_table("sources", schema="meta")
