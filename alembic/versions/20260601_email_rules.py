"""add email_rules and rule_execution_logs

Revision ID: hysp012
Revises: hysp011
Create Date: 2026-06-01

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp012"
down_revision: str | None = "hysp011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "email_rules",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=True),
        sa.Column("group_id", sa.BigInteger(), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("action", sa.String(length=20), server_default="nop", nullable=False),
        sa.Column("forward_to", sa.String(length=500), nullable=True),
        sa.Column("reply_prompt", sa.Text(), nullable=True),
        sa.Column("llm_model", sa.String(length=100), nullable=True),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column("stop_on_match", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("is_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "(user_id IS NOT NULL AND group_id IS NULL) OR (user_id IS NULL AND group_id IS NOT NULL)",
            name="ck_email_rules_owner_xor",
        ),
        sa.ForeignKeyConstraint(["group_id"], ["mail_groups.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_email_rules_group_id"), "email_rules", ["group_id"], unique=False)
    op.create_index(op.f("ix_email_rules_user_id"), "email_rules", ["user_id"], unique=False)
    op.create_index("ix_email_rules_group_enabled", "email_rules", ["group_id", "is_enabled"], unique=False)
    op.create_index("ix_email_rules_user_enabled", "email_rules", ["user_id", "is_enabled"], unique=False)
    op.create_index(
        "uq_email_rules_group_position",
        "email_rules",
        ["group_id", "position"],
        unique=True,
        postgresql_where=sa.text("group_id IS NOT NULL"),
    )
    op.create_index(
        "uq_email_rules_user_position",
        "email_rules",
        ["user_id", "position"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )

    op.create_table(
        "rule_execution_logs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("rule_id", sa.BigInteger(), nullable=True),
        sa.Column("rule_name", sa.String(length=200), nullable=False),
        sa.Column("owner_type", sa.String(length=10), nullable=False),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("mail_message_id", sa.BigInteger(), nullable=False),
        sa.Column("matched", sa.Boolean(), nullable=False),
        sa.Column("action_executed", sa.String(length=20), nullable=True),
        sa.Column("action_success", sa.Boolean(), nullable=True),
        sa.Column("action_detail", sa.Text(), nullable=True),
        sa.Column("llm_raw_response", sa.Text(), nullable=True),
        sa.Column("elapsed_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["mail_message_id"], ["mail_messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rule_id"], ["email_rules.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_rule_execution_logs_mail_message_id"), "rule_execution_logs", ["mail_message_id"], unique=False)
    op.create_index(op.f("ix_rule_execution_logs_owner_id"), "rule_execution_logs", ["owner_id"], unique=False)
    op.create_index(op.f("ix_rule_execution_logs_rule_id"), "rule_execution_logs", ["rule_id"], unique=False)
    op.create_index("ix_rule_execution_logs_mail_created", "rule_execution_logs", ["mail_message_id", "created_at"], unique=False)
    op.create_index("ix_rule_execution_logs_owner_created", "rule_execution_logs", ["owner_type", "owner_id", "created_at"], unique=False)
    op.create_index(
        "uq_rule_execution_logs_success_action",
        "rule_execution_logs",
        ["mail_message_id", "rule_id"],
        unique=True,
        postgresql_where=sa.text("action_success IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index("uq_rule_execution_logs_success_action", table_name="rule_execution_logs")
    op.drop_index("ix_rule_execution_logs_owner_created", table_name="rule_execution_logs")
    op.drop_index("ix_rule_execution_logs_mail_created", table_name="rule_execution_logs")
    op.drop_index(op.f("ix_rule_execution_logs_rule_id"), table_name="rule_execution_logs")
    op.drop_index(op.f("ix_rule_execution_logs_owner_id"), table_name="rule_execution_logs")
    op.drop_index(op.f("ix_rule_execution_logs_mail_message_id"), table_name="rule_execution_logs")
    op.drop_table("rule_execution_logs")

    op.drop_index("uq_email_rules_user_position", table_name="email_rules")
    op.drop_index("uq_email_rules_group_position", table_name="email_rules")
    op.drop_index("ix_email_rules_user_enabled", table_name="email_rules")
    op.drop_index("ix_email_rules_group_enabled", table_name="email_rules")
    op.drop_index(op.f("ix_email_rules_user_id"), table_name="email_rules")
    op.drop_index(op.f("ix_email_rules_group_id"), table_name="email_rules")
    op.drop_table("email_rules")
