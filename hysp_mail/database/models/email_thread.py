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
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base


class EmailThread(Base):
    __tablename__ = "email_threads"
    __table_args__ = (
        UniqueConstraint("id", "is_managed", name="uq_email_thread_id_managed"),
        UniqueConstraint("id", "managed_resource_id", "managed_epoch_id", name="uq_email_thread_id_resource_epoch"),
        CheckConstraint(
            "(is_managed AND managed_resource_id IS NOT NULL AND managed_epoch_id IS NOT NULL "
            "AND user_id IS NULL AND group_id IS NULL AND mailbox_id IS NULL) "
            "OR (NOT is_managed AND managed_resource_id IS NULL AND managed_epoch_id IS NULL)",
            name="ck_email_thread_managed_ownership",
        ),
        ForeignKeyConstraint(
            ["managed_resource_id", "managed_epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_email_thread_resource_epoch",
        ),
        Index("ix_email_thread_managed_epoch_activity", "managed_resource_id", "managed_epoch_id", "last_activity_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    is_managed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    managed_resource_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    managed_epoch_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # One of user_id or group_id must be set (personal vs group thread)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True, index=True)
    group_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mail_groups.id"), nullable=True, index=True)
    # Personal threads: logical inbox via mailbox_id → mailboxes.current_user_id (None for group threads)
    mailbox_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mailboxes.id"), nullable=True, index=True)
    subject: Mapped[str] = mapped_column(String, nullable=False)
    participants: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    message_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String, default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
