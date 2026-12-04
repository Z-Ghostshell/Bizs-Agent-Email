"""rule_execution_logs.match_trace JSON column

Revision ID: hysp021
Revises: hysp020
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "hysp021"
down_revision: str | None = "hysp020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "rule_execution_logs",
        sa.Column("match_trace", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("rule_execution_logs", "match_trace")
