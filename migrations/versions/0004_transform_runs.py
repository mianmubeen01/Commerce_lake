"""transform runs

Creates meta.transform_runs: one row per `dbt build`, with how many models were
built and how many tests passed or failed.

Revision ID: 0004
Revises: 0003
Create Date: 2026-11-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "transform_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), server_default="running", nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("models_built", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tests_passed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("tests_failed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("warnings", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_message", sa.Text()),
        sa.Column("prefect_flow_run_id", sa.String(64)),
        sa.CheckConstraint("status IN ('running', 'success', 'failed')",
                           name=op.f("ck_transform_runs_status")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transform_runs")),
        schema="meta",
    )


def downgrade() -> None:
    op.drop_table("transform_runs", schema="meta")
