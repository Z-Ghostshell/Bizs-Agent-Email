"""mailboxes.current_user_id nullable (clear holder on alias removal)

Revision ID: hysp007
Revises: hysp006
Create Date: 2026-04-17

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp007"
down_revision: str | None = "hysp006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "mailboxes",
        "current_user_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "mailboxes",
        "current_user_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
