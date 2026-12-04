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
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base

OUTBOUND_SOURCE_SMART_RULE = "smart_rule"
OUTBOUND_SOURCE_AGENT = "agent"


class MailMessage(Base):
    __tablename__ = "mail_messages"
    __table_args__ = (
        CheckConstraint(
            "(is_managed AND managed_resource_id IS NOT NULL AND managed_epoch_id IS NOT NULL "
            "AND user_id IS NULL AND group_id IS NULL AND mailbox_id IS NULL AND sender_user_id IS NULL) "
            "OR (NOT is_managed AND managed_resource_id IS NULL AND managed_epoch_id IS NULL "
            "AND managed_receipt_id IS NULL AND managed_outbound_operation_id IS NULL)",
            name="ck_mail_message_managed_ownership",
        ),
        CheckConstraint(
            "NOT is_managed OR (direction = 'inbound' AND managed_receipt_id IS NOT NULL "
            "AND managed_outbound_operation_id IS NULL) OR (direction = 'outbound' AND managed_receipt_id IS NULL "
            "AND managed_outbound_operation_id IS NOT NULL)",
            name="ck_mail_message_managed_provenance",
        ),
        ForeignKeyConstraint(
            ["thread_id", "is_managed"],
            ["email_threads.id", "email_threads.is_managed"],
            name="fk_mail_message_thread_managed",
        ),
        ForeignKeyConstraint(
            ["thread_id", "managed_resource_id", "managed_epoch_id"],
            ["email_threads.id", "email_threads.managed_resource_id", "email_threads.managed_epoch_id"],
            name="fk_mail_message_thread_resource_epoch",
        ),
        ForeignKeyConstraint(
            ["managed_resource_id", "managed_epoch_id", "managed_receipt_id"],
            ["managed_mail_inbound_receipts.resource_id", "managed_mail_inbound_receipts.epoch_id", "managed_mail_inbound_receipts.id"],
            name="fk_mail_message_managed_receipt",
        ),
        ForeignKeyConstraint(
            ["managed_resource_id", "managed_epoch_id", "managed_outbound_operation_id"],
            ["managed_outbound_operations.resource_id", "managed_outbound_operations.epoch_id", "managed_outbound_operations.operation_id"],
            name="fk_mail_message_managed_outbound",
        ),
        ForeignKeyConstraint(
            ["managed_resource_id", "managed_epoch_id"],
            ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"],
            name="fk_mail_message_resource_epoch",
        ),
        UniqueConstraint("managed_receipt_id", name="uq_mail_message_managed_receipt_id"),
        UniqueConstraint("managed_outbound_operation_id", name="uq_mail_message_managed_outbound"),
        Index("ix_mail_message_managed_epoch_occurred", "managed_resource_id", "managed_epoch_id", "occurred_at"),
        Index(
            "uq_mail_message_user_message_id",
            "user_id",
            "message_id",
            unique=True,
            postgresql_where="message_id IS NOT NULL",
        ),
        Index(
            "uq_mail_message_group_message_id",
            "group_id",
            "message_id",
            unique=True,
            postgresql_where="group_id IS NOT NULL AND message_id IS NOT NULL",
        ),
        Index(
            "ix_mail_msg_unread_personal",
            "user_id",
            "mailbox_id",
            postgresql_where="direction = 'inbound' AND inbox_status = 'unread' AND group_id IS NULL",
        ),
        Index(
            "ix_mail_msg_unread_group",
            "group_id",
            postgresql_where="direction = 'inbound' AND inbox_status = 'unread' AND group_id IS NOT NULL",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    thread_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("email_threads.id"), nullable=False, index=True)
    is_managed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    managed_resource_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    managed_epoch_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    managed_receipt_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    managed_outbound_operation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Legacy messages use user_id or group_id; managed messages use the resource/epoch pair.
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True, index=True)
    group_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mail_groups.id"), nullable=True, index=True)
    # Personal mail: same as thread.mailbox_id when set (None for group messages)
    mailbox_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mailboxes.id"), nullable=True, index=True)
    # For outbound messages sent as a group, record who actually sent it
    sender_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)

    direction: Mapped[str] = mapped_column(String, nullable=False)
    from_address: Mapped[str] = mapped_column(String, nullable=False)
    # SMTP MAIL FROM (inbound only); distinct from MIME From in from_address
    envelope_from: Mapped[str | None] = mapped_column(String, nullable=True)
    to_address: Mapped[str] = mapped_column(String, nullable=False)
    subject: Mapped[str | None] = mapped_column(String, nullable=True)
    message_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    in_reply_to: Mapped[str | None] = mapped_column(String, nullable=True)
    references_header: Mapped[str | None] = mapped_column(Text, nullable=True)
    text_body: Mapped[str] = mapped_column(Text, default="", nullable=False)
    html_body: Mapped[str | None] = mapped_column(Text, nullable=True)

    r2_object_key: Mapped[str | None] = mapped_column(String, nullable=True)
    r2_bucket: Mapped[str | None] = mapped_column(String, nullable=True)
    raw_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    has_attachments: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    attachment_meta: Mapped[list | None] = mapped_column(JSON, nullable=True)

    resend_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Ext inbox (bizs-compatible): inbound status/spam; outbound delivery/sent_by
    inbox_status: Mapped[str] = mapped_column(String, default="unread", server_default="unread", nullable=False)
    is_spam: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false", nullable=False)
    spam_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    delivery_status: Mapped[str | None] = mapped_column(String, nullable=True)
    sent_by: Mapped[str | None] = mapped_column(String, nullable=True)
    # Outbound only: smart_rule | agent (NULL = Web UI compose/reply)
    outbound_source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    outbound_source_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Set on personal inbound messages after a successful forward to the user's private address
    forwarded_to: Mapped[str | None] = mapped_column(String, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
