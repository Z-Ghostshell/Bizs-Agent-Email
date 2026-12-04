from __future__ import annotations

from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from hysp_mail.auth.deps import get_effective_user
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.deleted_mail_message import DELETION_SOURCE_USER_THREAD
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user, mailbox_normalized_by_id
from hysp_mail.features.mailing.attachments import attachment_meta_for, validate_and_decode
from hysp_mail.features.mailing.identity import resolve_compose_from_header, resolve_outbound_from
from hysp_mail.features.mailing.send import OutboundEmail, deliver_and_archive
from hysp_mail.features.threads.attachments import (
    attachment_download_response,
    fetch_message_attachment,
    fetch_message_inline_image,
    http_exception_for_attachment_error,
    inline_image_response,
)
from hysp_mail.features.threads.delete import delete_thread_messages_and_row
from hysp_mail.features.threads.preview import latest_preview_by_thread_id, thread_has_attachments_by_thread_id
from hysp_mail.features.threads.read_state import (
    group_unread_counts,
    member_group_ids,
    personal_unread_counts,
    set_thread_unread,
    unread_thread_ids,
)
from hysp_mail.features.threads.serializers import message_to_out
from hysp_mail.features.threads.summary import thread_summary_to_out
from hysp_mail.features.threads.visibility import (
    apply_recipient_filter,
    assert_personal_thread_access,
    legacy_message_filter,
    visible_personal_threads_query,
)
from hysp_mail.protocol.addressing import compose_subject_line, normalize_recipient_header, parse_address_list
from hysp_mail.protocol.addressing import normalize_mail_address as _normalize_addr
from hysp_mail.schemas.mail import (
    ComposeRequest,
    ComposeResponse,
    GroupUnreadCount,
    MailboxUnreadCount,
    MessageOut,
    OutboundAttachmentIn,
    ReplyRequest,
    ThreadMessagesOut,
    ThreadReadStateRequest,
    ThreadSummary,
    UnreadCountsOut,
)
from hysp_mail.utils.snowflake import generate_snowflake_id

router = APIRouter(prefix="/api/v1", tags=["mail"])

_db_session = Depends(get_db)
_effective_user = Depends(get_effective_user)


def _parse_attachments(items: list[OutboundAttachmentIn] | None):
    try:
        return validate_and_decode(items)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _assert_personal_from_identity(db: Session, user: User, identity_norm: str) -> None:
    if identity_norm == _normalize_addr(user.email):
        return
    row = (
        db.query(UserEmailAlias)
        .filter(
            UserEmailAlias.user_id == user.id,
            UserEmailAlias.email == identity_norm,
        )
        .first()
    )
    if not row:
        raise HTTPException(
            status_code=400,
            detail="from_identity must be your primary email or an active alias",
        )


