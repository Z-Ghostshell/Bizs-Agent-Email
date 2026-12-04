"""User email forwarding settings: set address, verify, manage."""

from __future__ import annotations

import logging
import random
import string
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from hysp_mail.auth.deps import get_current_user
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.system_outbound_operation_log import (
    OPERATION_VERIFICATION,
    TRIGGER_RESEND_VERIFICATION,
    TRIGGER_SET_FORWARDING,
)
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_forward_settings import FORWARD_CODE_TTL_MINUTES, UserForwardSettings
from hysp_mail.features.mailing.send import OutboundEmail
from hysp_mail.features.maintenance.system_log import SystemOutboundContext, deliver_system_outbound
from hysp_mail.protocol.addressing import InvalidAddressError, canonicalize_address
from hysp_mail.utils.snowflake import generate_snowflake_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/settings/forwarding", tags=["forwarding"])

_db_session = Depends(get_db)
_current_user = Depends(get_current_user)

# Minimum seconds between resend-code requests
_RESEND_COOLDOWN_SECONDS = 60


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


class ForwardingSetRequest(BaseModel):
    email: EmailStr


class ForwardingVerifyRequest(BaseModel):
    code: str


class ForwardingOut(BaseModel):
    forward_email: str
    is_verified: bool
    # Do not expose the raw code; only surface what the UI needs
    code_expires_at: datetime | None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _generate_code(length: int = 6) -> str:
    return "".join(random.choices(string.digits, k=length))


def _send_verification_email(
    db: Session,
    *,
    from_addr: str,
    to_addr: str,
    code: str,
    user: User,
    domain: str,
    trigger: str,
) -> None:
    body = (
        f"You are setting up mail forwarding for {user.email} to this address.\n\n"
        f"Verification code: {code}\n\n"
        f"This code expires in {FORWARD_CODE_TTL_MINUTES} minutes.\n\n"
        f"If you did not request this, please ignore this email."
    )
    ctx = SystemOutboundContext(
        operation=OPERATION_VERIFICATION,
        trigger=trigger,
        user_id=user.id,
        user_email=user.email,
        destination_email=to_addr,
    )
    deliver_system_outbound(
        db,
        OutboundEmail(
            from_addr=from_addr,
            to=to_addr,
            subject=f"Verify your mail forwarding [{code}]",
            text=body,
        ),
        archive_kind="verification",
        ctx=ctx,
        system_domain=domain,
    )


def _forward_from_addr(settings) -> str:
    """The verified sender address used for system emails (verification codes, forwards)."""
    # Use MAIL_FROM if configured, otherwise fall back to noreply@<group domain>
    if settings.MAIL_FROM.strip():
        return settings.MAIL_FROM.strip()
    return f"Hysp Mail <noreply@{settings.MAIL_GROUP_DOMAIN}>"


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("", response_model=ForwardingOut | None)
def get_forwarding(
    db: Session = _db_session,
    user: User = _current_user,
) -> ForwardingOut | None:
    """Return the current forwarding configuration for the authenticated user."""
    cfg = db.query(UserForwardSettings).filter(UserForwardSettings.user_id == user.id).first()
    if not cfg:
        return None
    return ForwardingOut(
        forward_email=cfg.forward_email,
        is_verified=cfg.is_verified,
        code_expires_at=cfg.code_expires_at,
    )


@router.post("", response_model=ForwardingOut, status_code=status.HTTP_200_OK)
def set_forwarding(
    body: ForwardingSetRequest,
    db: Session = _db_session,
    user: User = _current_user,
) -> ForwardingOut:
    """Set or update the forwarding address. Triggers a verification code email."""
    settings = get_settings()
    from_addr = _forward_from_addr(settings)

    try:
        target_email = canonicalize_address(str(body.email))
    except InvalidAddressError as exc:
        raise HTTPException(status_code=400, detail="Invalid email address") from exc

    # Refuse forwarding to the same mailbox (no-op and potential loop)
    if target_email == user.email:
        raise HTTPException(status_code=400, detail="Cannot forward to the same mailbox address")

    code = _generate_code()
    expires_at = datetime.now(UTC) + timedelta(minutes=FORWARD_CODE_TTL_MINUTES)

    cfg = db.query(UserForwardSettings).filter(UserForwardSettings.user_id == user.id).first()
    if cfg is None:
        cfg = UserForwardSettings(
            id=generate_snowflake_id(),
            user_id=user.id,
            forward_email=target_email,
            is_verified=False,
            verification_code=code,
            code_expires_at=expires_at,
        )
        db.add(cfg)
    else:
        # Changing the address resets verification
        cfg.forward_email = target_email
        cfg.is_verified = False
        cfg.verification_code = code
        cfg.code_expires_at = expires_at

    db.commit()
    db.refresh(cfg)

    try:
        _send_verification_email(
            db,
            from_addr=from_addr,
            to_addr=target_email,
            code=code,
            user=user,
            domain=settings.MAIL_GROUP_DOMAIN,
            trigger=TRIGGER_SET_FORWARDING,
        )
        db.commit()
    except Exception:
        db.commit()
        logger.exception("Failed to send verification code to %s", target_email)
        raise HTTPException(status_code=502, detail="Failed to send verification email. Please try again.")

    return ForwardingOut(
        forward_email=cfg.forward_email,
        is_verified=cfg.is_verified,
        code_expires_at=cfg.code_expires_at,
    )


