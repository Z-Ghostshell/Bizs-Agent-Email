from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base

OPERATION_R2_BACKFILL = "r2_backfill"
OPERATION_PERSONAL_MAIL_ORPHANS = "personal_mail_orphans"
OPERATION_DELETED_MAIL_BLOB_PURGE = "deleted_mail_blob_purge"


class AdminOperationAudit(Base):
    __tablename__ = "admin_operation_audits"
    __table_args__ = (
        Index("ix_admin_operation_audits_created_at", "created_at"),
        Index("ix_admin_operation_audits_operation_created", "operation", "created_at"),
        Index("ix_admin_operation_audits_actor_created", "actor_user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    actor_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False)
    actor_email: Mapped[str] = mapped_column(String, nullable=False)
    operation: Mapped[str] = mapped_column(String, nullable=False)
    request_params: Mapped[dict] = mapped_column(JSON, nullable=False)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
