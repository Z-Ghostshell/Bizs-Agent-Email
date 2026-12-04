from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base


class EmailRule(Base):
    __tablename__ = "email_rules"
    __table_args__ = (
        CheckConstraint(
            "(user_id IS NOT NULL AND group_id IS NULL) OR (user_id IS NULL AND group_id IS NOT NULL)",
            name="ck_email_rules_owner_xor",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)
    group_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mail_groups.id", ondelete="CASCADE"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(String(20), nullable=False, server_default="nop")
    forward_to: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reply_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    sendto_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ocr_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    vision_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    image_classify_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    body_context_chars: Mapped[int] = mapped_column(Integer, nullable=False, server_default="200000")
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    stop_on_match: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
