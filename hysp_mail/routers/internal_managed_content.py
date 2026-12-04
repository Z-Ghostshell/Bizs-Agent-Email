"""Internal managed-content API: bms_ caller AND independent Marketplace authority."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from hysp_mail.auth.managed_content import require_marketplace_assertion, verify_assertion
from hysp_mail.database.connection import get_db
from hysp_mail.features.managed_mail.content import get_message, get_thread, list_inbox, list_threads, mark_message
from hysp_mail.features.managed_mail.content_cursor import InvalidContentCursor
from hysp_mail.features.managed_mail.service import ManagedMailError

router = APIRouter(prefix="/api/v1/internal/managed-mail/content/resources", tags=["internal-managed-content"])
_db = Depends(get_db)
_authority = Depends(require_marketplace_assertion)


class MarkStatusRequest(BaseModel):
    status: Literal["unread", "read", "replied", "archived"]


class SendRequest(BaseModel):
    to: str = Field(min_length=3, max_length=320)
    subject: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=100_000)


class ReplyRequest(BaseModel):
    text: str = Field(min_length=1, max_length=100_000)


def _id(value: str) -> int:
    if not value.isascii() or not value.isdecimal() or not value or value != str(int(value)) or not 0 < int(value) <= 2**63 - 1:
        raise HTTPException(status_code=422, detail={"code": "invalid_id", "message": "ID must be a positive decimal string"})
    return int(value)


def _run(operation: str, authority, function, **kwargs):
    principal, token = authority
    assertion = verify_assertion(token, principal, operation=operation)
    try:
        return function(principal=principal, assertion=assertion, **kwargs)
    except ManagedMailError as exc:
        kwargs["db"].rollback()
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc
    except InvalidContentCursor as exc:
        raise HTTPException(status_code=400, detail={"code": "invalid_cursor", "message": "Invalid or expired cursor"}) from exc


@router.get("/{resource_id}/messages")
def inbox(
    resource_id: str,
    authority: Annotated[tuple, _authority],
    db: Session = _db,
    status_filter: Literal["unread", "read", "replied", "archived"] | None = Query(default=None, alias="status"),
    include_spam: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=8192),
) -> dict:
    return _run(
        "inbox.list/v1",
        authority,
        list_inbox,
        db=db,
        resource_id=_id(resource_id),
        status=status_filter,
        include_spam=include_spam,
        limit=limit,
        cursor=cursor,
    )


@router.get("/{resource_id}/messages/{message_id}")
def message(resource_id: str, message_id: str, authority: Annotated[tuple, _authority], db: Session = _db) -> dict:
    return _run("message.get/v1", authority, get_message, db=db, resource_id=_id(resource_id), message_id=_id(message_id))


@router.patch("/{resource_id}/messages/{message_id}")
def mark(
    resource_id: str,
    message_id: str,
    body: MarkStatusRequest,
    authority: Annotated[tuple, _authority],
    db: Session = _db,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict:
    key = idempotency_key.strip() if idempotency_key is not None else ""
    if not 1 <= len(key) <= 255 or not key.isascii() or not key.isprintable():
        raise HTTPException(
            status_code=422, detail={"code": "invalid_operation_id", "message": "Idempotency-Key must be 1-255 printable ASCII characters"}
        )
    return _run(
        "message.mark/v1",
        authority,
        mark_message,
        db=db,
        resource_id=_id(resource_id),
        message_id=_id(message_id),
        new_status=body.status,
        operation_id=key,
    )


@router.get("/{resource_id}/threads")
def threads(
    resource_id: str,
    authority: Annotated[tuple, _authority],
    db: Session = _db,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=8192),
) -> dict:
    return _run("thread.list/v1", authority, list_threads, db=db, resource_id=_id(resource_id), limit=limit, cursor=cursor)


@router.get("/{resource_id}/threads/{thread_id}")
def thread(
    resource_id: str,
    thread_id: str,
    authority: Annotated[tuple, _authority],
    db: Session = _db,
    limit: int = Query(default=20, ge=1, le=50),
    cursor: str | None = Query(default=None, max_length=8192),
) -> dict:
    return _run("thread.get/v1", authority, get_thread, db=db, resource_id=_id(resource_id), thread_id=_id(thread_id), limit=limit, cursor=cursor)


def _idempotency(value: str | None) -> str:
    key = value.strip() if value else ""
    if not 1 <= len(key) <= 255 or not key.isascii() or not key.isprintable():
        raise HTTPException(status_code=422, detail={"code": "invalid_operation_id", "message": "Idempotency-Key is required"})
    return key


@router.post("/{resource_id}/messages", status_code=202)
def send_message(
    resource_id: str,
    body: SendRequest,
    authority: Annotated[tuple, _authority],
    db: Session = _db,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    from hysp_mail.features.managed_mail.kms import CloudKMSWrapper
    from hysp_mail.features.managed_mail.outbound import accept_outbound

    payload = _run(
        "message.send/v1",
        authority,
        accept_outbound,
        db=db,
        resource_id=_id(resource_id),
        operation_id=_idempotency(idempotency_key),
        kind="send",
        recipient=body.to,
        subject=body.subject,
        text=body.text,
        reply_message_id=None,
        wrapper=CloudKMSWrapper.from_environment(),
    )
    return JSONResponse(status_code=202, content=payload)


@router.post("/{resource_id}/messages/{message_id}/reply", status_code=202)
def reply_message(
    resource_id: str,
    message_id: str,
    body: ReplyRequest,
    authority: Annotated[tuple, _authority],
    db: Session = _db,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    from hysp_mail.features.managed_mail.kms import CloudKMSWrapper
    from hysp_mail.features.managed_mail.outbound import accept_outbound

    payload = _run(
        "message.reply/v1",
        authority,
        accept_outbound,
        db=db,
        resource_id=_id(resource_id),
        operation_id=_idempotency(idempotency_key),
        kind="reply",
        recipient="",
        subject="",
        text=body.text,
        reply_message_id=_id(message_id),
        wrapper=CloudKMSWrapper.from_environment(),
    )
    return JSONResponse(status_code=202, content=payload)


@router.get("/{resource_id}/operations/{operation_id}")
def content_operation(resource_id: str, operation_id: str, authority: Annotated[tuple, _authority], db: Session = _db) -> dict:
    from hysp_mail.features.managed_mail.outbound import outbound_status

    principal, token = authority
    assertion = None
    for operation in ("message.send/v1", "message.reply/v1", "mailbox.export/v1"):
        try:
            assertion = verify_assertion(token, principal, operation=operation)
            break
        except HTTPException:
            assertion = None
    if assertion is None or assertion.resource_id != _id(resource_id):
        raise HTTPException(status_code=404, detail={"code": "operation_not_found", "message": "Operation not found"})
    row = outbound_status(db, service_identity_id=principal.identity_id, operation_id=operation_id)
    if row is None or row["resource_id"] != resource_id:
        raise HTTPException(status_code=404, detail={"code": "operation_not_found", "message": "Operation not found"})
    return {
        "operation_id": row["operation_id"],
        "resource_id": row["resource_id"],
        "ownership_epoch_id": row["ownership_epoch_id"],
        "status": row["status"],
    }


@router.post("/{resource_id}/exports", status_code=202)
def start_export(
    resource_id: str,
    authority: Annotated[tuple, _authority],
    db: Session = _db,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    from hysp_mail.features.managed_mail.exporting import accept_export
    from hysp_mail.features.managed_mail.kms import CloudKMSWrapper

    payload = _run(
        "mailbox.export/v1",
        authority,
        accept_export,
        db=db,
        resource_id=_id(resource_id),
        operation_id=_idempotency(idempotency_key),
        wrapper=CloudKMSWrapper.from_environment(),
    )
    return JSONResponse(status_code=202, content=payload)


@router.post("/{resource_id}/exports/{operation_id}/handoff")
def export_handoff(resource_id: str, operation_id: str, authority: Annotated[tuple, _authority], db: Session = _db) -> dict:
    from hysp_mail.features.managed_mail.exporting import mint_handoff

    token = _run("mailbox.export/v1", authority, mint_handoff, db=db, resource_id=_id(resource_id), operation_id=operation_id)
    return {"token": token}
