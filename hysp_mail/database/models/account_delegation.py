from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base


class AccountDelegation(Base):
    """Grantor allows delegate to impersonate grantor for mail and group access."""

    __tablename__ = "account_delegations"
    __table_args__ = (UniqueConstraint("grantor_user_id", "delegate_user_id", name="uq_account_delegations_grantor_delegate"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    grantor_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    delegate_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
