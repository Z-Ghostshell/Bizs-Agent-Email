"""login_exchange_tokens for one-time mail app login

Revision ID: hysp016
Revises: hysp015
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp016"
down_revision: str | None = "hysp015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "login_exchange_tokens",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_login_exchange_tokens_id"), "login_exchange_tokens", ["id"], unique=False)
    op.create_index(op.f("ix_login_exchange_tokens_token_hash"), "login_exchange_tokens", ["token_hash"], unique=True)
    op.create_index(op.f("ix_login_exchange_tokens_user_id"), "login_exchange_tokens", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_login_exchange_tokens_user_id"), table_name="login_exchange_tokens")
    op.drop_index(op.f("ix_login_exchange_tokens_token_hash"), table_name="login_exchange_tokens")
    op.drop_index(op.f("ix_login_exchange_tokens_id"), table_name="login_exchange_tokens")
    op.drop_table("login_exchange_tokens")
