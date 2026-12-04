"""bizs ext mail: external_ref, api keys, inbox fields

Revision ID: hysp014
Revises: hysp013
Create Date: 2026-06-08

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp014"
down_revision: str | None = "hysp013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("external_ref", sa.String(), nullable=True))
    op.create_index("ix_users_external_ref", "users", ["external_ref"], unique=True)
    op.alter_column("users", "hashed_password", existing_type=sa.String(), nullable=True)

    op.create_table(
        "user_api_keys",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("key_hash", sa.String(), nullable=False),
        sa.Column("key_prefix", sa.String(), nullable=False),
        sa.Column("name", sa.String(), server_default="Default", nullable=False),
        sa.Column("scopes", sa.JSON(), server_default="[]", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_api_keys_user_id", "user_api_keys", ["user_id"])
    op.create_index("ix_user_api_keys_key_hash", "user_api_keys", ["key_hash"], unique=True)

    op.add_column(
        "mail_messages",
        sa.Column("inbox_status", sa.String(), server_default="unread", nullable=False),
    )
    op.add_column(
        "mail_messages",
        sa.Column("is_spam", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column("mail_messages", sa.Column("spam_reason", sa.String(), nullable=True))
    op.add_column("mail_messages", sa.Column("delivery_status", sa.String(), nullable=True))
    op.add_column("mail_messages", sa.Column("sent_by", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("mail_messages", "sent_by")
    op.drop_column("mail_messages", "delivery_status")
    op.drop_column("mail_messages", "spam_reason")
    op.drop_column("mail_messages", "is_spam")
    op.drop_column("mail_messages", "inbox_status")

    op.drop_index("ix_user_api_keys_key_hash", table_name="user_api_keys")
    op.drop_index("ix_user_api_keys_user_id", table_name="user_api_keys")
    op.drop_table("user_api_keys")

    op.alter_column("users", "hashed_password", existing_type=sa.String(), nullable=False)
    op.drop_index("ix_users_external_ref", table_name="users")
    op.drop_column("users", "external_ref")
