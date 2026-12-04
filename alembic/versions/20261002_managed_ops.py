"""Add disabled managed operation, export and event inventories.

Revision ID: hysp033
Revises: hysp032
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp033"
down_revision: str | None = "hysp032"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "managed_outbound_operations",
        sa.Column("service_identity_id", sa.BigInteger(), sa.ForeignKey("platform_service_identities.id"), primary_key=True),
        sa.Column("operation_id", sa.String(255), primary_key=True),
        sa.Column("resource_id", sa.BigInteger(), nullable=False),
        sa.Column("epoch_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("client_intent_hash", sa.String(64), nullable=False),
        sa.Column("policy_version", sa.String(64), nullable=False),
        sa.Column("policy_snapshot", sa.JSON(), nullable=False),
        sa.Column("provider_idempotency_key", sa.String(128), nullable=False, unique=True),
        sa.Column("provider_window_ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recipient_units", sa.Integer(), server_default="1", nullable=False),
        sa.Column("encryption_version", sa.String(32), nullable=False),
        sa.Column("key_version", sa.String(128), nullable=False),
        sa.Column("nonce", sa.LargeBinary()),
        sa.Column("wrapped_dek", sa.LargeBinary()),
        sa.Column("ciphertext", sa.LargeBinary()),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("claim_token", sa.String(64)),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True)),
        sa.Column("provider_message_id", sa.String(255)),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("content_purged_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("resource_id", "epoch_id", "operation_id", name="uq_managed_outbound_epoch_operation"),
        sa.UniqueConstraint("service_identity_id", "resource_id", "epoch_id", "operation_id", name="uq_managed_outbound_identity_epoch"),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_outbound_resource_epoch",
        ),
        sa.CheckConstraint(
            "status IN ('prepared','dispatching','accepted','rejected','review_required','cancelled')",
            name="ck_managed_outbound_status",
        ),
        sa.CheckConstraint("kind IN ('send','reply')", name="ck_managed_outbound_kind"),
        sa.CheckConstraint("attempt >= 0 AND recipient_units = 1", name="ck_managed_outbound_attempt_units"),
        sa.CheckConstraint(
            "(claim_token IS NULL AND claim_expires_at IS NULL) OR (claim_token IS NOT NULL AND claim_expires_at IS NOT NULL)",
            name="ck_managed_outbound_claim",
        ),
        sa.CheckConstraint(
            "(content_purged_at IS NOT NULL AND status IN ('accepted','rejected','review_required','cancelled') "
            "AND ciphertext IS NULL AND wrapped_dek IS NULL AND nonce IS NULL) OR "
            "(content_purged_at IS NULL AND ciphertext IS NOT NULL AND wrapped_dek IS NOT NULL AND nonce IS NOT NULL)",
            name="ck_managed_outbound_ciphertext",
        ),
    )
    op.create_index("ix_managed_outbound_epoch_state", "managed_outbound_operations", ["resource_id", "epoch_id", "status"])
    op.create_index("ix_managed_outbound_claim", "managed_outbound_operations", ["status", "claim_expires_at"])
    op.create_table(
        "managed_export_operations",
        sa.Column("service_identity_id", sa.BigInteger(), sa.ForeignKey("platform_service_identities.id"), primary_key=True),
        sa.Column("operation_id", sa.String(255), primary_key=True),
        sa.Column("resource_id", sa.BigInteger(), nullable=False),
        sa.Column("epoch_id", sa.BigInteger(), nullable=False),
        sa.Column("client_intent_hash", sa.String(64), nullable=False),
        sa.Column("caller_hash", sa.String(64), nullable=False),
        sa.Column("recipient_key_fingerprint", sa.String(64), nullable=False),
        sa.Column("content_revision", sa.BigInteger(), nullable=False),
        sa.Column("byte_limit", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("claim_token", sa.String(64)),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True)),
        sa.Column("storage_backend", sa.String(32)),
        sa.Column("physical_account", sa.String(255)),
        sa.Column("bucket", sa.String(255)),
        sa.Column("object_key", sa.String(), unique=True),
        sa.Column("write_state", sa.String(16), server_default="unadmitted", nullable=False),
        sa.Column("wrapped_dek", sa.LargeBinary()),
        sa.Column("recipient_wrapped_dek", sa.LargeBinary()),
        sa.Column("encryption_version", sa.String(32)),
        sa.Column("key_version", sa.String(128)),
        sa.Column("byte_count", sa.BigInteger()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_export_resource_epoch",
        ),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id", "storage_backend", "physical_account", "bucket"],
            [
                "managed_mail_epoch_physical_targets.resource_id",
                "managed_mail_epoch_physical_targets.epoch_id",
                "managed_mail_epoch_physical_targets.storage_backend",
                "managed_mail_epoch_physical_targets.physical_account",
                "managed_mail_epoch_physical_targets.bucket",
            ],
            name="fk_managed_export_physical_target",
        ),
        sa.CheckConstraint("status IN ('queued','processing','ready','failed','expired')", name="ck_managed_export_status"),
        sa.CheckConstraint("write_state IN ('unadmitted','writing','stored')", name="ck_managed_export_write_state"),
        sa.CheckConstraint("attempt >= 0 AND content_revision >= 1 AND byte_limit > 0", name="ck_managed_export_limits"),
        sa.CheckConstraint(
            "(claim_token IS NULL AND claim_expires_at IS NULL) OR (claim_token IS NOT NULL AND claim_expires_at IS NOT NULL)",
            name="ck_managed_export_claim",
        ),
        sa.CheckConstraint(
            "(storage_backend IS NULL AND physical_account IS NULL AND bucket IS NULL AND object_key IS NULL) OR "
            "(storage_backend IS NOT NULL AND physical_account IS NOT NULL AND bucket IS NOT NULL AND object_key IS NOT NULL)",
            name="ck_managed_export_target",
        ),
        sa.CheckConstraint("status != 'ready' OR (write_state = 'stored' AND object_key IS NOT NULL)", name="ck_managed_export_ready"),
        sa.CheckConstraint(
            "status != 'expired' OR (wrapped_dek IS NULL AND recipient_wrapped_dek IS NULL AND write_state != 'writing')",
            name="ck_managed_export_expired_key",
        ),
    )
    op.create_index("ix_managed_export_epoch_state", "managed_export_operations", ["resource_id", "epoch_id", "status"])
    op.create_index("ix_managed_export_claim", "managed_export_operations", ["status", "claim_expires_at"])
    op.create_index(
        "uq_managed_export_active_epoch",
        "managed_export_operations",
        ["resource_id", "epoch_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued','processing')"),
    )
    op.create_table(
        "managed_export_handoffs",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("service_identity_id", sa.BigInteger(), nullable=False),
        sa.Column("export_operation_id", sa.String(255), nullable=False),
        sa.Column("caller_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["service_identity_id", "export_operation_id"],
            ["managed_export_operations.service_identity_id", "managed_export_operations.operation_id"],
            name="fk_managed_handoff_export",
        ),
        sa.CheckConstraint("consumed_at IS NULL OR consumed_at <= expires_at", name="ck_managed_handoff_consumed"),
    )
    op.create_index("ix_managed_handoff_export", "managed_export_handoffs", ["service_identity_id", "export_operation_id"])
    op.create_table(
        "managed_mail_outbox",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("event_kind", sa.String(64), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.BigInteger(), sa.ForeignKey("managed_mail_resources.id")),
        sa.Column("epoch_id", sa.BigInteger()),
        sa.Column("operation_id", sa.String(255)),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("claim_token", sa.String(64)),
        sa.Column("claim_expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_outbox_resource_epoch",
        ),
        sa.CheckConstraint("attempt >= 0", name="ck_managed_outbox_attempt"),
        sa.CheckConstraint(
            "(claim_token IS NULL AND claim_expires_at IS NULL) OR (claim_token IS NOT NULL AND claim_expires_at IS NOT NULL)",
            name="ck_managed_outbox_claim",
        ),
    )
    op.create_index("ix_managed_outbox_pending", "managed_mail_outbox", ["published_at", "claim_expires_at", "id"])
    op.create_index("ix_managed_outbox_resource", "managed_mail_outbox", ["resource_id", "id"])
    op.add_column("mail_messages", sa.Column("managed_outbound_operation_id", sa.String(255)))
    op.drop_constraint("ck_mail_message_managed_inbound_receipt", "mail_messages", type_="check")
    op.drop_constraint("ck_mail_message_managed_ownership", "mail_messages", type_="check")
    op.create_check_constraint(
        "ck_mail_message_managed_ownership",
        "mail_messages",
        "(is_managed AND managed_resource_id IS NOT NULL AND managed_epoch_id IS NOT NULL "
        "AND user_id IS NULL AND group_id IS NULL AND mailbox_id IS NULL AND sender_user_id IS NULL) "
        "OR (NOT is_managed AND managed_resource_id IS NULL AND managed_epoch_id IS NULL "
        "AND managed_receipt_id IS NULL AND managed_outbound_operation_id IS NULL)",
    )
    op.create_check_constraint(
        "ck_mail_message_managed_provenance",
        "mail_messages",
        "NOT is_managed OR (direction = 'inbound' AND managed_receipt_id IS NOT NULL "
        "AND managed_outbound_operation_id IS NULL) OR (direction = 'outbound' AND managed_receipt_id IS NULL "
        "AND managed_outbound_operation_id IS NOT NULL)",
    )
    op.create_unique_constraint("uq_mail_message_managed_outbound", "mail_messages", ["managed_outbound_operation_id"])
    op.create_foreign_key(
        "fk_mail_message_managed_outbound",
        "mail_messages",
        "managed_outbound_operations",
        ["managed_resource_id", "managed_epoch_id", "managed_outbound_operation_id"],
        ["resource_id", "epoch_id", "operation_id"],
    )
    op.create_table(
        "managed_mail_content_revisions",
        sa.Column("resource_id", sa.BigInteger(), primary_key=True),
        sa.Column("epoch_id", sa.BigInteger(), primary_key=True),
        sa.Column("revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_content_revision_epoch",
        ),
        sa.CheckConstraint("revision >= 1", name="ck_managed_content_revision_positive"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(
            sa.text(
                "LOCK TABLE managed_outbound_operations, managed_export_operations, managed_mail_outbox, "
                "managed_export_handoffs, managed_mail_content_revisions IN ACCESS EXCLUSIVE MODE"
            )
        )
    if any(
        bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})"))
        for table in (
            "managed_outbound_operations",
            "managed_export_operations",
            "managed_export_handoffs",
            "managed_mail_outbox",
            "managed_mail_content_revisions",
        )
    ):
        raise RuntimeError("Refusing to discard managed operation, export, or outbox history")
    op.drop_constraint("fk_mail_message_managed_outbound", "mail_messages", type_="foreignkey")
    op.drop_constraint("uq_mail_message_managed_outbound", "mail_messages", type_="unique")
    op.drop_constraint("ck_mail_message_managed_provenance", "mail_messages", type_="check")
    op.drop_constraint("ck_mail_message_managed_ownership", "mail_messages", type_="check")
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
    op.drop_column("mail_messages", "managed_outbound_operation_id")
    op.drop_table("managed_mail_content_revisions")
    op.drop_table("managed_mail_outbox")
    op.drop_table("managed_export_handoffs")
    op.drop_table("managed_export_operations")
    op.drop_table("managed_outbound_operations")
