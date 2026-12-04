"""user_api_keys.source distinguishes provision and manual keys.

Revision ID: hysp034
Revises: hysp033
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp034"
down_revision: str | None = "hysp033"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "user_api_keys",
        sa.Column("source", sa.String(), nullable=False, server_default="provision"),
    )


def downgrade() -> None:
    op.drop_column("user_api_keys", "source")
