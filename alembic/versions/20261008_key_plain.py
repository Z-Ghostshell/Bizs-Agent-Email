"""manual user_api_keys keep plaintext so the owner can copy them.

Revision ID: hysp035
Revises: hysp034
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp035"
down_revision: str | None = "hysp034"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("user_api_keys", sa.Column("key_secret", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("user_api_keys", "key_secret")
