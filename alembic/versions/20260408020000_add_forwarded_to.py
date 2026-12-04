"""add forwarded_to to mail_messages

Revision ID: hysp004
Revises: hysp003
Create Date: 2026-04-08

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp004"
down_revision: str | None = "hysp003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mail_messages", sa.Column("forwarded_to", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("mail_messages", "forwarded_to")
