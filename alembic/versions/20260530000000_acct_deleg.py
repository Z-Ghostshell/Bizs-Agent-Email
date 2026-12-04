"""add account_delegations

Revision ID: hysp011
Revises: hysp010
Create Date: 2026-05-30

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp011"
down_revision: str | None = "hysp010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account_delegations",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("grantor_user_id", sa.BigInteger(), nullable=False),
        sa.Column("delegate_user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["delegate_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["grantor_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("grantor_user_id", "delegate_user_id", name="uq_account_delegations_grantor_delegate"),
    )
    op.create_index(op.f("ix_account_delegations_delegate_user_id"), "account_delegations", ["delegate_user_id"], unique=False)
    op.create_index(op.f("ix_account_delegations_grantor_user_id"), "account_delegations", ["grantor_user_id"], unique=False)
    op.create_index(op.f("ix_account_delegations_id"), "account_delegations", ["id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_account_delegations_id"), table_name="account_delegations")
    op.drop_index(op.f("ix_account_delegations_grantor_user_id"), table_name="account_delegations")
    op.drop_index(op.f("ix_account_delegations_delegate_user_id"), table_name="account_delegations")
    op.drop_table("account_delegations")
