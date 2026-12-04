from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base

OPERATION_VERIFICATION = "verification"
OPERATION_AUTO_FORWARD = "auto_forward"

TRIGGER_SET_FORWARDING = "set_forwarding"
TRIGGER_RESEND_VERIFICATION = "resend_verification"
TRIGGER_INBOUND_PERSONAL = "inbound_personal"
TRIGGER_INBOUND_GROUP_MEMBER = "inbound_group_member"


class SystemOutboundOperationLog(Base):
    __tablename__ = "system_outbound_operation_logs"
    __table_args__ = (
        Index("ix_system_outbound_operation_logs_created_at", "created_at"),
        Index("ix_system_outbound_operation_logs_operation_created", "operation", "created_at"),
        Index("ix_system_outbound_operation_logs_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    operation: Mapped[str] = mapped_column(String, nullable=False)
    trigger: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=True)
    user_email: Mapped[str] = mapped_column(String, nullable=False)
    group_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mail_groups.id"), nullable=True)
    group_email: Mapped[str | None] = mapped_column(String, nullable=True)
    destination_email: Mapped[str] = mapped_column(String, nullable=False)
    inbound_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    subject: Mapped[str | None] = mapped_column(String, nullable=True)
    send_success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    storage_success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    resend_id: Mapped[str | None] = mapped_column(String, nullable=True)
    message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    r2_bucket: Mapped[str | None] = mapped_column(String, nullable=True)
    r2_object_key: Mapped[str | None] = mapped_column(String, nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
