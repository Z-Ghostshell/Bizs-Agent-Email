"""add mail_group_aliases

Revision ID: hysp008
Revises: hysp007
Create Date: 2026-04-18

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp008"
down_revision: str | None = "hysp007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mail_group_aliases",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], ["mail_groups.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_mail_group_aliases_email"), "mail_group_aliases", ["email"], unique=True)
    op.create_index(op.f("ix_mail_group_aliases_group_id"), "mail_group_aliases", ["group_id"], unique=False)
    op.create_index(op.f("ix_mail_group_aliases_id"), "mail_group_aliases", ["id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_mail_group_aliases_id"), table_name="mail_group_aliases")
    op.drop_index(op.f("ix_mail_group_aliases_group_id"), table_name="mail_group_aliases")
    op.drop_index(op.f("ix_mail_group_aliases_email"), table_name="mail_group_aliases")
    op.drop_table("mail_group_aliases")
