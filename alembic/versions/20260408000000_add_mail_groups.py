"""add mail groups and group support to threads/messages

Revision ID: hysp002
Revises: hysp001
Create Date: 2026-04-08

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp002"
down_revision: str | None = "hysp001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Add role column to users
    op.add_column("users", sa.Column("role", sa.String(), server_default="user", nullable=False))

    # 2. Create mail_groups table
    op.create_table(
        "mail_groups",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_mail_groups_id"), "mail_groups", ["id"], unique=False)
    op.create_index(op.f("ix_mail_groups_email"), "mail_groups", ["email"], unique=True)
    op.create_index(op.f("ix_mail_groups_owner_id"), "mail_groups", ["owner_id"], unique=False)

    # 3. Create mail_group_members table
    op.create_table(
        "mail_group_members",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], ["mail_groups.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("group_id", "user_id", name="uq_mail_group_members_group_user"),
    )
    op.create_index(op.f("ix_mail_group_members_id"), "mail_group_members", ["id"], unique=False)
    op.create_index(op.f("ix_mail_group_members_group_id"), "mail_group_members", ["group_id"], unique=False)
    op.create_index(op.f("ix_mail_group_members_user_id"), "mail_group_members", ["user_id"], unique=False)

    # 4. Alter email_threads: user_id nullable, add group_id
    op.alter_column("email_threads", "user_id", existing_type=sa.BigInteger(), nullable=True)
    op.add_column(
        "email_threads",
        sa.Column("group_id", sa.BigInteger(), sa.ForeignKey("mail_groups.id"), nullable=True),
    )
    op.create_index(op.f("ix_email_threads_group_id"), "email_threads", ["group_id"], unique=False)

    # 5. Alter mail_messages: user_id nullable, add group_id + sender_user_id
    op.alter_column("mail_messages", "user_id", existing_type=sa.BigInteger(), nullable=True)
    op.add_column(
        "mail_messages",
        sa.Column("group_id", sa.BigInteger(), sa.ForeignKey("mail_groups.id"), nullable=True),
    )
    op.add_column(
        "mail_messages",
        sa.Column("sender_user_id", sa.BigInteger(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.create_index(op.f("ix_mail_messages_group_id"), "mail_messages", ["group_id"], unique=False)
    op.create_index(
        "uq_mail_message_group_message_id",
        "mail_messages",
        ["group_id", "message_id"],
        unique=True,
        postgresql_where=sa.text("group_id IS NOT NULL AND message_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_mail_message_group_message_id", table_name="mail_messages")
    op.drop_index(op.f("ix_mail_messages_group_id"), table_name="mail_messages")
    op.drop_column("mail_messages", "sender_user_id")
    op.drop_column("mail_messages", "group_id")
    op.alter_column("mail_messages", "user_id", existing_type=sa.BigInteger(), nullable=False)

    op.drop_index(op.f("ix_email_threads_group_id"), table_name="email_threads")
    op.drop_column("email_threads", "group_id")
    op.alter_column("email_threads", "user_id", existing_type=sa.BigInteger(), nullable=False)

    op.drop_index(op.f("ix_mail_group_members_user_id"), table_name="mail_group_members")
    op.drop_index(op.f("ix_mail_group_members_group_id"), table_name="mail_group_members")
    op.drop_index(op.f("ix_mail_group_members_id"), table_name="mail_group_members")
    op.drop_table("mail_group_members")

    op.drop_index(op.f("ix_mail_groups_owner_id"), table_name="mail_groups")
    op.drop_index(op.f("ix_mail_groups_email"), table_name="mail_groups")
    op.drop_index(op.f("ix_mail_groups_id"), table_name="mail_groups")
    op.drop_table("mail_groups")

    op.drop_column("users", "role")
