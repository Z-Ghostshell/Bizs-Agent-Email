"""deleted_mail_messages restoration tracking

Revision ID: hysp018
Revises: hysp017
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp018"
down_revision: str | None = "hysp017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "deleted_mail_messages",
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "deleted_mail_messages",
        sa.Column("restoration_source", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("deleted_mail_messages", "restoration_source")
    op.drop_column("deleted_mail_messages", "restored_at")
