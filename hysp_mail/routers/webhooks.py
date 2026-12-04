"""Webhook endpoints for third-party delivery status callbacks."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.threads.visibility import legacy_message_filter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])
_db = Depends(get_db)

RESEND_STATUS_MAP: dict[str, str] = {
    "email.delivered": "delivered",
    "email.bounced": "bounced",
    "email.complained": "complained",
}


def _verify_resend_signature(raw_body: bytes, signature_header: str | None) -> None:
    settings = get_settings()
    secret = settings.RESEND_WEBHOOK_SECRET
    if not secret:
        logger.warning("RESEND_WEBHOOK_SECRET not configured, skipping verification")
        return

    if not signature_header:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing webhook signature")

    parts: dict[str, str] = {}
    for part in signature_header.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            parts[k.strip()] = v.strip()

    sig = parts.get("v1")
    if not sig:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid signature format")

    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook signature")


@router.post("/resend")
async def handle_resend_webhook(request: Request, db: Session = _db):
    raw_body = await request.body()
    sig = request.headers.get("svix-signature")
    _verify_resend_signature(raw_body, sig)

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON") from None

    event_type = payload.get("type", "")
    new_status = RESEND_STATUS_MAP.get(event_type)
    if not new_status:
        return {"ok": True, "ignored": True}

    data = payload.get("data", {})
    resend_id = data.get("email_id") or data.get("id", "")
    if not resend_id:
        logger.warning("Resend webhook missing email_id in data: %s", event_type)
        return {"ok": True}

    outbound = db.query(MailMessage).filter(MailMessage.resend_id == resend_id, *legacy_message_filter()).first()
    if not outbound:
        logger.info("Resend webhook for unknown resend_id=%s, ignoring", resend_id)
        return {"ok": True}

    terminal = {"bounced", "complained"}
    if outbound.delivery_status in terminal:
        return {"ok": True}

    outbound.delivery_status = new_status
    db.commit()
    logger.info("Resend webhook: message %s delivery_status -> %s", outbound.id, new_status)
    return {"ok": True}
