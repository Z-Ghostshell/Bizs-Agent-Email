"""email_rules.body_context_chars default 200000

Revision ID: hysp023
Revises: hysp022
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp023"
down_revision: str | None = "hysp022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "email_rules",
        "body_context_chars",
        existing_type=sa.Integer(),
        server_default="200000",
    )


def downgrade() -> None:
    op.alter_column(
        "email_rules",
        "body_context_chars",
        existing_type=sa.Integer(),
        server_default="50000",
    )
