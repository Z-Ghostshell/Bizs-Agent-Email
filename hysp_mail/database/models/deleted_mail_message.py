from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base

DELETION_SOURCE_USER_THREAD = "user_thread"
DELETION_SOURCE_GROUP_THREAD = "group_thread"
DELETION_SOURCE_ORPHAN_PRUNE = "orphan_prune"


class DeletedMailMessage(Base):
    __tablename__ = "deleted_mail_messages"
    __table_args__ = (
        Index("ix_deleted_mail_messages_purge_pending", "blob_purged_at", "occurred_at"),
        Index("ix_deleted_mail_messages_mailbox_occurred", "mailbox_normalized_address", "occurred_at"),
        Index("ix_deleted_mail_messages_user_occurred", "user_id", "occurred_at"),
        Index("ix_deleted_mail_messages_group_occurred", "group_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    deleted_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    deletion_source: Mapped[str] = mapped_column(String, nullable=False)
    original_message_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    thread_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    group_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mailbox_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mailbox_normalized_address: Mapped[str | None] = mapped_column(String, nullable=True)
    direction: Mapped[str] = mapped_column(String, nullable=False)
    message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    from_address: Mapped[str] = mapped_column(String, nullable=False)
    to_address: Mapped[str] = mapped_column(String, nullable=False)
    subject: Mapped[str | None] = mapped_column(String, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    r2_bucket: Mapped[str | None] = mapped_column(String, nullable=True)
    r2_object_key: Mapped[str | None] = mapped_column(String, nullable=True)
    raw_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    blob_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    blob_purge_error: Mapped[str | None] = mapped_column(String, nullable=True)
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    restoration_source: Mapped[str | None] = mapped_column(String, nullable=True)
