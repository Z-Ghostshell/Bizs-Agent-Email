"""mail_messages outbound_source columns

Revision ID: hysp020
Revises: hysp019
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp020"
down_revision: str | None = "hysp019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mail_messages", sa.Column("outbound_source", sa.String(length=20), nullable=True))
    op.add_column("mail_messages", sa.Column("outbound_source_label", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("mail_messages", "outbound_source_label")
    op.drop_column("mail_messages", "outbound_source")
