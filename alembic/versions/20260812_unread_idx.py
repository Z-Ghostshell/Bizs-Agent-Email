"""partial indexes for inbound unread counts

Revision ID: hysp025
Revises: hysp024
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp025"
down_revision: str | None = "hysp024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_mail_msg_unread_personal",
        "mail_messages",
        ["user_id", "mailbox_id"],
        unique=False,
        postgresql_where=sa.text("direction = 'inbound' AND inbox_status = 'unread' AND group_id IS NULL"),
    )
    op.create_index(
        "ix_mail_msg_unread_group",
        "mail_messages",
        ["group_id"],
        unique=False,
        postgresql_where=sa.text("direction = 'inbound' AND inbox_status = 'unread' AND group_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_mail_msg_unread_group", table_name="mail_messages")
    op.drop_index("ix_mail_msg_unread_personal", table_name="mail_messages")