@router.post("/verify", response_model=ForwardingOut)
def verify_forwarding(
    body: ForwardingVerifyRequest,
    db: Session = _db_session,
    user: User = _current_user,
) -> ForwardingOut:
    """Submit the verification code to activate forwarding."""
    cfg = db.query(UserForwardSettings).filter(UserForwardSettings.user_id == user.id).first()
    if not cfg:
        raise HTTPException(status_code=404, detail="No forwarding configuration found. Set an address first.")

    if cfg.is_verified:
        return ForwardingOut(
            forward_email=cfg.forward_email,
            is_verified=True,
            code_expires_at=None,
        )

    if not cfg.verification_code or not cfg.code_expires_at:
        raise HTTPException(status_code=400, detail="No pending verification. Request a new code first.")

    if datetime.now(UTC) > cfg.code_expires_at:
        raise HTTPException(status_code=400, detail="Verification code has expired. Request a new one.")

    if cfg.verification_code != body.code.strip():
        raise HTTPException(status_code=400, detail="Invalid verification code.")

    cfg.is_verified = True
    cfg.verification_code = None
    cfg.code_expires_at = None
    db.commit()
    db.refresh(cfg)

    logger.info("User %s activated forwarding to %s", user.email, cfg.forward_email)
    return ForwardingOut(
        forward_email=cfg.forward_email,
        is_verified=cfg.is_verified,
        code_expires_at=cfg.code_expires_at,
    )


@router.post("/resend-code", response_model=ForwardingOut)
def resend_code(
    db: Session = _db_session,
    user: User = _current_user,
) -> ForwardingOut:
    """Resend the verification code. Rate-limited to once per 60 seconds."""
    settings = get_settings()
    from_addr = _forward_from_addr(settings)

    cfg = db.query(UserForwardSettings).filter(UserForwardSettings.user_id == user.id).first()
    if not cfg:
        raise HTTPException(status_code=404, detail="No forwarding configuration found. Set an address first.")

    if cfg.is_verified:
        raise HTTPException(status_code=400, detail="Forwarding is already verified.")

    # Rate-limit: refuse if the previous code was issued less than 60 seconds ago
    if cfg.code_expires_at:
        issued_at = cfg.code_expires_at - timedelta(minutes=FORWARD_CODE_TTL_MINUTES)
        elapsed = (datetime.now(UTC) - issued_at).total_seconds()
        if elapsed < _RESEND_COOLDOWN_SECONDS:
            wait = int(_RESEND_COOLDOWN_SECONDS - elapsed) + 1
            raise HTTPException(
                status_code=429,
                detail=f"Please wait {wait} seconds before requesting a new code.",
            )

    code = _generate_code()
    expires_at = datetime.now(UTC) + timedelta(minutes=FORWARD_CODE_TTL_MINUTES)
    cfg.verification_code = code
    cfg.code_expires_at = expires_at
    db.commit()

    try:
        _send_verification_email(
            db,
            from_addr=from_addr,
            to_addr=cfg.forward_email,
            code=code,
            user=user,
            domain=settings.MAIL_GROUP_DOMAIN,
            trigger=TRIGGER_RESEND_VERIFICATION,
        )
        db.commit()
    except Exception:
        db.commit()
        logger.exception("Failed to resend verification code to %s", cfg.forward_email)
        raise HTTPException(status_code=502, detail="Failed to send verification email. Please try again.")

    db.refresh(cfg)
    return ForwardingOut(
        forward_email=cfg.forward_email,
        is_verified=cfg.is_verified,
        code_expires_at=cfg.code_expires_at,
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_forwarding(
    db: Session = _db_session,
    user: User = _current_user,
) -> Response:
    """Remove the forwarding configuration."""
    cfg = db.query(UserForwardSettings).filter(UserForwardSettings.user_id == user.id).first()
    if not cfg:
        raise HTTPException(status_code=404, detail="No forwarding configuration found.")
    db.delete(cfg)
    db.commit()
    logger.info("User %s removed forwarding configuration", user.email)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
