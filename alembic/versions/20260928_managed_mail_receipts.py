"""Add durable managed-mail receipt inventory and epoch-bound content.

Revision ID: hysp027
Revises: hysp026
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp027"
down_revision: str | None = "hysp026"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Stage 1 epochs already exist. This candidate key prevents a receipt or
    # content row from binding an epoch belonging to another resource.
    op.create_unique_constraint("uq_managed_mail_epoch_resource_id", "managed_mail_epochs", ["resource_id", "id"])

    op.create_table(
        "managed_mail_inbound_receipts",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("resource_id", sa.BigInteger(), nullable=False),
        sa.Column("epoch_id", sa.BigInteger(), nullable=False),
        sa.Column("normalized_address", sa.String(length=320), nullable=False),
        sa.Column("registry_revision", sa.Integer(), nullable=False),
        sa.Column("storage_backend", sa.String(length=32), nullable=False),
        sa.Column("bucket", sa.String(length=255), nullable=False),
        sa.Column("object_key", sa.String(), nullable=False),
        sa.Column("status", sa.String(length=24), server_default="pending", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("normalized_address = lower(normalized_address)", name="ck_managed_mail_receipt_address_lower"),
        sa.CheckConstraint("registry_revision >= 1", name="ck_managed_mail_receipt_registry_revision"),
        sa.CheckConstraint("status IN ('pending','indexed','purging')", name="ck_managed_mail_receipt_status"),
        sa.CheckConstraint("status != 'indexed' OR indexed_at IS NOT NULL", name="ck_managed_mail_receipt_indexed_at"),
        sa.CheckConstraint("status != 'pending' OR indexed_at IS NULL", name="ck_managed_mail_receipt_pending_at"),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_mail_receipt_resource_epoch",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("object_key"),
        sa.UniqueConstraint("resource_id", "epoch_id", "id", name="uq_managed_mail_receipt_resource_epoch_id"),
    )
    op.create_index("ix_managed_mail_receipt_epoch_status", "managed_mail_inbound_receipts", ["resource_id", "epoch_id", "status"])
    op.create_index("ix_managed_mail_receipt_pending_expiry", "managed_mail_inbound_receipts", ["status", "expires_at"])

    op.create_table(
        "managed_mail_purge_watermarks",
        sa.Column("resource_id", sa.BigInteger(), nullable=False),
        sa.Column("epoch_id", sa.BigInteger(), nullable=False),
        sa.Column("purged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("receipt_count", sa.Integer(), nullable=False),
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("thread_count", sa.Integer(), nullable=False),
        sa.Column("object_count", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "receipt_count >= 0 AND message_count >= 0 AND thread_count >= 0 AND object_count >= 0",
            name="ck_managed_mail_purge_watermark_counts",
        ),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_mail_purge_watermark_resource_epoch",
        ),
        sa.PrimaryKeyConstraint("resource_id", "epoch_id"),
    )

    # Both existing mail tables are legacy-only before this migration. Their
    # additive columns retain NULL/false server defaults; no content backfill.
    op.add_column("email_threads", sa.Column("is_managed", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("email_threads", sa.Column("managed_resource_id", sa.BigInteger(), nullable=True))
    op.add_column("email_threads", sa.Column("managed_epoch_id", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        "ck_email_thread_managed_ownership",
        "email_threads",
        "(is_managed AND managed_resource_id IS NOT NULL AND managed_epoch_id IS NOT NULL "
        "AND user_id IS NULL AND group_id IS NULL AND mailbox_id IS NULL) "
        "OR (NOT is_managed AND managed_resource_id IS NULL AND managed_epoch_id IS NULL)",
    )
    op.create_foreign_key(
        "fk_email_thread_resource_epoch",
        "email_threads",
        "managed_mail_epochs",
        ["managed_resource_id", "managed_epoch_id"],
        ["resource_id", "id"],
    )
    op.create_unique_constraint("uq_email_thread_id_managed", "email_threads", ["id", "is_managed"])
    op.create_unique_constraint("uq_email_thread_id_resource_epoch", "email_threads", ["id", "managed_resource_id", "managed_epoch_id"])
    op.create_index("ix_email_thread_managed_epoch_activity", "email_threads", ["managed_resource_id", "managed_epoch_id", "last_activity_at"])

    op.add_column("mail_messages", sa.Column("is_managed", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("mail_messages", sa.Column("managed_resource_id", sa.BigInteger(), nullable=True))
    op.add_column("mail_messages", sa.Column("managed_epoch_id", sa.BigInteger(), nullable=True))
    op.add_column("mail_messages", sa.Column("managed_receipt_id", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        "ck_mail_message_managed_ownership",
        "mail_messages",
        "(is_managed AND managed_resource_id IS NOT NULL AND managed_epoch_id IS NOT NULL "
        "AND user_id IS NULL AND group_id IS NULL AND mailbox_id IS NULL AND sender_user_id IS NULL) "
        "OR (NOT is_managed AND managed_resource_id IS NULL AND managed_epoch_id IS NULL AND managed_receipt_id IS NULL)",
    )
    op.create_check_constraint(
        "ck_mail_message_managed_inbound_receipt",
        "mail_messages",
        "NOT is_managed OR direction != 'inbound' OR managed_receipt_id IS NOT NULL",
    )
    op.create_foreign_key(
        "fk_mail_message_resource_epoch",
        "mail_messages",
        "managed_mail_epochs",
        ["managed_resource_id", "managed_epoch_id"],
        ["resource_id", "id"],
    )
    op.create_foreign_key(
        "fk_mail_message_thread_managed",
        "mail_messages",
        "email_threads",
        ["thread_id", "is_managed"],
        ["id", "is_managed"],
    )
    op.create_foreign_key(
        "fk_mail_message_thread_resource_epoch",
        "mail_messages",
        "email_threads",
        ["thread_id", "managed_resource_id", "managed_epoch_id"],
        ["id", "managed_resource_id", "managed_epoch_id"],
    )
    op.create_foreign_key(
        "fk_mail_message_managed_receipt",
        "mail_messages",
        "managed_mail_inbound_receipts",
        ["managed_resource_id", "managed_epoch_id", "managed_receipt_id"],
        ["resource_id", "epoch_id", "id"],
    )
    op.create_unique_constraint("uq_mail_message_managed_receipt_id", "mail_messages", ["managed_receipt_id"])
    op.create_index("ix_mail_message_managed_epoch_occurred", "mail_messages", ["managed_resource_id", "managed_epoch_id", "occurred_at"])


def downgrade() -> None:
    bind = op.get_bind()
    # Never discard durable inventory, watermark evidence, or indexed managed
    # content. PostgreSQL FK/unique constraints serialize conflicting writes.
    bind.execute(
        sa.text("LOCK TABLE mail_messages, email_threads, managed_mail_inbound_receipts, managed_mail_purge_watermarks IN ACCESS EXCLUSIVE MODE")
    )
    counts = bind.execute(
        sa.text(
            """
            SELECT
                (SELECT count(*) FROM managed_mail_inbound_receipts),
                (SELECT count(*) FROM managed_mail_purge_watermarks),
                (SELECT count(*) FROM email_threads WHERE is_managed),
                (SELECT count(*) FROM mail_messages WHERE is_managed)
            """
        )
    ).one()
    if any(counts):
        raise RuntimeError("Refusing to drop managed-mail receipt, content, or purge watermark evidence")

    op.drop_index("ix_mail_message_managed_epoch_occurred", table_name="mail_messages")
    op.drop_constraint("uq_mail_message_managed_receipt_id", "mail_messages", type_="unique")
    op.drop_constraint("fk_mail_message_managed_receipt", "mail_messages", type_="foreignkey")
    op.drop_constraint("fk_mail_message_thread_resource_epoch", "mail_messages", type_="foreignkey")
    op.drop_constraint("fk_mail_message_thread_managed", "mail_messages", type_="foreignkey")
    op.drop_constraint("fk_mail_message_resource_epoch", "mail_messages", type_="foreignkey")
    op.drop_constraint("ck_mail_message_managed_inbound_receipt", "mail_messages", type_="check")
    op.drop_constraint("ck_mail_message_managed_ownership", "mail_messages", type_="check")
    op.drop_column("mail_messages", "managed_receipt_id")
    op.drop_column("mail_messages", "managed_epoch_id")
    op.drop_column("mail_messages", "managed_resource_id")
    op.drop_column("mail_messages", "is_managed")

    op.drop_index("ix_email_thread_managed_epoch_activity", table_name="email_threads")
    op.drop_constraint("uq_email_thread_id_resource_epoch", "email_threads", type_="unique")
    op.drop_constraint("uq_email_thread_id_managed", "email_threads", type_="unique")
    op.drop_constraint("fk_email_thread_resource_epoch", "email_threads", type_="foreignkey")
    op.drop_constraint("ck_email_thread_managed_ownership", "email_threads", type_="check")
    op.drop_column("email_threads", "managed_epoch_id")
    op.drop_column("email_threads", "managed_resource_id")
    op.drop_column("email_threads", "is_managed")

    op.drop_table("managed_mail_purge_watermarks")
    op.drop_index("ix_managed_mail_receipt_pending_expiry", table_name="managed_mail_inbound_receipts")
    op.drop_index("ix_managed_mail_receipt_epoch_status", table_name="managed_mail_inbound_receipts")
    op.drop_table("managed_mail_inbound_receipts")
    op.drop_constraint("uq_managed_mail_epoch_resource_id", "managed_mail_epochs", type_="unique")
