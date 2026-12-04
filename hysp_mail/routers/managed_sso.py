"""Dedicated managed SSO routes; no legacy JWTs or mailbox keys accepted."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from hysp_mail.auth.managed_service import ManagedServicePrincipal, require_managed_service_identity
from hysp_mail.auth.managed_webmail import (
    SESSION_COOKIE,
    SESSION_COOKIE_PATH,
    ManagedWebmailPrincipal,
    require_managed_webmail_session,
    require_sso_configuration,
)
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.managed_sso import ManagedMailWebSession
from hysp_mail.features.managed_mail.service import ManagedMailError, utcnow
from hysp_mail.features.managed_mail.sso import consume_exchange, mint_exchange

internal_router = APIRouter(prefix="/api/v1/internal/managed-mail", tags=["internal-managed-mail"])
router = APIRouter(prefix="/api/v1/managed-mail/sso", tags=["managed-webmail"])
_db = Depends(get_db)
_principal = Depends(require_managed_service_identity)
_web_session = Depends(require_managed_webmail_session)


class IssueExchangeRequest(BaseModel):
    epoch_id: int = Field(gt=0)
    subject: str = Field(min_length=1, max_length=255)
    return_path: str = Field(min_length=2, max_length=255)


class ConsumeExchangeRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    proof_expires_at: datetime
    nonce: str = Field(min_length=16, max_length=128)
    proof_signature: str = Field(min_length=64, max_length=64)

    @field_validator("proof_expires_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.utcoffset() is None:
            raise ValueError("Proof expiry must include a timezone offset")
        return value


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Referrer-Policy"] = "no-referrer"


@internal_router.post("/resources/{resource_id}/sso-exchanges", status_code=201)
def issue_exchange(
    resource_id: int,
    body: IssueExchangeRequest,
    response: Response,
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, str | int]:
    key, audience, paths = require_sso_configuration()
    try:
        token, row = mint_exchange(
            db,
            principal=principal,
            resource_id=resource_id,
            epoch_id=body.epoch_id,
            subject=body.subject,
            return_path=body.return_path,
            signing_key=key,
            audience=audience,
            allowed_return_paths=paths,
        )
    except ManagedMailError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc
    _no_store(response)
    return {
        "exchange_token": token,
        "exchange_id": str(row.id),
        "expires_at": row.expires_at.isoformat(),
        "audience": row.audience,
        "return_path": row.return_path,
    }


@router.post("/exchange")
def exchange_for_session(body: ConsumeExchangeRequest, request: Request, response: Response, db: Session = _db) -> dict[str, str]:
    key, audience, _paths = require_sso_configuration()
    if request.headers.get("origin") != audience:
        raise HTTPException(status_code=403, detail="Invalid managed webmail origin")
    try:
        _session_token, _session, return_path = consume_exchange(
            db,
            token=body.token,
            proof_expires_at=body.proof_expires_at,
            nonce=body.nonce,
            signature=body.proof_signature,
            signing_key=key,
            audience=audience,
        )
    except ManagedMailError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc
    response.set_cookie(
        key=SESSION_COOKIE,
        value=_session_token,
        max_age=15 * 60,
        path=SESSION_COOKIE_PATH,
        secure=True,
        httponly=True,
        samesite="strict",
    )
    _no_store(response)
    return {"return_path": return_path}


@router.post("/logout")
def logout(
    response: Response,
    db: Session = _db,
    session: ManagedWebmailPrincipal = _web_session,
) -> dict[str, bool]:
    row = db.get(ManagedMailWebSession, session.session_id)
    if row is None:
        raise HTTPException(status_code=401, detail="Invalid managed webmail session")
    row.revoked_at = utcnow()
    db.commit()
    response.delete_cookie(SESSION_COOKIE, path=SESSION_COOKIE_PATH, secure=True, httponly=True, samesite="strict")
    _no_store(response)
    return {"logged_out": True}
