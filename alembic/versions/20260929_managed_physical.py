"""Record physical-account-qualified managed mail storage provenance.

Revision ID: hysp030
Revises: hysp029 (active Stage2 target inventory; integration requires that revision)
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp030"
down_revision: str | None = "hysp029"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Do not backfill from current credentials or from the old backend+bucket
    # inventory: the latter is not enough to identify a physical account.
    op.add_column(
        "managed_mail_epochs",
        sa.Column("physical_targets_initialized", sa.Boolean(), server_default="false", nullable=False),
    )
    op.create_table(
        "managed_mail_epoch_physical_targets",
        sa.Column("resource_id", sa.BigInteger(), primary_key=True),
        sa.Column("epoch_id", sa.BigInteger(), primary_key=True),
        sa.Column("storage_backend", sa.String(length=32), primary_key=True),
        sa.Column("physical_account", sa.String(length=255), primary_key=True),
        sa.Column("bucket", sa.String(length=255), primary_key=True),
        sa.CheckConstraint("storage_backend IN ('r2','azure_blob')", name="ck_managed_physical_target_backend"),
        sa.CheckConstraint("physical_account != '' AND bucket != ''", name="ck_managed_physical_target_nonempty"),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_physical_target_resource_epoch",
        ),
    )
    op.add_column("managed_mail_inbound_receipts", sa.Column("physical_account", sa.String(length=255), nullable=True))
    op.add_column(
        "managed_mail_purge_watermarks",
        sa.Column("physical_accounts_verified", sa.Boolean(), server_default="false", nullable=False),
    )
    op.create_foreign_key(
        "fk_managed_receipt_physical_target",
        "managed_mail_inbound_receipts",
        "managed_mail_epoch_physical_targets",
        ["resource_id", "epoch_id", "storage_backend", "physical_account", "bucket"],
        ["resource_id", "epoch_id", "storage_backend", "physical_account", "bucket"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                "LOCK TABLE managed_mail_epochs, managed_mail_epoch_physical_targets, "
                "managed_mail_inbound_receipts, managed_mail_purge_watermarks IN ACCESS EXCLUSIVE MODE"
            )
        )
    evidence = bind.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM managed_mail_epoch_physical_targets) "
            "OR EXISTS (SELECT 1 FROM managed_mail_epochs WHERE physical_targets_initialized) "
            "OR EXISTS (SELECT 1 FROM managed_mail_inbound_receipts WHERE physical_account IS NOT NULL) "
            "OR EXISTS (SELECT 1 FROM managed_mail_purge_watermarks WHERE physical_accounts_verified)"
        )
    )
    if evidence:
        raise RuntimeError("Refusing to discard managed-mail physical storage provenance")
    op.drop_constraint("fk_managed_receipt_physical_target", "managed_mail_inbound_receipts", type_="foreignkey")
    op.drop_column("managed_mail_inbound_receipts", "physical_account")
    op.drop_column("managed_mail_purge_watermarks", "physical_accounts_verified")
    op.drop_table("managed_mail_epoch_physical_targets")
    op.drop_column("managed_mail_epochs", "physical_targets_initialized")
