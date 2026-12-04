from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base


class RuleExecutionLog(Base):
    __tablename__ = "rule_execution_logs"
    __table_args__ = (
        Index("ix_rule_execution_logs_mail_created", "mail_message_id", "created_at"),
        Index("ix_rule_execution_logs_owner_created", "owner_type", "owner_id", "created_at"),
        Index(
            "uq_rule_execution_logs_success_action",
            "mail_message_id",
            "rule_id",
            unique=True,
            postgresql_where=text("action_success IS TRUE"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    rule_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("email_rules.id", ondelete="SET NULL"), nullable=True, index=True)
    rule_name: Mapped[str] = mapped_column(String(200), nullable=False)
    owner_type: Mapped[str] = mapped_column(String(10), nullable=False)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    mail_message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("mail_messages.id", ondelete="CASCADE"), nullable=False, index=True)
    matched: Mapped[bool] = mapped_column(Boolean, nullable=False)
    action_executed: Mapped[str | None] = mapped_column(String(20), nullable=True)
    action_success: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    action_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_raw_response: Mapped[str | None] = mapped_column(Text, nullable=True)
    match_trace: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
