"""Control-plane models for Marketplace-managed mailboxes."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base

ADDRESS_CLAIM_PENDING = "pending"
ADDRESS_CLAIM_APPROVED = "approved"
ADDRESS_CLAIM_REJECTED = "rejected"
ADDRESS_CLAIM_CANCELLED = "cancelled"
ADDRESS_CLAIM_EXPIRED = "expired"
ADDRESS_CLAIM_STATES = {
    ADDRESS_CLAIM_PENDING,
    ADDRESS_CLAIM_APPROVED,
    ADDRESS_CLAIM_REJECTED,
    ADDRESS_CLAIM_CANCELLED,
    ADDRESS_CLAIM_EXPIRED,
}

ADDRESS_RESERVED = "reserved"
ADDRESS_ASSIGNED = "assigned"
ADDRESS_RECOVERY_HOLD = "recovery_hold"
ADDRESS_RETIRED = "retired"
ADDRESS_REGISTRY_STATES = {
    ADDRESS_RESERVED,
    ADDRESS_ASSIGNED,
    ADDRESS_RECOVERY_HOLD,
    ADDRESS_RETIRED,
}

OWNER_USER_PRIMARY = "user_primary"
OWNER_USER_ALIAS = "user_alias"
OWNER_GROUP_PRIMARY = "group_primary"
OWNER_GROUP_ALIAS = "group_alias"
OWNER_MANAGED_MAILBOX = "managed_mailbox"
LEGACY_OWNER_KINDS = {
    OWNER_USER_PRIMARY,
    OWNER_USER_ALIAS,
    OWNER_GROUP_PRIMARY,
    OWNER_GROUP_ALIAS,
}

RESOURCE_PROVISIONING = "provisioning"
RESOURCE_ACTIVE = "active"
RESOURCE_READ_ONLY = "read_only"
RESOURCE_PURGING = "purging"
RESOURCE_PURGED = "purged"
RESOURCE_RETIRED = "retired"
RESOURCE_STATES = {
    RESOURCE_PROVISIONING,
    RESOURCE_ACTIVE,
    RESOURCE_READ_ONLY,
    RESOURCE_PURGING,
    RESOURCE_PURGED,
    RESOURCE_RETIRED,
}

SUSPENSION_NONE = "none"
SUSPENSION_OUTBOUND = "outbound"
SUSPENSION_ALL = "all"
SUSPENSION_MODES = {SUSPENSION_NONE, SUSPENSION_OUTBOUND, SUSPENSION_ALL}

EPOCH_PROVISIONING = "provisioning"
EPOCH_ACTIVE = "active"
EPOCH_SEALED = "sealed"
EPOCH_PURGING = "purging"
EPOCH_PURGED = "purged"

COMMAND_PENDING = "pending"
COMMAND_COMPLETED = "completed"
COMMAND_FAILED = "failed"


class PlatformServiceIdentity(Base):
    """Hash-only machine principal for the managed-mail control plane."""

    __tablename__ = "platform_service_identities"
    __table_args__ = (
        CheckConstraint("allowed_domain = lower(allowed_domain)", name="ck_platform_identity_domain_lower"),
        CheckConstraint("revision >= 1", name="ck_platform_identity_revision_positive"),
        Index("ix_platform_identity_active", "is_active", "revoked_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    credential_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    credential_prefix: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]", nullable=False)
    allowed_domain: Mapped[str] = mapped_column(String(255), nullable=False)
    environment: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_prefix: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AddressClaim(Base):
    """A policy-review request; occupancy lives in :class:`AddressRegistry`."""

    __tablename__ = "address_claims"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','approved','rejected','cancelled','expired')",
            name="ck_address_claim_status",
        ),
        Index("ix_address_claim_address_created", "normalized_address", "created_at"),
        Index("ix_address_claim_identity_org", "service_identity_id", "organization_ref"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    service_identity_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("platform_service_identities.id"),
        nullable=False,
        index=True,
    )
    normalized_address: Mapped[str] = mapped_column(String(320), nullable=False)
    local_part: Mapped[str] = mapped_column(String(64), nullable=False)
    domain: Mapped[str] = mapped_column(String(255), nullable=False)
    organization_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    beneficiary_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    review_class: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AddressClaimReview(Base):
    """Append-only review/state-transition evidence for an address claim."""

    __tablename__ = "address_claim_reviews"
    __table_args__ = (Index("ix_address_claim_review_claim_created", "claim_id", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    claim_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("address_claims.id"), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AddressRegistry(Base):
    """Serialization point and current occupancy for every canonical address."""

    __tablename__ = "address_registry"
    __table_args__ = (
        CheckConstraint("normalized_address = lower(normalized_address)", name="ck_address_registry_lower"),
        CheckConstraint(
            "state IN ('reserved','assigned','recovery_hold','retired')",
            name="ck_address_registry_state",
        ),
        Index("ix_address_registry_owner", "owner_kind", "owner_ref"),
        Index("ix_address_registry_reservation_expiry", "state", "reservation_expires_at"),
    )

    normalized_address: Mapped[str] = mapped_column(String(320), primary_key=True)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    address_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    owner_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    owner_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    service_identity_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("platform_service_identities.id"),
        nullable=True,
        index=True,
    )
    organization_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    beneficiary_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    claim_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("address_claims.id"), nullable=True, index=True)
    managed_resource_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    policy_version: Mapped[str] = mapped_column(String(64), nullable=False)
    reservation_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recovery_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ManagedMailResource(Base):
    """Provider-owned lifecycle projection for a Marketplace mailbox."""

    __tablename__ = "managed_mail_resources"
    __table_args__ = (
        UniqueConstraint("service_identity_id", "platform_resource_ref", name="uq_managed_resource_identity_ref"),
        CheckConstraint(
            "lifecycle_state IN ('provisioning','active','read_only','purging','purged','retired')",
            name="ck_managed_resource_state",
        ),
        CheckConstraint(
            "safety_suspension_mode IN ('none','outbound','all')",
            name="ck_managed_resource_safety_suspension",
        ),
        Index("ix_managed_resource_identity_org", "service_identity_id", "organization_ref"),
        CheckConstraint("sso_revocation_version >= 1", name="ck_managed_mail_sso_revocation_version"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    service_identity_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("platform_service_identities.id"),
        nullable=False,
        index=True,
    )
    platform_resource_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_address: Mapped[str] = mapped_column(
        String(320),
        ForeignKey("address_registry.normalized_address"),
        unique=True,
        nullable=False,
    )
    provisioning_claim_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("address_claims.id"),
        unique=True,
        nullable=False,
    )
    organization_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    beneficiary_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    lifecycle_state: Mapped[str] = mapped_column(String(24), nullable=False)
    safety_suspension_mode: Mapped[str] = mapped_column(String(16), default=SUSPENSION_NONE, server_default=SUSPENSION_NONE, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    sso_revocation_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    current_epoch_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    applied_entitlement_revision: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    term_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_access_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recovery_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purging_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class ManagedMailEpoch(Base):
    """Minimal immutable ownership boundary; content binding lands in Stage 2."""

    __tablename__ = "managed_mail_epochs"
    __table_args__ = (
        UniqueConstraint("resource_id", "epoch_number", name="uq_managed_mail_epoch_number"),
        UniqueConstraint("resource_id", "id", name="uq_managed_mail_epoch_resource_id"),
        CheckConstraint(
            "state IN ('provisioning','active','sealed','purging','purged')",
            name="ck_managed_mail_epoch_state",
        ),
        Index("ix_managed_mail_epoch_resource_state", "resource_id", "state"),
        Index(
            "uq_managed_mail_active_epoch",
            "resource_id",
            unique=True,
            postgresql_where=text("state IN ('provisioning', 'active')"),
            sqlite_where=text("state IN ('provisioning', 'active')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    resource_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("managed_mail_resources.id"), nullable=False, index=True)
    epoch_number: Mapped[int] = mapped_column(Integer, nullable=False)
    beneficiary_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content_purge_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    storage_targets_initialized: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    physical_targets_initialized: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    last_purge_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ManagedMailEpochStorageTarget(Base):
    """Durable storage location to relist even when an epoch has no receipts."""

    __tablename__ = "managed_mail_epoch_storage_targets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_epoch_target_resource_epoch",
        ),
        CheckConstraint("storage_backend IN ('r2','azure_blob')", name="ck_managed_epoch_target_backend"),
        CheckConstraint("bucket != ''", name="ck_managed_epoch_target_bucket"),
    )

    resource_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    epoch_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    storage_backend: Mapped[str] = mapped_column(String(32), primary_key=True)
    bucket: Mapped[str] = mapped_column(String(255), primary_key=True)


class ManagedMailEpochPhysicalTarget(Base):
    """Account-qualified epoch inventory, including an epoch that received no mail."""

    __tablename__ = "managed_mail_epoch_physical_targets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_physical_target_resource_epoch",
        ),
        CheckConstraint("storage_backend IN ('r2','azure_blob')", name="ck_managed_physical_target_backend"),
        CheckConstraint("physical_account != '' AND bucket != ''", name="ck_managed_physical_target_nonempty"),
    )

    resource_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    epoch_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    storage_backend: Mapped[str] = mapped_column(String(32), primary_key=True)
    physical_account: Mapped[str] = mapped_column(String(255), primary_key=True)
    bucket: Mapped[str] = mapped_column(String(255), primary_key=True)


class ManagedMailInboundReceipt(Base):
    """Durable, exact inbound object inventory captured before the raw EML is stored."""

    __tablename__ = "managed_mail_inbound_receipts"
    __table_args__ = (
        UniqueConstraint("resource_id", "epoch_id", "id", name="uq_managed_mail_receipt_resource_epoch_id"),
        CheckConstraint("normalized_address = lower(normalized_address)", name="ck_managed_mail_receipt_address_lower"),
        CheckConstraint("registry_revision >= 1", name="ck_managed_mail_receipt_registry_revision"),
        CheckConstraint("status IN ('pending','indexed','purging')", name="ck_managed_mail_receipt_status"),
        CheckConstraint("status != 'indexed' OR indexed_at IS NOT NULL", name="ck_managed_mail_receipt_indexed_at"),
        CheckConstraint("status != 'pending' OR indexed_at IS NULL", name="ck_managed_mail_receipt_pending_at"),
        CheckConstraint("write_state IN ('legacy_unknown','unadmitted','writing','stored')", name="ck_managed_mail_receipt_write_state"),
        CheckConstraint("write_state != 'unadmitted' OR write_admitted_at IS NULL", name="ck_managed_mail_receipt_unadmitted"),
        CheckConstraint("write_state != 'stored' OR write_completed_at IS NOT NULL", name="ck_managed_mail_receipt_completed"),
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_mail_receipt_resource_epoch",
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
            name="fk_managed_receipt_physical_target",
        ),
        Index("ix_managed_mail_receipt_epoch_status", "resource_id", "epoch_id", "status"),
        Index("ix_managed_mail_receipt_pending_expiry", "status", "expires_at"),
        Index("ix_managed_mail_receipt_epoch_write_state", "resource_id", "epoch_id", "write_state"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    resource_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    epoch_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    normalized_address: Mapped[str] = mapped_column(String(320), nullable=False)
    registry_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_backend: Mapped[str] = mapped_column(String(32), nullable=False)
    # NULL is historical/unknown; never resolve against current credentials.
    physical_account: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bucket: Mapped[str] = mapped_column(String(255), nullable=False)
    object_key: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", server_default="pending", nullable=False)
    # Historical receipts may already have an in-flight provider PUT; never
    # interpret their state as unadmitted from today's Worker configuration.
    write_state: Mapped[str] = mapped_column(String(24), default="unadmitted", server_default="legacy_unknown", nullable=False)
    write_admitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    write_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ManagedMailPurgeWatermark(Base):
    """Content-free epoch purge record, retained to prevent backfill after deletion."""

    __tablename__ = "managed_mail_purge_watermarks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_mail_purge_watermark_resource_epoch",
        ),
        CheckConstraint(
            "receipt_count >= 0 AND message_count >= 0 AND thread_count >= 0 AND object_count >= 0",
            name="ck_managed_mail_purge_watermark_counts",
        ),
    )

    resource_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    epoch_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    purged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    physical_accounts_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    receipt_count: Mapped[int] = mapped_column(Integer, nullable=False)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False)
    thread_count: Mapped[int] = mapped_column(Integer, nullable=False)
    object_count: Mapped[int] = mapped_column(Integer, nullable=False)


class ManagedMailCommand(Base):
    """Immutable operation identity and replay response for control-plane commands."""

    __tablename__ = "managed_mail_commands"
    __table_args__ = (
        CheckConstraint("status IN ('pending','completed','failed')", name="ck_managed_mail_command_status"),
        CheckConstraint(
            "(status = 'pending' AND response_status IS NULL AND response_json IS NULL AND completed_at IS NULL) "
            "OR (status IN ('completed','failed') AND response_status IS NOT NULL "
            "AND response_json IS NOT NULL AND completed_at IS NOT NULL)",
            name="ck_managed_mail_command_result",
        ),
        CheckConstraint("epoch_id IS NULL OR command_kind = 'message.mark'", name="ck_managed_command_epoch_kind"),
        ForeignKeyConstraint(
            ["resource_id", "epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_managed_mark_resource_epoch",
        ),
        Index("ix_managed_mail_command_identity_created", "service_identity_id", "created_at"),
        Index("ix_managed_mail_command_resource", "resource_id", "created_at"),
        Index("ix_managed_mark_epoch", "command_kind", "resource_id", "epoch_id"),
    )

    service_identity_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("platform_service_identities.id"),
        primary_key=True,
    )
    operation_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    command_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    target_ref: Mapped[str] = mapped_column(String(320), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applied_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resource_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("managed_mail_resources.id"), nullable=True)
    epoch_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    claim_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("address_claims.id"), nullable=True)
    actor_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default=COMMAND_PENDING, server_default=COMMAND_PENDING, nullable=False)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
