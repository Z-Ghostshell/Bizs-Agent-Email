"""Epoch-bound durable operations for managed mail; no customer routes use these yet."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base


class ManagedOutboundOperation(Base):
    """The one encrypted canonical archive and provider-attempt identity for a send."""

    __tablename__ = "managed_outbound_operations"
    __table_args__ = (
        UniqueConstraint("resource_id", "epoch_id", "operation_id", name="uq_managed_outbound_epoch_operation"),
        UniqueConstraint("service_identity_id", "resource_id", "epoch_id", "operation_id", name="uq_managed_outbound_identity_epoch"),
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_outbound_resource_epoch",
        ),
        CheckConstraint(
            "status IN ('prepared','dispatching','accepted','rejected','review_required','cancelled')",
            name="ck_managed_outbound_status",
        ),
        CheckConstraint("kind IN ('send','reply')", name="ck_managed_outbound_kind"),
        CheckConstraint("attempt >= 0 AND recipient_units = 1", name="ck_managed_outbound_attempt_units"),
        CheckConstraint(
            "(claim_token IS NULL AND claim_expires_at IS NULL) OR (claim_token IS NOT NULL AND claim_expires_at IS NOT NULL)",
            name="ck_managed_outbound_claim",
        ),
        CheckConstraint(
            "(content_purged_at IS NOT NULL AND status IN ('accepted','rejected','review_required','cancelled') "
            "AND ciphertext IS NULL AND wrapped_dek IS NULL AND nonce IS NULL) OR "
            "(content_purged_at IS NULL AND ciphertext IS NOT NULL "
            "AND wrapped_dek IS NOT NULL AND nonce IS NOT NULL)",
            name="ck_managed_outbound_ciphertext",
        ),
        Index("ix_managed_outbound_epoch_state", "resource_id", "epoch_id", "status"),
        Index("ix_managed_outbound_claim", "status", "claim_expires_at"),
    )

    service_identity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("platform_service_identities.id"), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    resource_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    epoch_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    client_intent_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    provider_idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    provider_window_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recipient_units: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    encryption_version: Mapped[str] = mapped_column(String(32), nullable=False)
    key_version: Mapped[str] = mapped_column(String(128), nullable=False)
    nonce: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    wrapped_dek: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ManagedExportOperation(Base):
    """Encrypted artifact and account-qualified PUT intent; never stores plaintext EML."""

    __tablename__ = "managed_export_operations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_export_resource_epoch",
        ),
        ForeignKeyConstraint(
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
        CheckConstraint("status IN ('queued','processing','ready','failed','expired')", name="ck_managed_export_status"),
        CheckConstraint("write_state IN ('unadmitted','writing','stored')", name="ck_managed_export_write_state"),
        CheckConstraint("attempt >= 0 AND content_revision >= 1 AND byte_limit > 0", name="ck_managed_export_limits"),
        CheckConstraint(
            "(claim_token IS NULL AND claim_expires_at IS NULL) OR (claim_token IS NOT NULL AND claim_expires_at IS NOT NULL)",
            name="ck_managed_export_claim",
        ),
        CheckConstraint(
            "(storage_backend IS NULL AND physical_account IS NULL AND bucket IS NULL AND object_key IS NULL) OR "
            "(storage_backend IS NOT NULL AND physical_account IS NOT NULL AND bucket IS NOT NULL AND object_key IS NOT NULL)",
            name="ck_managed_export_target",
        ),
        CheckConstraint("status != 'ready' OR (write_state = 'stored' AND object_key IS NOT NULL)", name="ck_managed_export_ready"),
        CheckConstraint(
            "status != 'expired' OR (wrapped_dek IS NULL AND recipient_wrapped_dek IS NULL AND write_state != 'writing')",
            name="ck_managed_export_expired_key",
        ),
        Index("ix_managed_export_epoch_state", "resource_id", "epoch_id", "status"),
        Index("ix_managed_export_claim", "status", "claim_expires_at"),
        Index(
            "uq_managed_export_active_epoch",
            "resource_id",
            "epoch_id",
            unique=True,
            postgresql_where=text("status IN ('queued','processing')"),
            sqlite_where=text("status IN ('queued','processing')"),
        ),
    )

    service_identity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("platform_service_identities.id"), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    resource_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    epoch_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    client_intent_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    caller_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient_key_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    content_revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    byte_limit: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    storage_backend: Mapped[str | None] = mapped_column(String(32), nullable=True)
    physical_account: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bucket: Mapped[str | None] = mapped_column(String(255), nullable=True)
    object_key: Mapped[str | None] = mapped_column(String, unique=True, nullable=True)
    write_state: Mapped[str] = mapped_column(String(16), default="unadmitted", server_default="unadmitted", nullable=False)
    wrapped_dek: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    recipient_wrapped_dek: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    encryption_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    key_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    byte_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ManagedExportHandoff(Base):
    """One-use bearer proof: only its digest survives storage."""

    __tablename__ = "managed_export_handoffs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["service_identity_id", "export_operation_id"],
            ["managed_export_operations.service_identity_id", "managed_export_operations.operation_id"],
            name="fk_managed_handoff_export",
        ),
        CheckConstraint("consumed_at IS NULL OR consumed_at <= expires_at", name="ck_managed_handoff_consumed"),
        Index("ix_managed_handoff_export", "service_identity_id", "export_operation_id"),
    )

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    service_identity_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    export_operation_id: Mapped[str] = mapped_column(String(255), nullable=False)
    caller_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ManagedMailOutbox(Base):
    """Only versioned, allowlisted content-free facts belong in this outbox."""

    __tablename__ = "managed_mail_outbox"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_outbox_resource_epoch",
        ),
        CheckConstraint("attempt >= 0", name="ck_managed_outbox_attempt"),
        CheckConstraint(
            "(claim_token IS NULL AND claim_expires_at IS NULL) OR (claim_token IS NOT NULL AND claim_expires_at IS NOT NULL)",
            name="ck_managed_outbox_claim",
        ),
        Index("ix_managed_outbox_pending", "published_at", "claim_expires_at", "id"),
        Index("ix_managed_outbox_resource", "resource_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    event_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("managed_mail_resources.id"), nullable=True)
    epoch_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    operation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    claim_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claim_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ManagedMailContentRevision(Base):
    """A monotonic epoch snapshot marker for export cache invalidation."""

    __tablename__ = "managed_mail_content_revisions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_content_revision_epoch",
        ),
        CheckConstraint("revision >= 1", name="ck_managed_content_revision_positive"),
    )

    resource_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    epoch_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, default=1, server_default="1", nullable=False)
