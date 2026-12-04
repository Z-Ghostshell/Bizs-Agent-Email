"""Validate new user email aliases before insert."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from hysp_mail.database.models.mail_group import MailGroup, MailGroupAlias
from hysp_mail.database.models.managed_mail import AddressRegistry
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.protocol.addressing import InvalidAddressError, canonicalize_address, domain_of

MAX_ALIASES_PER_USER = 100
MAX_ALIASES_PER_GROUP = 100

_DETAIL_TAKEN = "This email address is already in use."
_DETAIL_DOMAIN = "Alias must use the same domain as the account."
_DETAIL_GROUP_DOMAIN = "Alias must use the same domain as the group."
_DETAIL_PRIMARY = "This is already your primary email address."
_DETAIL_MAX = f"You can have at most {MAX_ALIASES_PER_USER} aliases."
_DETAIL_GROUP_PRIMARY = "This address is already the group's primary email."
_DETAIL_GROUP_MAX = f"A group can have at most {MAX_ALIASES_PER_GROUP} aliases."
_DETAIL_DISPLAY_NAME = "Display name contains invalid characters."
_MAX_DISPLAY_NAME_LEN = 120


def validate_display_name(raw: str | None) -> str | None:
    """Strip and validate optional sender display name for an alias; None if empty."""
    if raw is None:
        return None
    s = raw.strip()
    if not s:
        return None
    if len(s) > _MAX_DISPLAY_NAME_LEN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Display name must be at most {_MAX_DISPLAY_NAME_LEN} characters.",
        )
    for c in '\r\n<>"\x00':
        if c in s:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_DISPLAY_NAME)
    return s


def normalize_alias_email(raw: str) -> str:
    """Return lowercase full address for storage; raises HTTPException 400 if invalid."""
    s = raw.strip()
    if not s:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email is required.")
    try:
        return canonicalize_address(s)
    except InvalidAddressError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid email address.") from exc


def validate_new_alias_email(db: Session, user: User, raw_email: str) -> str:
    """Return normalized email or raise HTTPException."""
    domain = domain_of(user.email)
    normalized = normalize_alias_email(raw_email)

    if "@" in normalized:
        _, dom = normalized.rsplit("@", 1)
        if dom.lower() != domain:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_DOMAIN)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_DOMAIN)

    addr = normalized
    if addr == canonicalize_address(user.email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_PRIMARY)

    if db.query(User.id).filter(User.email == addr).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)
    if db.query(MailGroup.id).filter(MailGroup.email == addr).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)
    if db.query(UserEmailAlias.id).filter(UserEmailAlias.email == addr).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)
    if db.query(MailGroupAlias.id).filter(MailGroupAlias.email == addr).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)
    if db.get(AddressRegistry, addr):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)

    count = db.query(UserEmailAlias).filter(UserEmailAlias.user_id == user.id).count()
    if count >= MAX_ALIASES_PER_USER:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_MAX)

    return addr


def validate_new_group_alias_email(db: Session, group: MailGroup, raw_email: str) -> str:
    """Return normalized email or raise HTTPException."""
    domain = domain_of(group.email)
    normalized = normalize_alias_email(raw_email)

    if "@" in normalized:
        _, dom = normalized.rsplit("@", 1)
        if dom.lower() != domain:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_GROUP_DOMAIN)
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_GROUP_DOMAIN)

    addr = normalized
    if addr == canonicalize_address(group.email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_GROUP_PRIMARY)

    if db.query(User.id).filter(User.email == addr).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)
    if db.query(MailGroup.id).filter(MailGroup.email == addr).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)
    if db.query(UserEmailAlias.id).filter(UserEmailAlias.email == addr).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)
    if db.query(MailGroupAlias.id).filter(MailGroupAlias.email == addr).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)
    if db.get(AddressRegistry, addr):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DETAIL_TAKEN)

    count = db.query(MailGroupAlias).filter(MailGroupAlias.group_id == group.id).count()
    if count >= MAX_ALIASES_PER_GROUP:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_DETAIL_GROUP_MAX)

    return addr
