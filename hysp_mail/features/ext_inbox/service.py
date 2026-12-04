"""Bizs-app compatible inbox operations over hysp-mail personal mailboxes."""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import OUTBOUND_SOURCE_AGENT, MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.mailing.attachments import OutboundAttachment, attachment_meta_for
from hysp_mail.features.mailing.identity import resolve_compose_from_header
from hysp_mail.features.mailing.send import OutboundEmail, deliver_and_archive
from hysp_mail.features.threads.visibility import (
    assert_legacy_message,
    assert_legacy_thread,
    legacy_message_filter,
    visible_personal_threads_query,
)
from hysp_mail.protocol.addressing import normalize_mail_address as _normalize_addr
from hysp_mail.protocol.addressing import normalize_recipient_header
from hysp_mail.protocol.parse import ExtractedAttachment, extract_attachment_from_eml
from hysp_mail.storage.object_store import fetch_eml
from hysp_mail.utils.snowflake import generate_snowflake_id

logger = logging.getLogger(__name__)

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100


def _email_handle_from_address(addr: str) -> str | None:
    at = addr.rfind("@")
    if at <= 0:
        return None
    return addr[:at].lower()


def _resolve_from_address(db: Session, user: User, from_handle: str | None) -> tuple[str, str]:
    """Return (normalized_address, from_header) for outbound send."""
    if from_handle:
        domain = user.email.split("@", 1)[-1].lower()
        norm = _normalize_addr(f"{from_handle}@{domain}")
        alias = db.query(UserEmailAlias).filter(UserEmailAlias.user_id == user.id, UserEmailAlias.email == norm).first()
        if norm != _normalize_addr(user.email) and alias is None:
            raise ValueError(f"Unknown from_handle: {from_handle}")
        return norm, resolve_compose_from_header(db, user, norm)
    norm = _normalize_addr(user.email)
    return norm, resolve_compose_from_header(db, user, norm)


def _inbound_query(db: Session, user: User):
    return db.query(MailMessage).filter(
        MailMessage.user_id == user.id,
        MailMessage.direction == "inbound",
        *legacy_message_filter(),
    )


def list_inbound(
    db: Session,
    user: User,
    *,
    status: str | None = None,
    email_handle: str | None = None,
    include_spam: bool = False,
    offset: int = 0,
    limit: int = DEFAULT_PAGE_SIZE,
) -> list[MailMessage]:
    q = _inbound_query(db, user)
    if status:
        q = q.filter(MailMessage.inbox_status == status)
    if email_handle:
        domain = user.email.split("@", 1)[-1].lower()
        target = _normalize_addr(f"{email_handle}@{domain}")
        q = q.filter(MailMessage.to_address == target)
    if not include_spam:
        q = q.filter(MailMessage.is_spam.is_(False))
    return q.order_by(MailMessage.occurred_at.desc()).offset(offset).limit(min(limit, MAX_PAGE_SIZE)).all()


def get_inbound(db: Session, user: User, email_id: int) -> MailMessage | None:
    return _inbound_query(db, user).filter(MailMessage.id == email_id).first()


def get_inbound_attachment(db: Session, user: User, email_id: int, attachment_index: int) -> ExtractedAttachment:
    """Fetch attachment bytes from the stored .eml for an inbound message."""
    msg = get_inbound(db, user, email_id)
    if msg is None:
        raise LookupError("Email not found")
    assert_legacy_message(msg)
    if not msg.r2_object_key or not msg.r2_bucket:
        raise ValueError("No stored EML for this message")
    raw = fetch_eml(msg.r2_bucket, msg.r2_object_key)
    try:
        return extract_attachment_from_eml(raw, attachment_index, html=msg.html_body)
    except IndexError as e:
        raise ValueError(str(e)) from e


def update_inbound_status(db: Session, msg: MailMessage, new_status: str) -> MailMessage:
    assert_legacy_message(msg)
    msg.inbox_status = new_status
    db.commit()
    db.refresh(msg)
    return msg


