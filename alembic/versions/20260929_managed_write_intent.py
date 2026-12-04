"""Durable one-shot managed provider write admission.

Revision ID: hysp031
Revises: hysp030 (physical-account receipt and target provenance)
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp031"
down_revision: str | None = "hysp030"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Old preflighted receipts may already have a provider PUT in flight,
    # regardless of status or expiry. They cannot be assumed unadmitted.
    op.add_column(
        "managed_mail_inbound_receipts",
        sa.Column("write_state", sa.String(length=24), server_default="legacy_unknown", nullable=False),
    )
    op.add_column("managed_mail_inbound_receipts", sa.Column("write_admitted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("managed_mail_inbound_receipts", sa.Column("write_completed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_managed_mail_receipt_write_state",
        "managed_mail_inbound_receipts",
        "write_state IN ('legacy_unknown','unadmitted','writing','stored')",
    )
    op.create_check_constraint(
        "ck_managed_mail_receipt_unadmitted", "managed_mail_inbound_receipts", "write_state != 'unadmitted' OR write_admitted_at IS NULL"
    )
    op.create_check_constraint(
        "ck_managed_mail_receipt_completed", "managed_mail_inbound_receipts", "write_state != 'stored' OR write_completed_at IS NOT NULL"
    )
    op.create_index(
        "ix_managed_mail_receipt_epoch_write_state",
        "managed_mail_inbound_receipts",
        ["resource_id", "epoch_id", "write_state"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(sa.text("LOCK TABLE managed_mail_inbound_receipts IN ACCESS EXCLUSIVE MODE"))
    if bind.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM managed_mail_inbound_receipts WHERE write_state != 'legacy_unknown')")):
        raise RuntimeError("Refusing to discard durable managed write admission/completion inventory")
    op.drop_index("ix_managed_mail_receipt_epoch_write_state", table_name="managed_mail_inbound_receipts")
    op.drop_constraint("ck_managed_mail_receipt_completed", "managed_mail_inbound_receipts", type_="check")
    op.drop_constraint("ck_managed_mail_receipt_unadmitted", "managed_mail_inbound_receipts", type_="check")
    op.drop_constraint("ck_managed_mail_receipt_write_state", "managed_mail_inbound_receipts", type_="check")
    op.drop_column("managed_mail_inbound_receipts", "write_completed_at")
    op.drop_column("managed_mail_inbound_receipts", "write_admitted_at")
    op.drop_column("managed_mail_inbound_receipts", "write_state")
