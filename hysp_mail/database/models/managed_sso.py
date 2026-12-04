"""Independent, hash-only managed SSO credentials (never legacy login tokens)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base


class ManagedMailSSOExchange(Base):
    __tablename__ = "managed_mail_sso_exchanges"
    __table_args__ = (
        ForeignKeyConstraint(["resource_id", "epoch_id"], ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"]),
        CheckConstraint("revocation_version >= 1 AND identity_revision >= 1", name="ck_managed_sso_exchange_versions"),
        Index("ix_managed_sso_exchange_epoch", "resource_id", "epoch_id"),
        Index("ix_managed_sso_exchange_expiry", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    service_identity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("platform_service_identities.id"), nullable=False)
    issuer: Mapped[str] = mapped_column(String(120), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    resource_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    epoch_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    audience: Mapped[str] = mapped_column(String(255), nullable=False)
    return_path: Mapped[str] = mapped_column(String(255), nullable=False)
    revocation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    identity_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    redemption_proof_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class ManagedMailWebSession(Base):
    __tablename__ = "managed_mail_web_sessions"
    __table_args__ = (
        ForeignKeyConstraint(["resource_id", "epoch_id"], ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"]),
        CheckConstraint("surface = 'managed_webmail'", name="ck_managed_web_session_surface"),
        CheckConstraint("revocation_version >= 1 AND identity_revision >= 1", name="ck_managed_web_session_versions"),
        Index("ix_managed_web_session_epoch", "resource_id", "epoch_id"),
        Index("ix_managed_web_session_expiry", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    service_identity_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("platform_service_identities.id"), nullable=False)
    issuer: Mapped[str] = mapped_column(String(120), nullable=False)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    resource_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    epoch_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    audience: Mapped[str] = mapped_column(String(255), nullable=False)
    surface: Mapped[str] = mapped_column(String(32), nullable=False)
    revocation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    identity_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