def list_threads(
    db: Session,
    user: User,
    *,
    email_handle: str | None = None,
    offset: int = 0,
    limit: int = DEFAULT_PAGE_SIZE,
) -> list[EmailThread]:
    q = visible_personal_threads_query(db, user)
    if email_handle:
        domain = user.email.split("@", 1)[-1].lower()
        target = _normalize_addr(f"{email_handle}@{domain}")
        thread_ids = (
            db.query(MailMessage.thread_id)
            .filter(
                MailMessage.user_id == user.id,
                MailMessage.to_address == target,
                *legacy_message_filter(),
                MailMessage.thread_id.isnot(None),
            )
            .distinct()
        )
        q = q.filter(EmailThread.id.in_(thread_ids))
    return q.order_by(EmailThread.last_activity_at.desc()).offset(offset).limit(min(limit, MAX_PAGE_SIZE)).all()


def get_thread(db: Session, user: User, thread_id: int) -> EmailThread | None:
    return visible_personal_threads_query(db, user).filter(EmailThread.id == thread_id).first()


def get_thread_messages(db: Session, user: User, thread_id: int) -> list[dict]:
    if get_thread(db, user, thread_id) is None:
        return []
    rows = (
        db.query(MailMessage)
        .filter(MailMessage.thread_id == thread_id, MailMessage.user_id == user.id, *legacy_message_filter())
        .order_by(MailMessage.occurred_at.asc())
        .all()
    )
    out: list[dict] = []
    for m in rows:
        direction = m.direction
        out.append({"direction": direction, "data": m, "timestamp": m.occurred_at})
    return out


def send_reply(
    db: Session,
    user: User,
    original: MailMessage,
    text_body: str,
    html_body: str | None,
    sent_by: str,
    *,
    email_handle: str | None = None,
    attachments: tuple[OutboundAttachment, ...] | None = None,
) -> MailMessage:
    assert_legacy_message(original)
    thread = assert_legacy_thread(get_thread(db, user, original.thread_id))
    if original.user_id != user.id or original.direction != "inbound":
        raise ValueError("Email not found")
    try:
        from_norm, from_header = _resolve_from_address(db, user, email_handle or _email_handle_from_address(original.to_address))
    except ValueError as e:
        raise ValueError(str(e)) from e

    in_reply_to = original.message_id or ""
    refs_parts: list[str] = []
    if original.references_header:
        refs_parts.append(original.references_header.strip())
    if original.message_id:
        refs_parts.append(original.message_id)
    references = " ".join(refs_parts) if refs_parts else None

    subject = original.subject or "(no subject)"
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"

    headers: dict[str, str] = {}
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
    if references:
        headers["References"] = references

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_header,
            to=original.from_address,
            subject=subject,
            text=text_body,
            html=html_body,
            reply_to=from_norm,
            headers=headers or None,
            in_reply_to=in_reply_to or None,
            references=references,
            attachments=attachments or None,
        ),
        archive_kind="mailbox",
    )
    result = delivered.send
    now = delivered.occurred_at
    storage = delivered.storage

    outbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=original.thread_id,
        user_id=user.id,
        mailbox_id=original.mailbox_id,
        group_id=None,
        direction="outbound",
        from_address=from_header,
        to_address=original.from_address,
        subject=subject,
        message_id=result.message_id,
        in_reply_to=in_reply_to or None,
        references_header=references,
        text_body=text_body,
        html_body=html_body,
        r2_object_key=storage.object_key if storage else None,
        r2_bucket=storage.bucket if storage else None,
        raw_size=storage.raw_size if storage else len(text_body.encode("utf-8")),
        has_attachments=bool(attachments),
        attachment_meta=attachment_meta_for(attachments) if attachments else None,
        resend_id=result.resend_id,
        delivery_status="sent",
        sent_by=sent_by,
        outbound_source=OUTBOUND_SOURCE_AGENT,
        outbound_source_label=sent_by,
        occurred_at=now,
    )
    db.add(outbound)

    thread.message_count = int(thread.message_count or 0) + 1
    thread.last_activity_at = now

    original.inbox_status = "replied"
    db.commit()
    db.refresh(outbound)
    return outbound


