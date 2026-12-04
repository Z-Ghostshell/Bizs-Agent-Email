"""add sendto_prompt to email_rules

Revision ID: hysp013
Revises: hysp012
Create Date: 2026-06-02

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp013"
down_revision: str | None = "hysp012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("email_rules", sa.Column("sendto_prompt", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("email_rules", "sendto_prompt")