@router.get("/threads/{thread_id}/messages/{message_id}/attachments/{attachment_index}")
def download_personal_message_attachment(
    thread_id: str,
    message_id: str,
    attachment_index: int,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    try:
        tid = int(thread_id)
        mid = int(message_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread or message id") from None
    assert_personal_thread_access(db, user, tid)
    msg = db.query(MailMessage).filter(MailMessage.id == mid, MailMessage.thread_id == tid, *legacy_message_filter()).first()
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")
    try:
        attachment = fetch_message_attachment(msg, attachment_index)
    except Exception as exc:
        raise http_exception_for_attachment_error(exc) from exc
    return attachment_download_response(attachment)


@router.get("/threads/{thread_id}/messages/{message_id}/inline/{content_id}")
def download_personal_message_inline_image(
    thread_id: str,
    message_id: str,
    content_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    try:
        tid = int(thread_id)
        mid = int(message_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread or message id") from None
    assert_personal_thread_access(db, user, tid)
    msg = db.query(MailMessage).filter(MailMessage.id == mid, MailMessage.thread_id == tid, *legacy_message_filter()).first()
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")
    try:
        image = fetch_message_inline_image(msg, unquote(content_id))
    except Exception as exc:
        raise http_exception_for_attachment_error(exc) from exc
    return inline_image_response(image)


@router.get("/threads", response_model=list[ThreadSummary])
def list_threads(
    recipient: str | None = Query(None, description="Filter threads belonging to this mailbox identity"),
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[ThreadSummary]:
    q = visible_personal_threads_query(db, user)
    if recipient is not None and recipient.strip():
        norm = _normalize_addr(recipient)
        q = apply_recipient_filter(q, norm)
    rows = q.add_columns(Mailbox.normalized_address).order_by(EmailThread.last_activity_at.desc()).all()
    tids = [t.id for t, _ in rows]
    prev_map = latest_preview_by_thread_id(db, tids)
    att_map = thread_has_attachments_by_thread_id(db, tids)
    unread_ids = unread_thread_ids(db, tids)
    return [
        thread_summary_to_out(
            t,
            mailbox_address=addr,
            preview=prev_map.get(t.id),
            has_attachments=att_map.get(t.id, False),
            unread=t.id in unread_ids,
        )
        for t, addr in rows
    ]


@router.get("/inbox/unread-counts", response_model=UnreadCountsOut)
def get_unread_counts(
    db: Session = _db_session,
    user: User = _effective_user,
) -> UnreadCountsOut:
    """Inbound unread counts for the effective user's personal inbox and groups."""
    inbox_total, by_mailbox_rows = personal_unread_counts(db, user)
    gids = member_group_ids(db, user.id)
    group_map = group_unread_counts(db, gids)
    return UnreadCountsOut(
        inbox_total=inbox_total,
        by_mailbox=[MailboxUnreadCount(address=addr, count=n) for addr, n in by_mailbox_rows],
        groups=[GroupUnreadCount(group_id=str(gid), unread_count=group_map.get(gid, 0)) for gid in gids],
    )


@router.post("/threads/compose", response_model=ComposeResponse)
def compose_new_thread(
    body: ComposeRequest,
    db: Session = _db_session,
    user: User = _effective_user,
) -> ComposeResponse:
    """Start a new personal thread and send the first message (Resend)."""
    to_list = parse_address_list(body.to)
    if not to_list:
        raise HTTPException(status_code=400, detail="At least one To recipient is required")
    cc_list = parse_address_list(body.cc)
    bcc_list = parse_address_list(body.bcc)

    ident_norm = _normalize_addr(body.from_identity)
    _assert_personal_from_identity(db, user, ident_norm)
    mb = get_or_create_mailbox_for_user(db, ident_norm, user.id)
    from_header = resolve_compose_from_header(db, user, ident_norm)
    subj = compose_subject_line(body.subject)
    attachments = _parse_attachments(body.attachments)

    participant_set = {ident_norm, *to_list}
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        mailbox_id=mb.id,
        subject=subj,
        participants=sorted(participant_set),
        message_count=0,
    )
    db.add(thread)
    db.flush()

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_header,
            to=to_list,
            cc=cc_list or None,
            bcc=bcc_list or None,
            subject=subj,
            text=body.text,
            attachments=attachments or None,
        ),
        archive_kind="mailbox",
    )
    result = delivered.send
    now = delivered.occurred_at
    storage = delivered.storage

    to_display = ", ".join(to_list)
    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        mailbox_id=mb.id,
        group_id=None,
        direction="outbound",
        from_address=from_header,
        to_address=to_display,
        subject=subj,
        message_id=result.message_id,
        in_reply_to=None,
        references_header=None,
        text_body=body.text,
        html_body=None,
        r2_object_key=storage.object_key if storage else None,
        r2_bucket=storage.bucket if storage else None,
        raw_size=storage.raw_size if storage else len(body.text.encode("utf-8")),
        has_attachments=bool(attachments),
        attachment_meta=attachment_meta_for(attachments) if attachments else None,
        resend_id=result.resend_id,
        occurred_at=now,
    )
    db.add(msg)
    thread.message_count = 1
    thread.last_activity_at = now
    db.commit()
    db.refresh(msg)
    return ComposeResponse(thread_id=str(thread.id), message=message_to_out(msg))


@router.get("/threads/{thread_id}/messages", response_model=ThreadMessagesOut)
def list_messages(
    thread_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> ThreadMessagesOut:
    try:
        tid = int(thread_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread id") from None
    thread = assert_personal_thread_access(db, user, tid)
    mb_norm = mailbox_normalized_by_id(db, thread.mailbox_id) if thread.mailbox_id else None
    rows = db.query(MailMessage).filter(MailMessage.thread_id == tid, *legacy_message_filter()).order_by(MailMessage.occurred_at.asc()).all()
    prior_desc = list(reversed(rows))
    settings = get_settings()
    _, reply_from_address, reply_from_display_name = resolve_outbound_from(
        db, user, prior_desc, settings.MAIL_FROM, thread_mailbox_normalized=mb_norm
    )
    return ThreadMessagesOut(
        messages=[message_to_out(m) for m in rows],
        reply_from_address=reply_from_address,
        reply_from_display_name=reply_from_display_name,
    )


@router.delete("/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_personal_thread(
    thread_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    """Remove thread and all messages from the DB for this user's mailbox (hard delete)."""
    try:
        tid = int(thread_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread id") from None
    assert_personal_thread_access(db, user, tid)
    delete_thread_messages_and_row(
        db,
        tid,
        source=DELETION_SOURCE_USER_THREAD,
        deleted_by_user_id=user.id,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/threads/{thread_id}/read-state", status_code=status.HTTP_204_NO_CONTENT)
def set_personal_thread_read_state(
    thread_id: str,
    body: ThreadReadStateRequest,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    """Mark a personal thread read or unread (inbound messages only)."""
    try:
        tid = int(thread_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread id") from None
    assert_personal_thread_access(db, user, tid)
    set_thread_unread(db, tid, unread=body.unread, group_id=None)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/threads/{thread_id}/reply", response_model=MessageOut)
def reply_to_thread(
    thread_id: str,
    body: ReplyRequest,
    db: Session = _db_session,
    user: User = _effective_user,
) -> MessageOut:
    settings = get_settings()

    try:
        tid = int(thread_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread id") from None

    thread = assert_personal_thread_access(db, user, tid)

    prior = db.query(MailMessage).filter(MailMessage.thread_id == tid, *legacy_message_filter()).order_by(MailMessage.occurred_at.desc()).all()
    if not prior:
        raise HTTPException(status_code=400, detail="Thread has no messages")

    mb_norm = mailbox_normalized_by_id(db, thread.mailbox_id) if thread.mailbox_id else None
    from_addr, _, _ = resolve_outbound_from(db, user, prior, settings.MAIL_FROM, thread_mailbox_normalized=mb_norm)

    last_with_mid = next((m for m in prior if m.message_id), None)
    in_reply_to = last_with_mid.message_id if last_with_mid else None
    ref_parts: list[str] = []
    for m in reversed(prior):
        if m.message_id:
            ref_parts.append(m.message_id.strip())
    references = " ".join(ref_parts) if ref_parts else None

    latest = prior[0]
    to_raw = latest.from_address if latest.direction == "inbound" else latest.to_address
    to_addr = normalize_recipient_header(to_raw)
    subj = thread.subject if thread.subject.startswith("Re:") else f"Re: {thread.subject}"
    attachments = _parse_attachments(body.attachments)

    headers: dict[str, str] = {}
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
    if references:
        headers["References"] = references

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_addr,
            to=to_addr,
            subject=subj,
            text=body.text,
            headers=headers or None,
            in_reply_to=in_reply_to,
            references=references,
            attachments=attachments or None,
        ),
        archive_kind="mailbox",
    )
    result = delivered.send
    now = delivered.occurred_at
    storage = delivered.storage

    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        mailbox_id=thread.mailbox_id,
        group_id=None,
        direction="outbound",
        from_address=from_addr,
        to_address=to_addr,
        subject=subj,
        message_id=result.message_id,
        in_reply_to=in_reply_to,
        references_header=references,
        text_body=body.text,
        html_body=None,
        r2_object_key=storage.object_key if storage else None,
        r2_bucket=storage.bucket if storage else None,
        raw_size=storage.raw_size if storage else len(body.text.encode("utf-8")),
        has_attachments=bool(attachments),
        attachment_meta=attachment_meta_for(attachments) if attachments else None,
        resend_id=result.resend_id,
        occurred_at=now,
    )
    db.add(msg)
    thread.message_count = thread.message_count + 1
    thread.last_activity_at = now
    db.commit()
    db.refresh(msg)
    return message_to_out(msg)
