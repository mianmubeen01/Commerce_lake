"""ingestion settings per source + alerts

UC-03: a source now remembers WHAT to load and HOW:
  meta.sources.datasets          JSON list of dataset names (NULL = all datasets)
  meta.sources.ingest_mode       default mode for scheduled/started loads
  meta.sources.schedule_minutes  how often the scheduler loads it (NULL = not scheduled)

UC-16 / Notification Service: meta.alerts records every alert event
(failed run, failed validation, failed transform, stale data) and whether it
was delivered to the configured channel.

The read-only role may now hold 10 connections (was 5): the API (pool 2) and
Metabase (pool 3, docker-compose.yml) share it, with room for tests and DBeaver.

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("datasets", postgresql.JSONB()), schema="meta")
    op.add_column("sources", sa.Column("ingest_mode", sa.String(20),
                                       server_default="incremental", nullable=False),
                  schema="meta")
    op.add_column("sources", sa.Column("schedule_minutes", sa.Integer()), schema="meta")
    op.create_check_constraint(op.f("ck_sources_ingest_mode"), "sources",
                               "ingest_mode IN ('historical', 'incremental')", schema="meta")
    op.create_check_constraint(op.f("ck_sources_schedule_minutes"), "sources",
                               "schedule_minutes IS NULL OR schedule_minutes BETWEEN 5 AND 10080",
                               schema="meta")

    op.create_table(
        "alerts",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
                  nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("source", sa.String(100)),
        sa.Column("dataset", sa.String(50)),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("ref_type", sa.String(40)),
        sa.Column("ref_id", sa.BigInteger()),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("delivered", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("delivery_error", sa.Text()),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("acknowledged_by_id", sa.BigInteger()),
        sa.CheckConstraint("severity IN ('critical', 'warning', 'info')",
                           name=op.f("ck_alerts_severity")),
        sa.ForeignKeyConstraint(["acknowledged_by_id"], ["meta.users.id"],
                                name=op.f("fk_alerts_acknowledged_by_id_users")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alerts")),
        schema="meta",
    )
    op.create_index("ix_alerts_open", "alerts", ["kind", "source", "dataset", "acknowledged_at"],
                    schema="meta")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'commercelake_reader') THEN
                ALTER ROLE commercelake_reader CONNECTION LIMIT 10;
            END IF;
        END $$""")


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'commercelake_reader') THEN
                ALTER ROLE commercelake_reader CONNECTION LIMIT 5;
            END IF;
        END $$""")
    op.drop_index("ix_alerts_open", table_name="alerts", schema="meta")
    op.drop_table("alerts", schema="meta")
    op.drop_constraint(op.f("ck_sources_schedule_minutes"), "sources", schema="meta")
    op.drop_constraint(op.f("ck_sources_ingest_mode"), "sources", schema="meta")
    op.drop_column("sources", "schedule_minutes", schema="meta")
    op.drop_column("sources", "ingest_mode", schema="meta")
    op.drop_column("sources", "datasets", schema="meta")
