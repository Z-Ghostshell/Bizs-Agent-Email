"""system_outbound_operation_logs

Revision ID: hysp019
Revises: hysp018
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp019"
down_revision: str | None = "hysp018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "system_outbound_operation_logs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("operation", sa.String(), nullable=False),
        sa.Column("trigger", sa.String(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("user_email", sa.String(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=True),
        sa.Column("group_email", sa.String(), nullable=True),
        sa.Column("destination_email", sa.String(), nullable=False),
        sa.Column("inbound_message_id", sa.BigInteger(), nullable=True),
        sa.Column("subject", sa.String(), nullable=True),
        sa.Column("send_success", sa.Boolean(), nullable=False),
        sa.Column("storage_success", sa.Boolean(), nullable=False),
        sa.Column("resend_id", sa.String(), nullable=True),
        sa.Column("message_id", sa.String(), nullable=True),
        sa.Column("r2_bucket", sa.String(), nullable=True),
        sa.Column("r2_object_key", sa.String(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["group_id"], ["mail_groups.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_system_outbound_operation_logs_id"),
        "system_outbound_operation_logs",
        ["id"],
        unique=False,
    )
    op.create_index(
        "ix_system_outbound_operation_logs_created_at",
        "system_outbound_operation_logs",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_system_outbound_operation_logs_operation_created",
        "system_outbound_operation_logs",
        ["operation", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_system_outbound_operation_logs_user_created",
        "system_outbound_operation_logs",
        ["user_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_system_outbound_operation_logs_user_created", table_name="system_outbound_operation_logs")
    op.drop_index("ix_system_outbound_operation_logs_operation_created", table_name="system_outbound_operation_logs")
    op.drop_index("ix_system_outbound_operation_logs_created_at", table_name="system_outbound_operation_logs")
    op.drop_index(op.f("ix_system_outbound_operation_logs_id"), table_name="system_outbound_operation_logs")
    op.drop_table("system_outbound_operation_logs")
