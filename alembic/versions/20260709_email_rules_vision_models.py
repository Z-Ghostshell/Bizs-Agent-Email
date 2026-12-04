"""email_rules vision_model and image_classify_model columns

Revision ID: hysp024
Revises: hysp023
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "hysp024"
down_revision: str | None = "hysp023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "email_rules",
        sa.Column("vision_model", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "email_rules",
        sa.Column("image_classify_model", sa.String(length=100), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("email_rules", "image_classify_model")
    op.drop_column("email_rules", "vision_model")
