"""User-created API keys for personal tools such as the Bizs Agent Mail menu bar."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.responses import Response

from hysp_mail.auth.api_key import create_user_api_key, hash_api_key
from hysp_mail.auth.deps import get_current_user, reject_impersonation_header
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_api_key import (
    DEFAULT_EMAIL_SCOPES,
    MANUAL_EMAIL_SCOPES,
    MAX_MANUAL_API_KEYS,
    SOURCE_MANUAL,
    UserApiKey,
)

router = APIRouter(
    prefix="/api/v1/settings/api-keys",
    tags=["settings-api-keys"],
    dependencies=[Depends(reject_impersonation_header)],
)

_db_session = Depends(get_db)
_current_user = Depends(get_current_user)


class CreateManualApiKeyRequest(BaseModel):
    name: str = Field(default="Bizs Agent Mail", max_length=80)
    can_send: bool = False


class ManualApiKeyOut(BaseModel):
    id: str
    name: str
    key_prefix: str
    api_key: str | None = None
    scopes: list[str]
    created_at: datetime
    last_used_at: datetime | None = None


def _out(row: UserApiKey) -> ManualApiKeyOut:
    return ManualApiKeyOut(
        id=str(row.id),
        name=row.name,
        key_prefix=row.key_prefix,
        api_key=row.key_secret,
        scopes=list(row.scopes or []),
        created_at=row.created_at,
        last_used_at=row.last_used_at,
    )


def _manual_keys(db: Session, user_id: int) -> list[UserApiKey]:
    return (
        db.query(UserApiKey)
        .filter(
            UserApiKey.user_id == user_id,
            UserApiKey.source == SOURCE_MANUAL,
            UserApiKey.is_active.is_(True),
        )
        .order_by(UserApiKey.created_at.asc())
        .all()
    )


@router.get("", response_model=list[ManualApiKeyOut])
def list_manual_api_keys(
    db: Session = _db_session,
    user: User = _current_user,
) -> list[ManualApiKeyOut]:
    return [_out(row) for row in _manual_keys(db, user.id)]


@router.post("", response_model=ManualApiKeyOut, status_code=status.HTTP_201_CREATED)
def create_manual_api_key(
    body: CreateManualApiKeyRequest,
    db: Session = _db_session,
    user: User = _current_user,
) -> ManualApiKeyOut:
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Name is required")
    count = (
        db.query(func.count())
        .select_from(UserApiKey)
        .filter(
            UserApiKey.user_id == user.id,
            UserApiKey.source == SOURCE_MANUAL,
            UserApiKey.is_active.is_(True),
        )
        .scalar()
    )
    if count is not None and int(count) >= MAX_MANUAL_API_KEYS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum {MAX_MANUAL_API_KEYS} personal API keys allowed",
        )
    scopes = list(DEFAULT_EMAIL_SCOPES if body.can_send else MANUAL_EMAIL_SCOPES)
    plaintext = create_user_api_key(
        db,
        user.id,
        name=name,
        source=SOURCE_MANUAL,
        scopes=scopes,
    )
    db.commit()
    row = db.query(UserApiKey).filter(UserApiKey.key_hash == hash_api_key(plaintext)).one()
    return _out(row)


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_manual_api_key(
    key_id: str,
    db: Session = _db_session,
    user: User = _current_user,
) -> Response:
    try:
        kid = int(key_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
    row = (
        db.query(UserApiKey)
        .filter(
            UserApiKey.id == kid,
            UserApiKey.user_id == user.id,
            UserApiKey.source == SOURCE_MANUAL,
            UserApiKey.is_active.is_(True),
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
    row.is_active = False
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
