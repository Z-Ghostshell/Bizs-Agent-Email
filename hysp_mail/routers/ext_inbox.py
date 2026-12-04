"""External inbox API (bizs-app compatible, X-API-Key bk_)."""

from __future__ import annotations

import base64
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from hysp_mail.auth.api_key_ext import ExtReadUser, ExtWriteUser, get_api_key_user
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_api_key import UserApiKey
from hysp_mail.features.ext_inbox.service import (
    get_inbound,
    get_inbound_attachment,
    get_thread,
    get_thread_messages,
    list_inbound,
    list_threads,
    message_to_inbound_response,
    message_to_outbound_response,
    send_new_email,
    send_reply,
    thread_to_response,
    update_inbound_status,
)
from hysp_mail.features.mailing.attachments import validate_and_decode
from hysp_mail.features.threads.read_state import personal_unread_counts, unread_mailboxes_for_user_ids
from hysp_mail.schemas.ext_inbox import (
    EmailStatusUpdate,
    EmailThreadResponse,
    InboundEmailBrief,
    InboundEmailResponse,
    OutboundEmailResponse,
    ReplyRequest,
    SendEmailRequest,
)

router = APIRouter(prefix="/api/v1/ext/inbox", tags=["ext-inbox"])

_db = Depends(get_db)


def _parse_attachments(payload):
    try:
        return validate_and_decode(payload.attachments)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e


@router.get("/whoami")
async def whoami(
    ctx: Annotated[tuple[User, UserApiKey], Depends(get_api_key_user)],
):
    """Identify the mailbox behind an API key, and report the key's scopes.

    Deliberately requires no scope beyond a valid key. A caller provisioning an
    agent needs to know *before* storing a key whether it can send: every read
    route here needs only ``email:read``, so a read-only key sails through any
    probe based on listing the inbox and then 403s on the first send, long after
    the setup UI has reported success.

    Also returns the address, so a UI can show "you are connected as
    acme@bizs.dev" rather than a masked key prefix.
    """
    user, key = ctx
    return {
        "address": user.email,
        "name": user.name,
        "external_ref": user.external_ref,
        "scopes": list(key.scopes or []),
        "key_prefix": key.key_prefix,
    }


@router.get("/unread-summary")
def unread_summary(
    user: ExtReadUser,
    db: Session = _db,
):
    """Unread totals for the key's mailbox, its aliases, and impersonation targets.

    Group mailboxes are omitted. Any key with ``email:read`` may call this,
    including read-only manual keys used by the menu bar.
    """
    inbox_total, by_mailbox = personal_unread_counts(db, user)
    rows = (
        db.query(AccountDelegation, User)
        .join(User, AccountDelegation.grantor_user_id == User.id)
        .filter(
            AccountDelegation.delegate_user_id == user.id,
            User.is_active.is_(True),
        )
        .order_by(User.email.asc())
        .all()
    )
    grantors = [grantor for _, grantor in rows]
    mailbox_map = unread_mailboxes_for_user_ids(db, [grantor.id for grantor in grantors])
    impersonation = []
    for grantor in grantors:
        boxes = mailbox_map.get(grantor.id, [])
        impersonation.append(
            {
                "email": grantor.email,
                "name": grantor.name,
                "unread_count": sum(count for _, count in boxes),
                "by_mailbox": [{"address": addr, "count": count} for addr, count in boxes],
            }
        )
    impersonation_total = sum(item["unread_count"] for item in impersonation)
    return {
        "address": user.email,
        "total": inbox_total + impersonation_total,
        "personal": {
            "total": inbox_total,
            "by_mailbox": [{"address": addr, "count": count} for addr, count in by_mailbox],
        },
        "impersonation": impersonation,
    }