def send_new_email(
    db: Session,
    user: User,
    *,
    to: str,
    subject: str,
    text_body: str,
    html_body: str | None,
    sent_by: str,
    email_handle: str | None = None,
    attachments: tuple[OutboundAttachment, ...] | None = None,
) -> MailMessage:
    try:
        from_norm, from_header = _resolve_from_address(db, user, email_handle)
    except ValueError as e:
        raise ValueError(str(e)) from e

    mb = get_or_create_mailbox_for_user(db, from_norm, user.id)
    to_addr = normalize_recipient_header(to)
    subj = subject.strip() or "(no subject)"
    participants = sorted({_normalize_addr(from_norm), to_addr})

    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        mailbox_id=mb.id,
        subject=subj,
        participants=participants,
        message_count=0,
    )
    db.add(thread)
    db.flush()

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_header,
            to=to_addr,
            subject=subj,
            text=text_body,
            html=html_body,
            reply_to=from_norm,
            attachments=attachments or None,
        ),
        archive_kind="mailbox",
    )
    result = delivered.send
    now = delivered.occurred_at
    storage = delivered.storage

    outbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        mailbox_id=mb.id,
        group_id=None,
        direction="outbound",
        from_address=from_header,
        to_address=to_addr,
        subject=subj,
        message_id=result.message_id,
        in_reply_to=None,
        references_header=None,
        text_body=text_body,
        html_body=html_body,
        r2_object_key=storage.object_key if storage else None,
        r2_bucket=storage.bucket if storage else None,
        raw_size=storage.raw_size if storage else len(text_body.encode("utf-8")),
        has_attachments=bool(attachments),
        attachment_meta=attachment_meta_for(attachments) if attachments else None,
        resend_id=result.resend_id,
        delivery_status="sent",
        sent_by=sent_by,
        outbound_source=OUTBOUND_SOURCE_AGENT,
        outbound_source_label=sent_by,
        occurred_at=now,
    )
    db.add(outbound)
    thread.message_count = 1
    thread.last_activity_at = now
    db.commit()
    db.refresh(outbound)
    return outbound


def message_to_inbound_response(msg: MailMessage, user: User) -> dict:
    return {
        "id": msg.id,
        "business_id": user.id,
        "thread_id": msg.thread_id,
        "email_handle": _email_handle_from_address(msg.to_address),
        "from_address": msg.from_address,
        "to_address": msg.to_address,
        "subject": msg.subject,
        "message_id": msg.message_id,
        "text_body": msg.text_body,
        "has_attachments": msg.has_attachments,
        "attachment_meta": msg.attachment_meta,
        "status": msg.inbox_status,
        "is_spam": msg.is_spam,
        "spam_reason": msg.spam_reason,
        "received_at": msg.occurred_at,
        "created_at": msg.created_at,
    }


def message_to_outbound_response(msg: MailMessage, user: User) -> dict:
    status = msg.delivery_status or "sent"
    return {
        "id": msg.id,
        "business_id": user.id,
        "thread_id": msg.thread_id,
        "email_handle": _email_handle_from_address(msg.from_address),
        "from_address": msg.from_address,
        "to_address": msg.to_address,
        "subject": msg.subject or "",
        "text_body": msg.text_body,
        "html_body": msg.html_body,
        "has_attachments": msg.has_attachments,
        "attachment_meta": msg.attachment_meta,
        "status": status,
        "sent_at": msg.occurred_at,
        "created_at": msg.created_at,
        "sent_by": msg.sent_by or "",
    }


def thread_to_response(thread: EmailThread, user: User) -> dict:
    return {
        "id": thread.id,
        "business_id": user.id,
        "subject": thread.subject,
        "participants": thread.participants or [],
        "last_activity_at": thread.last_activity_at,
        "message_count": thread.message_count,
        "status": thread.status,
    }
