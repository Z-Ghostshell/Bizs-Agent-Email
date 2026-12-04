"""Resolve outbound From address and reply hint for personal and group mail threads."""

from __future__ import annotations

from sqlalchemy.orm import Session

from hysp_mail.database.models.mail_group import MailGroup, MailGroupAlias
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.protocol.addressing import normalize_mail_address as _normalize_addr


def _from_header(display_name: str | None, email: str) -> str:
    n = (display_name or "").strip()
    return f"{n} <{email}>" if n else email


def _personal_display_for_identity(db: Session, user: User, ident_norm: str) -> str | None:
    if ident_norm == _normalize_addr(user.email):
        return user.name.strip() or None
    row = db.query(UserEmailAlias).filter(UserEmailAlias.user_id == user.id, UserEmailAlias.email == ident_norm).first()
    if not row:
        return None
    return row.display_name.strip() if row.display_name else None


def _outbound_from_legacy(user: User, mail_from_override: str) -> str:
    override = mail_from_override.strip()
    if override:
        return override
    if user.name.strip():
        return f"{user.name.strip()} <{user.email}>"
    return user.email


def _outbound_from_named_identity(db: Session, user: User, identity_email: str) -> str:
    ident = _normalize_addr(identity_email)
    dname = _personal_display_for_identity(db, user, ident)
    return _from_header(dname, ident)


def identity_email_if_user_owned(db: Session, user: User, normalized: str) -> str | None:
    """Return normalized address if it is the user's primary or an owned alias; else None."""
    addr = _normalize_addr(normalized)
    if addr == _normalize_addr(user.email):
        return addr
    row = db.query(UserEmailAlias).filter(UserEmailAlias.user_id == user.id, UserEmailAlias.email == addr).first()
    if row:
        return addr
    return None


def identity_email_from_latest_inbound(db: Session, user: User, prior_desc: list[MailMessage]) -> str | None:
    """Return normalized mailbox address (primary or owned alias) from the latest inbound, or None."""
    for m in prior_desc:
        if m.direction != "inbound":
            continue
        addr = _normalize_addr(m.to_address)
        if addr == _normalize_addr(user.email):
            return addr
        row = db.query(UserEmailAlias).filter(UserEmailAlias.user_id == user.id, UserEmailAlias.email == addr).first()
        if row:
            return addr
        return None
    return None


def resolve_compose_from_header(db: Session, user: User, identity_email: str) -> str:
    """Build Resend ``From`` header when composing a new personal message from primary or alias."""
    ident = _normalize_addr(identity_email)
    return _outbound_from_named_identity(db, user, ident)


def resolve_outbound_from(
    db: Session,
    user: User,
    prior_desc: list[MailMessage],
    mail_from_override: str,
    *,
    thread_mailbox_normalized: str | None = None,
) -> tuple[str, str | None, str | None]:
    """Return (Resend From header, reply_from_address hint, reply_from_display_name hint).

    When the latest inbound delivers to the user's primary or an alias, use that identity
    for From (ignore MAIL_FROM override for the envelope).

    When there is no qualifying inbound (e.g. outbound-only thread), use ``thread_mailbox_normalized``
    if it matches primary or an owned alias (same identity as compose / ``email_threads.mailbox_id``).

    Otherwise fall back to MAIL_FROM / primary; reply hints are None.
    """
    ident = identity_email_from_latest_inbound(db, user, prior_desc)
    if ident is None and thread_mailbox_normalized is not None:
        ident = identity_email_if_user_owned(db, user, thread_mailbox_normalized)
    if ident:
        hdr = _outbound_from_named_identity(db, user, ident)
        dhint = _personal_display_for_identity(db, user, ident)
        return hdr, ident, dhint
    return _outbound_from_legacy(user, mail_from_override), None, None


def _group_display_for_identity(db: Session, group: MailGroup, ident_norm: str) -> str | None:
    if ident_norm == _normalize_addr(group.email):
        return group.name.strip() or None
    row = db.query(MailGroupAlias).filter(MailGroupAlias.group_id == group.id, MailGroupAlias.email == ident_norm).first()
    if not row:
        return None
    return row.display_name.strip() if row.display_name else None


def resolve_group_from_header(db: Session, group: MailGroup, identity_email: str) -> str:
    """Build Resend ``From`` for group mail from primary or alias address."""
    ident = _normalize_addr(identity_email)
    dname = _group_display_for_identity(db, group, ident)
    return _from_header(dname, ident)


def identity_email_if_group_owned(db: Session, group: MailGroup, normalized: str) -> str | None:
    """Return normalized address if it is the group's primary or an owned alias; else None."""
    addr = _normalize_addr(normalized)
    if addr == _normalize_addr(group.email):
        return addr
    row = db.query(MailGroupAlias).filter(MailGroupAlias.group_id == group.id, MailGroupAlias.email == addr).first()
    return addr if row else None


def identity_email_from_latest_inbound_group(
    db: Session,
    group: MailGroup,
    prior_desc: list[MailMessage],
) -> str | None:
    """Return normalized group identity from the latest inbound ``to_address``, or None."""
    for m in prior_desc:
        if m.direction != "inbound":
            continue
        addr = _normalize_addr(m.to_address)
        ident = identity_email_if_group_owned(db, group, addr)
        if ident:
            return ident
        return None
    return None


def resolve_group_outbound_from(
    db: Session,
    group: MailGroup,
    prior_desc: list[MailMessage],
) -> tuple[str, str | None, str | None]:
    """Return (Resend From header, reply_from_address hint email, reply_from_display_name hint).

    When the latest inbound delivers to the group's primary or an alias, use that identity.
    Otherwise use the group's primary email.
    """
    ident = identity_email_from_latest_inbound_group(db, group, prior_desc)
    if ident is None:
        ident = _normalize_addr(group.email)
    hdr = resolve_group_from_header(db, group, ident)
    dhint = _group_display_for_identity(db, group, ident)
    return hdr, ident, dhint
