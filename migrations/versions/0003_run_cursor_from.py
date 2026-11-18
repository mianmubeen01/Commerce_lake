"""run cursor_from

Adds meta.pipeline_runs.cursor_from: the checkpoint an incremental run started
from (NULL for historical runs). Makes every run explainable: "read changes
since X".

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("pipeline_runs", sa.Column("cursor_from", sa.String(64)), schema="meta")


def downgrade() -> None:
    op.drop_column("pipeline_runs", "cursor_from", schema="meta")
