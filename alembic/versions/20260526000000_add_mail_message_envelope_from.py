"""add envelope_from to mail_messages

Revision ID: hysp010
Revises: hysp009
Create Date: 2026-05-26

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp010"
down_revision: str | None = "hysp009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mail_messages", sa.Column("envelope_from", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("mail_messages", "envelope_from")
