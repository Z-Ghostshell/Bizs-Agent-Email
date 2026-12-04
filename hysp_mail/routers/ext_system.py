"""Provision-key system outbound (demo / noreply sends)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field

from hysp_mail.auth.provision import require_provision_api_key
from hysp_mail.config.settings import get_settings
from hysp_mail.features.mailing.attachments import OutboundAttachment, validate_and_decode
from hysp_mail.features.mailing.send import OutboundEmail, deliver_and_archive
from hysp_mail.protocol.addressing import normalize_recipient_header
from hysp_mail.schemas.mail import OutboundAttachmentIn

router = APIRouter(prefix="/api/v1/ext/system", tags=["ext-system"])

_auth = Depends(require_provision_api_key)

_DEFAULT_FROM = "Bizs Agent Email <noreply@example.com>"


class SystemSendRequest(BaseModel):
    to: EmailStr
    subject: str = Field(min_length=1, max_length=998)
    text_body: str = ""
    html_body: str | None = None
    attachments: list[OutboundAttachmentIn] | None = None


class SystemSendResponse(BaseModel):
    ok: bool = True
    resend_id: str | None = None
    message_id: str | None = None
    from_addr: str


def _resolve_system_from() -> str:
    settings = get_settings()
    configured = (settings.MAIL_FROM or "").strip()
    return configured or _DEFAULT_FROM


@router.post("/send", response_model=SystemSendResponse, status_code=status.HTTP_201_CREATED)
def system_send(
    payload: SystemSendRequest,
    _: None = _auth,
) -> SystemSendResponse:
    """Send as the system From (MAIL_FROM / noreply) via Resend. No mailbox user required."""
    if not (payload.text_body or "").strip() and not payload.html_body and not payload.attachments:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="text_body, html_body, or attachments required",
        )
    try:
        attachments: tuple[OutboundAttachment, ...] = validate_and_decode(payload.attachments)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e

    from_addr = _resolve_system_from()
    to_addr = normalize_recipient_header(str(payload.to))
    subj = payload.subject.strip() or "(no subject)"

    try:
        delivered = deliver_and_archive(
            OutboundEmail(
                from_addr=from_addr,
                to=to_addr,
                subject=subj,
                text=payload.text_body or None,
                html=payload.html_body,
                attachments=attachments or None,
            ),
            archive_kind="demo",
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Failed to send system email: {e}",
        ) from e

    return SystemSendResponse(
        ok=True,
        resend_id=delivered.send.resend_id,
        message_id=delivered.send.message_id,
        from_addr=from_addr,
    )
