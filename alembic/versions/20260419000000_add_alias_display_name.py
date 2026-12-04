"""add display_name to user and group email aliases

Revision ID: hysp009
Revises: hysp008
Create Date: 2026-04-19

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp009"
down_revision: str | None = "hysp008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("user_email_aliases", sa.Column("display_name", sa.String(length=120), nullable=True))
    op.add_column("mail_group_aliases", sa.Column("display_name", sa.String(length=120), nullable=True))


def downgrade() -> None:
    op.drop_column("mail_group_aliases", "display_name")
    op.drop_column("user_email_aliases", "display_name")
