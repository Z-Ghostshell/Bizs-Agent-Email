from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base

SCOPE_EMAIL_READ = "email:read"
SCOPE_EMAIL_WRITE = "email:write"
DEFAULT_EMAIL_SCOPES = [SCOPE_EMAIL_READ, SCOPE_EMAIL_WRITE]
SOURCE_PROVISION = "provision"
SOURCE_MANUAL = "manual"
MANUAL_EMAIL_SCOPES = [SCOPE_EMAIL_READ]
MAX_MANUAL_API_KEYS = 10


class UserApiKey(Base):
    __tablename__ = "user_api_keys"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String, unique=True, nullable=False, index=True)
    key_prefix: Mapped[str] = mapped_column(String, nullable=False)
    key_secret: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str] = mapped_column(String, default="Default", server_default="Default", nullable=False)
    scopes: Mapped[list] = mapped_column(JSON, default=list, server_default="[]", nullable=False)
    source: Mapped[str] = mapped_column(String, default=SOURCE_PROVISION, server_default=SOURCE_PROVISION, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped[User] = relationship("User", back_populates="api_keys")  # noqa: F821
