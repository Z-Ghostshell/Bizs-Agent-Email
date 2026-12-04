"""add user_email_aliases

Revision ID: hysp005
Revises: hysp004
Create Date: 2026-04-15

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp005"
down_revision: str | None = "hysp004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_email_aliases",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_user_email_aliases_email"), "user_email_aliases", ["email"], unique=True)
    op.create_index(op.f("ix_user_email_aliases_id"), "user_email_aliases", ["id"], unique=False)
    op.create_index(op.f("ix_user_email_aliases_user_id"), "user_email_aliases", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_user_email_aliases_user_id"), table_name="user_email_aliases")
    op.drop_index(op.f("ix_user_email_aliases_id"), table_name="user_email_aliases")
    op.drop_index(op.f("ix_user_email_aliases_email"), table_name="user_email_aliases")
    op.drop_table("user_email_aliases")