@router.get("/")
async def list_inbox(
    user: ExtReadUser,
    db: Session = _db,
    status_filter: str | None = Query(None, alias="status"),
    handle: str | None = Query(None, description="Filter by recipient handle (alias/local-part)"),
    include_spam: bool = Query(False),
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    emails = list_inbound(
        db,
        user,
        status=status_filter,
        email_handle=handle,
        include_spam=include_spam,
        offset=offset,
        limit=limit,
    )
    briefs = [InboundEmailBrief.model_validate(message_to_inbound_response(e, user)) for e in emails]
    return {"emails": [b.model_dump(mode="json") for b in briefs]}


@router.get("/threads")
async def list_threads_route(
    user: ExtReadUser,
    db: Session = _db,
    handle: str | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    threads = list_threads(db, user, email_handle=handle, offset=offset, limit=limit)
    return {"threads": [EmailThreadResponse.model_validate(thread_to_response(t, user)).model_dump(mode="json") for t in threads]}


@router.get("/threads/{thread_id}")
async def get_thread_detail(
    thread_id: int,
    user: ExtReadUser,
    db: Session = _db,
):
    thread = get_thread(db, user, thread_id)
    if not thread:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")
    messages = get_thread_messages(db, user, thread_id)
    serialized = []
    for m in messages:
        if m["direction"] == "inbound":
            serialized.append(
                {
                    "direction": "inbound",
                    "message": InboundEmailResponse.model_validate(message_to_inbound_response(m["data"], user)).model_dump(mode="json"),
                }
            )
        else:
            serialized.append(
                {
                    "direction": "outbound",
                    "message": OutboundEmailResponse.model_validate(message_to_outbound_response(m["data"], user)).model_dump(mode="json"),
                }
            )
    return {
        "thread": EmailThreadResponse.model_validate(thread_to_response(thread, user)).model_dump(mode="json"),
        "messages": serialized,
    }


@router.post("/send", status_code=status.HTTP_201_CREATED)
async def send_email(
    payload: SendEmailRequest,
    user: ExtWriteUser,
    db: Session = _db,
):
    sent_by = f"agent:{user.external_ref or user.email.split('@')[0]}"
    attachments = _parse_attachments(payload)
    try:
        outbound = send_new_email(
            db,
            user,
            to=payload.to,
            subject=payload.subject,
            text_body=payload.text_body,
            html_body=payload.html_body,
            sent_by=sent_by,
            email_handle=payload.from_handle,
            attachments=attachments or None,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    return {"email": OutboundEmailResponse.model_validate(message_to_outbound_response(outbound, user)).model_dump(mode="json")}


@router.get("/{email_id}/attachments/{attachment_index}")
async def get_email_attachment(
    email_id: int,
    attachment_index: int,
    user: ExtReadUser,
    db: Session = _db,
):
    if attachment_index < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="attachment_index must be non-negative")
    try:
        attachment = get_inbound_attachment(db, user, email_id, attachment_index)
    except LookupError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email not found") from None
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    return {
        "filename": attachment.filename,
        "content_type": attachment.content_type,
        "content_base64": base64.b64encode(attachment.content).decode("ascii"),
    }


@router.get("/{email_id}")
async def get_email(
    email_id: int,
    user: ExtReadUser,
    db: Session = _db,
):
    email = get_inbound(db, user, email_id)
    if not email:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email not found")
    return {"email": InboundEmailResponse.model_validate(message_to_inbound_response(email, user)).model_dump(mode="json")}


@router.patch("/{email_id}")
async def update_email_status(
    email_id: int,
    payload: EmailStatusUpdate,
    user: ExtWriteUser,
    db: Session = _db,
):
    email = get_inbound(db, user, email_id)
    if not email:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email not found")
    updated = update_inbound_status(db, email, payload.status.value)
    return {"email": InboundEmailResponse.model_validate(message_to_inbound_response(updated, user)).model_dump(mode="json")}


@router.post("/{email_id}/reply", status_code=status.HTTP_201_CREATED)
async def reply_to_email(
    email_id: int,
    payload: ReplyRequest,
    user: ExtWriteUser,
    db: Session = _db,
):
    original = get_inbound(db, user, email_id)
    if not original:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email not found")
    sent_by = f"agent:{user.external_ref or user.email.split('@')[0]}"
    attachments = _parse_attachments(payload)
    try:
        outbound = send_reply(
            db,
            user,
            original,
            payload.text_body,
            payload.html_body,
            sent_by=sent_by,
            attachments=attachments or None,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    return {"email": OutboundEmailResponse.model_validate(message_to_outbound_response(outbound, user)).model_dump(mode="json")}
