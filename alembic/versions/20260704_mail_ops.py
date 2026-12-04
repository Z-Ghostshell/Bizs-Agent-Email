"""deleted_mail_messages and admin_operation_audits

Revision ID: hysp017
Revises: hysp016
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp017"
down_revision: str | None = "hysp016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "deleted_mail_messages",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("deletion_source", sa.String(), nullable=False),
        sa.Column("original_message_id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("group_id", sa.BigInteger(), nullable=True),
        sa.Column("mailbox_id", sa.BigInteger(), nullable=True),
        sa.Column("mailbox_normalized_address", sa.String(), nullable=True),
        sa.Column("direction", sa.String(), nullable=False),
        sa.Column("message_id", sa.String(), nullable=True),
        sa.Column("from_address", sa.String(), nullable=False),
        sa.Column("to_address", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("r2_bucket", sa.String(), nullable=True),
        sa.Column("r2_object_key", sa.String(), nullable=True),
        sa.Column("raw_size", sa.Integer(), server_default="0", nullable=False),
        sa.Column("blob_purged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("blob_purge_error", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["deleted_by_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_deleted_mail_messages_id"), "deleted_mail_messages", ["id"], unique=False)
    op.create_index(
        "ix_deleted_mail_messages_purge_pending",
        "deleted_mail_messages",
        ["blob_purged_at", "occurred_at"],
        unique=False,
    )
    op.create_index(
        "ix_deleted_mail_messages_mailbox_occurred",
        "deleted_mail_messages",
        ["mailbox_normalized_address", "occurred_at"],
        unique=False,
    )
    op.create_index(
        "ix_deleted_mail_messages_user_occurred",
        "deleted_mail_messages",
        ["user_id", "occurred_at"],
        unique=False,
    )
    op.create_index(
        "ix_deleted_mail_messages_group_occurred",
        "deleted_mail_messages",
        ["group_id", "occurred_at"],
        unique=False,
    )

    op.create_table(
        "admin_operation_audits",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_email", sa.String(), nullable=False),
        sa.Column("operation", sa.String(), nullable=False),
        sa.Column("request_params", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_admin_operation_audits_id"), "admin_operation_audits", ["id"], unique=False)
    op.create_index(
        "ix_admin_operation_audits_created_at",
        "admin_operation_audits",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_admin_operation_audits_operation_created",
        "admin_operation_audits",
        ["operation", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_admin_operation_audits_actor_created",
        "admin_operation_audits",
        ["actor_user_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_admin_operation_audits_actor_created", table_name="admin_operation_audits")
    op.drop_index("ix_admin_operation_audits_operation_created", table_name="admin_operation_audits")
    op.drop_index("ix_admin_operation_audits_created_at", table_name="admin_operation_audits")
    op.drop_index(op.f("ix_admin_operation_audits_id"), table_name="admin_operation_audits")
    op.drop_table("admin_operation_audits")

    op.drop_index("ix_deleted_mail_messages_group_occurred", table_name="deleted_mail_messages")
    op.drop_index("ix_deleted_mail_messages_user_occurred", table_name="deleted_mail_messages")
    op.drop_index("ix_deleted_mail_messages_mailbox_occurred", table_name="deleted_mail_messages")
    op.drop_index("ix_deleted_mail_messages_purge_pending", table_name="deleted_mail_messages")
    op.drop_index(op.f("ix_deleted_mail_messages_id"), table_name="deleted_mail_messages")
    op.drop_table("deleted_mail_messages")
