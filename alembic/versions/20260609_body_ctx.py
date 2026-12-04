"""add body_context_chars to email_rules

Revision ID: hysp015
Revises: hysp014
Create Date: 2026-06-09

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp015"
down_revision: str | None = "hysp014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_rules",
        sa.Column("body_context_chars", sa.Integer(), nullable=False, server_default="50000"),
    )


def downgrade() -> None:
    op.drop_column("email_rules", "body_context_chars")
