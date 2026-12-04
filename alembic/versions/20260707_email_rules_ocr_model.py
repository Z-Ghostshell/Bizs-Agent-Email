"""email_rules.ocr_model column

Revision ID: hysp022
Revises: hysp021
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp022"
down_revision: str | None = "hysp021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_rules",
        sa.Column("ocr_model", sa.String(length=100), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("email_rules", "ocr_model")
