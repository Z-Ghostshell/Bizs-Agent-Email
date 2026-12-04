"""Anchor backend-qualified epoch storage targets before managed receipt.

Revision ID: hysp029
Revises: hysp028
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp029"
down_revision: str | None = "hysp028"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Existing epochs predate target tracking. False means the empty-epoch
    # inventory is unknown; never infer it from today's mutable configuration.
    op.add_column("managed_mail_epochs", sa.Column("storage_targets_initialized", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("managed_mail_epochs", sa.Column("last_purge_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "managed_mail_epoch_storage_targets",
        sa.Column("resource_id", sa.BigInteger(), primary_key=True),
        sa.Column("epoch_id", sa.BigInteger(), primary_key=True),
        sa.Column("storage_backend", sa.String(length=32), primary_key=True),
        sa.Column("bucket", sa.String(length=255), primary_key=True),
        sa.CheckConstraint("storage_backend IN ('r2','azure_blob')", name="ck_managed_epoch_target_backend"),
        sa.CheckConstraint("bucket != ''", name="ck_managed_epoch_target_bucket"),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_epoch_target_resource_epoch",
        ),
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "LOCK TABLE managed_mail_epochs, managed_mail_epoch_storage_targets, "
            "managed_mail_inbound_receipts, managed_mail_purge_watermarks IN ACCESS EXCLUSIVE MODE"
        )
    )
    counts = bind.execute(
        sa.text(
            "SELECT (SELECT count(*) FROM managed_mail_epoch_storage_targets), "
            "(SELECT count(*) FROM managed_mail_epochs WHERE storage_targets_initialized OR last_purge_attempt_at IS NOT NULL), "
            "(SELECT count(*) FROM managed_mail_inbound_receipts), "
            "(SELECT count(*) FROM managed_mail_purge_watermarks)"
        )
    ).one()
    if any(counts):
        raise RuntimeError("Refusing to discard managed epoch storage provenance")
    op.drop_table("managed_mail_epoch_storage_targets")
    op.drop_column("managed_mail_epochs", "last_purge_attempt_at")
    op.drop_column("managed_mail_epochs", "storage_targets_initialized")
