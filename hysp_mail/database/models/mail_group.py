from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from hysp_mail.database.connection import Base

GROUP_ROLE_OWNER = "owner"
GROUP_ROLE_MANAGER = "manager"
GROUP_ROLE_MEMBER = "member"
GROUP_ROLE_VIEWER = "viewer"

# Roles that can view group mail
VIEWABLE_ROLES = {GROUP_ROLE_OWNER, GROUP_ROLE_MANAGER, GROUP_ROLE_MEMBER, GROUP_ROLE_VIEWER}
# Roles that can reply to group mail
REPLY_ROLES = {GROUP_ROLE_OWNER, GROUP_ROLE_MANAGER, GROUP_ROLE_MEMBER}
# Roles that can send new mail as the group
SEND_AS_ROLES = {GROUP_ROLE_OWNER, GROUP_ROLE_MANAGER}
# Roles that can manage group members
MANAGE_ROLES = {GROUP_ROLE_OWNER, GROUP_ROLE_MANAGER}


class MailGroup(Base):
    __tablename__ = "mail_groups"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class MailGroupMember(Base):
    __tablename__ = "mail_group_members"
    __table_args__ = (UniqueConstraint("group_id", "user_id", name="uq_mail_group_members_group_user"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    group_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("mail_groups.id"), nullable=False, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MailGroupAlias(Base):
    __tablename__ = "mail_group_aliases"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True)
    group_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("mail_groups.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    email: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
