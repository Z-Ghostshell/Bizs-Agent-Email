"""Shared outbound send helpers for API replies and smart-rule actions."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from hysp_mail.config.settings import get_settings
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import MailGroup
from hysp_mail.database.models.mail_message import (
    OUTBOUND_SOURCE_SMART_RULE,
    MailMessage,
)
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.mailbox import mailbox_normalized_by_id
from hysp_mail.features.mailing.archive import StoredOutboundEml
from hysp_mail.features.mailing.attachments import attachment_meta_for
from hysp_mail.features.mailing.forward_bodies import prepare_mime_forward_from_message
from hysp_mail.features.mailing.identity import resolve_group_outbound_from, resolve_outbound_from
from hysp_mail.features.mailing.send import OutboundEmail, deliver_and_archive
from hysp_mail.features.threads.visibility import assert_legacy_message, assert_legacy_thread
from hysp_mail.protocol.addressing import normalize_recipient_header
from hysp_mail.utils.snowflake import generate_snowflake_id


def _assert_legacy_reply_inputs(thread: EmailThread, prior_desc: list[MailMessage], inbound: MailMessage | None = None) -> None:
    assert_legacy_thread(thread)
    for message in prior_desc:
        assert_legacy_message(message)
        if message.thread_id != thread.id:
            raise ValueError("Message does not belong to thread")
    if inbound is not None:
        assert_legacy_message(inbound)
        if inbound.thread_id != thread.id:
            raise ValueError("Message does not belong to thread")


def _threading_headers_from_prior(prior_desc: list[MailMessage]) -> tuple[str | None, str | None]:
    """Return (in_reply_to, references) from thread messages, oldest-first."""
    prior_newest_first = list(reversed(prior_desc))
    last_with_mid = next((m for m in prior_newest_first if m.message_id), None)
    in_reply_to = last_with_mid.message_id if last_with_mid else None
    ref_parts: list[str] = [m.message_id.strip() for m in prior_desc if m.message_id]
    references = " ".join(ref_parts) if ref_parts else None
    return in_reply_to, references


def _reply_headers_and_recipients(
    thread: EmailThread,
    prior_desc: list[MailMessage],
) -> tuple[str, str | None, str | None, str]:
    """Return (to_addr, in_reply_to, references, subject). prior_desc oldest-first."""
    prior_newest_first = list(reversed(prior_desc))
    last_with_mid = next((m for m in prior_newest_first if m.message_id), None)
    in_reply_to = last_with_mid.message_id if last_with_mid else None
    ref_parts: list[str] = [m.message_id.strip() for m in prior_desc if m.message_id]
    references = " ".join(ref_parts) if ref_parts else None
    latest = prior_newest_first[0]
    to_raw = latest.from_address if latest.direction == "inbound" else latest.to_address
    to_addr = normalize_recipient_header(to_raw)
    subj = thread.subject if thread.subject.startswith("Re:") else f"Re: {thread.subject}"
    return to_addr, in_reply_to, references, subj


def _raw_size(text: str | None, html: str | None, storage: StoredOutboundEml | None) -> int:
    if storage is not None:
        return storage.raw_size
    size = len((text or "").encode("utf-8"))
    if html:
        size += len(html.encode("utf-8"))
    return size


def _r2_fields(storage: StoredOutboundEml | None) -> tuple[str | None, str | None]:
    if storage is None:
        return None, None
    return storage.bucket, storage.object_key


def _persist_outbound_message(
    db: Session,
    *,
    thread: EmailThread,
    from_addr: str,
    to_addr: str,
    subject: str,
    text_body: str | None,
    html_body: str | None,
    message_id: str | None,
    in_reply_to: str | None,
    references: str | None,
    resend_id: str,
    storage: StoredOutboundEml | None,
    occurred_at: datetime,
    user_id: int | None,
    group_id: int | None,
    mailbox_id: int | None,
    sender_user_id: int | None = None,
    has_attachments: bool = False,
    attachment_meta: list | None = None,
    outbound_source: str | None = None,
    outbound_source_label: str | None = None,
) -> MailMessage:
    assert_legacy_thread(thread)
    bucket, object_key = _r2_fields(storage)
    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user_id,
        mailbox_id=mailbox_id,
        group_id=group_id,
        sender_user_id=sender_user_id,
        direction="outbound",
        from_address=from_addr,
        to_address=to_addr,
        subject=subject,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references_header=references,
        text_body=text_body or "",
        html_body=html_body,
        r2_object_key=object_key,
        r2_bucket=bucket,
        raw_size=_raw_size(text_body, html_body, storage),
        has_attachments=has_attachments,
        attachment_meta=attachment_meta,
        resend_id=resend_id,
        occurred_at=occurred_at,
        outbound_source=outbound_source,
        outbound_source_label=outbound_source_label,
    )
    db.add(msg)
    thread.message_count = thread.message_count + 1
    thread.last_activity_at = occurred_at
    db.commit()
    db.refresh(msg)
    return msg


def send_personal_thread_reply(
    db: Session,
    *,
    user: User,
    thread: EmailThread,
    prior_desc: list[MailMessage],
    text: str,
    rule_name: str | None = None,
) -> MailMessage:
    """Send a personal thread reply via Resend and persist outbound MailMessage."""
    _assert_legacy_reply_inputs(thread, prior_desc)
    settings = get_settings()
    prior_newest_first = list(reversed(prior_desc))
    mb_norm = mailbox_normalized_by_id(db, thread.mailbox_id) if thread.mailbox_id else None
    from_addr, _, _ = resolve_outbound_from(
        db,
        user,
        prior_newest_first,
        settings.MAIL_FROM,
        thread_mailbox_normalized=mb_norm,
    )
    to_addr, in_reply_to, references, subj = _reply_headers_and_recipients(thread, prior_desc)

    headers: dict[str, str] = {}
    if rule_name:
        headers["X-Hysp-Rule-Reply"] = "hysp-mail"
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
    if references:
        headers["References"] = references

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_addr,
            to=to_addr,
            subject=subj,
            text=text,
            headers=headers or None,
            in_reply_to=in_reply_to,
            references=references,
        ),
        archive_kind="mailbox",
    )

    return _persist_outbound_message(
        db,
        thread=thread,
        from_addr=from_addr,
        to_addr=to_addr,
        subject=subj,
        text_body=text,
        html_body=None,
        message_id=delivered.send.message_id,
        in_reply_to=in_reply_to,
        references=references,
        resend_id=delivered.send.resend_id,
        storage=delivered.storage,
        occurred_at=delivered.occurred_at,
        user_id=user.id,
        group_id=None,
        mailbox_id=thread.mailbox_id,
        outbound_source=OUTBOUND_SOURCE_SMART_RULE if rule_name else None,
        outbound_source_label=rule_name,
    )


def send_group_thread_reply(
    db: Session,
    *,
    group: MailGroup,
    thread: EmailThread,
    prior_desc: list[MailMessage],
    text: str,
    rule_name: str | None = None,
) -> MailMessage:
    """Send a group thread reply via Resend and persist outbound MailMessage (system auto-reply)."""
    _assert_legacy_reply_inputs(thread, prior_desc)
    from_addr, _, _ = resolve_group_outbound_from(db, group, prior_desc)
    to_addr, in_reply_to, references, subj = _reply_headers_and_recipients(thread, prior_desc)

    headers: dict[str, str] = {}
    if rule_name:
        headers["X-Hysp-Rule-Reply"] = "hysp-mail"
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
    if references:
        headers["References"] = references

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_addr,
            to=to_addr,
            subject=subj,
            text=text,
            headers=headers or None,
            in_reply_to=in_reply_to,
            references=references,
        ),
        archive_kind="mailbox",
    )

    return _persist_outbound_message(
        db,
        thread=thread,
        from_addr=from_addr,
        to_addr=to_addr,
        subject=subj,
        text_body=text,
        html_body=None,
        message_id=delivered.send.message_id,
        in_reply_to=in_reply_to,
        references=references,
        resend_id=delivered.send.resend_id,
        storage=delivered.storage,
        occurred_at=delivered.occurred_at,
        user_id=None,
        group_id=group.id,
        mailbox_id=None,
        sender_user_id=None,
        outbound_source=OUTBOUND_SOURCE_SMART_RULE if rule_name else None,
        outbound_source_label=rule_name,
    )


def send_personal_rule_forward(
    db: Session,
    *,
    user: User,
    thread: EmailThread,
    prior_desc: list[MailMessage],
    inbound: MailMessage,
    forward_to: str,
    rule_name: str,
) -> MailMessage:
    """Rule forward: Resend to forward_to and persist outbound MailMessage on the thread."""
    _assert_legacy_reply_inputs(thread, prior_desc, inbound)
    settings = get_settings()
    prior_newest_first = list(reversed(prior_desc))
    mb_norm = mailbox_normalized_by_id(db, thread.mailbox_id) if thread.mailbox_id else None
    from_addr, _, _ = resolve_outbound_from(
        db,
        user,
        prior_newest_first,
        settings.MAIL_FROM,
        thread_mailbox_normalized=mb_norm,
    )
    return _send_rule_forward_persisted(
        db,
        thread=thread,
        from_addr=from_addr,
        to_addr=normalize_recipient_header(forward_to),
        inbound=inbound,
        prior_desc=prior_desc,
        user_id=user.id,
        group_id=None,
        mailbox_id=thread.mailbox_id,
        rule_name=rule_name,
    )


def send_group_rule_forward(
    db: Session,
    *,
    group: MailGroup,
    thread: EmailThread,
    prior_desc: list[MailMessage],
    inbound: MailMessage,
    forward_to: str,
    rule_name: str,
) -> MailMessage:
    """Rule forward for group mail: Resend + outbound row on the group thread."""
    _assert_legacy_reply_inputs(thread, prior_desc, inbound)
    from_addr, _, _ = resolve_group_outbound_from(db, group, prior_desc)
    return _send_rule_forward_persisted(
        db,
        thread=thread,
        from_addr=from_addr,
        to_addr=normalize_recipient_header(forward_to),
        inbound=inbound,
        prior_desc=prior_desc,
        user_id=None,
        group_id=group.id,
        mailbox_id=None,
        rule_name=rule_name,
    )


def _send_rule_forward_persisted(
    db: Session,
    *,
    thread: EmailThread,
    from_addr: str,
    to_addr: str,
    inbound: MailMessage,
    prior_desc: list[MailMessage],
    user_id: int | None,
    group_id: int | None,
    mailbox_id: int | None,
    rule_name: str,
) -> MailMessage:
    _assert_legacy_reply_inputs(thread, prior_desc, inbound)
    payload = prepare_mime_forward_from_message(inbound)
    subj = (inbound.subject or "").strip() or "(no subject)"
    in_reply_to, references = _threading_headers_from_prior(prior_desc)

    headers: dict[str, str] = {"X-Hysp-Rule-Forward": "hysp-mail"}
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
    if references:
        headers["References"] = references

    file_attachments = tuple(a for a in payload.attachments if not a.content_id)
    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_addr,
            to=to_addr,
            subject=subj,
            text=payload.text or None,
            html=payload.html,
            reply_to=inbound.from_address,
            headers=headers,
            in_reply_to=in_reply_to,
            references=references,
            attachments=payload.attachments or None,
        ),
        archive_kind="mailbox",
    )

    return _persist_outbound_message(
        db,
        thread=thread,
        from_addr=from_addr,
        to_addr=to_addr,
        subject=subj,
        text_body=payload.text,
        html_body=payload.html,
        message_id=delivered.send.message_id,
        in_reply_to=in_reply_to,
        references=references,
        resend_id=delivered.send.resend_id,
        storage=delivered.storage,
        occurred_at=delivered.occurred_at,
        user_id=user_id,
        group_id=group_id,
        mailbox_id=mailbox_id,
        has_attachments=bool(file_attachments),
        attachment_meta=attachment_meta_for(file_attachments) if file_attachments else None,
        outbound_source=OUTBOUND_SOURCE_SMART_RULE,
        outbound_source_label=rule_name,
    )


def send_personal_rule_sendto(
    db: Session,
    *,
    user: User,
    thread: EmailThread,
    prior_desc: list[MailMessage],
    inbound: MailMessage,
    sendto_to: str,
    text: str,
    subject: str,
    rule_name: str,
) -> MailMessage:
    """Rule sendto: LLM-composed message to sendto_to, persisted on thread."""
    _assert_legacy_reply_inputs(thread, prior_desc, inbound)
    settings = get_settings()
    prior_newest_first = list(reversed(prior_desc))
    mb_norm = mailbox_normalized_by_id(db, thread.mailbox_id) if thread.mailbox_id else None
    from_addr, _, _ = resolve_outbound_from(
        db,
        user,
        prior_newest_first,
        settings.MAIL_FROM,
        thread_mailbox_normalized=mb_norm,
    )
    return _send_rule_sendto_persisted(
        db,
        thread=thread,
        from_addr=from_addr,
        to_addr=normalize_recipient_header(sendto_to),
        inbound=inbound,
        prior_desc=prior_desc,
        text=text,
        subject=subject,
        user_id=user.id,
        group_id=None,
        mailbox_id=thread.mailbox_id,
        rule_name=rule_name,
    )


def send_group_rule_sendto(
    db: Session,
    *,
    group: MailGroup,
    thread: EmailThread,
    prior_desc: list[MailMessage],
    inbound: MailMessage,
    sendto_to: str,
    text: str,
    subject: str,
    rule_name: str,
) -> MailMessage:
    """Rule sendto for group mail."""
    _assert_legacy_reply_inputs(thread, prior_desc, inbound)
    from_addr, _, _ = resolve_group_outbound_from(db, group, prior_desc)
    return _send_rule_sendto_persisted(
        db,
        thread=thread,
        from_addr=from_addr,
        to_addr=normalize_recipient_header(sendto_to),
        inbound=inbound,
        prior_desc=prior_desc,
        text=text,
        subject=subject,
        user_id=None,
        group_id=group.id,
        mailbox_id=None,
        rule_name=rule_name,
    )


def _send_rule_sendto_persisted(
    db: Session,
    *,
    thread: EmailThread,
    from_addr: str,
    to_addr: str,
    inbound: MailMessage,
    prior_desc: list[MailMessage],
    text: str,
    subject: str,
    user_id: int | None,
    group_id: int | None,
    mailbox_id: int | None,
    rule_name: str,
) -> MailMessage:
    _assert_legacy_reply_inputs(thread, prior_desc, inbound)
    subj = (subject or "").strip() or "(no subject)"
    text_clean = text.strip() if text else ""
    if not text_clean:
        text_clean = "(no body)"

    in_reply_to, references = _threading_headers_from_prior(prior_desc)
    headers: dict[str, str] = {"X-Hysp-Rule-Sendto": "hysp-mail"}
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
    if references:
        headers["References"] = references

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_addr,
            to=to_addr,
            subject=subj,
            text=text_clean,
            reply_to=inbound.from_address,
            headers=headers,
            in_reply_to=in_reply_to,
            references=references,
        ),
        archive_kind="mailbox",
    )

    return _persist_outbound_message(
        db,
        thread=thread,
        from_addr=from_addr,
        to_addr=to_addr,
        subject=subj,
        text_body=text_clean,
        html_body=None,
        message_id=delivered.send.message_id,
        in_reply_to=in_reply_to,
        references=references,
        resend_id=delivered.send.resend_id,
        storage=delivered.storage,
        occurred_at=delivered.occurred_at,
        user_id=user_id,
        group_id=group_id,
        mailbox_id=mailbox_id,
        outbound_source=OUTBOUND_SOURCE_SMART_RULE,
        outbound_source_label=rule_name,
    )
