"""add user_forward_settings table

Revision ID: hysp003
Revises: hysp002
Create Date: 2026-04-08

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp003"
down_revision: str | None = "hysp002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_forward_settings",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("forward_email", sa.String(), nullable=False),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("verification_code", sa.String(), nullable=True),
        sa.Column("code_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_user_forward_settings_user_id"),
    )
    op.create_index(op.f("ix_user_forward_settings_id"), "user_forward_settings", ["id"], unique=False)
    op.create_index(op.f("ix_user_forward_settings_user_id"), "user_forward_settings", ["user_id"], unique=True)


def downgrade() -> None:
    op.drop_index(op.f("ix_user_forward_settings_user_id"), table_name="user_forward_settings")
    op.drop_index(op.f("ix_user_forward_settings_id"), table_name="user_forward_settings")
    op.drop_table("user_forward_settings")
