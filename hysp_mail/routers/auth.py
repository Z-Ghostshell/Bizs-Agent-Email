from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from hysp_mail.auth.deps import get_current_user
from hysp_mail.auth.jwt_utils import create_access_token
from hysp_mail.auth.login_tokens import exchange_login_token
from hysp_mail.auth.passwords import get_password_hash, verify_password
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.user import User
from hysp_mail.protocol.addressing import (
    InvalidAddressError,
    canonicalize_or_legacy_address,
)
from hysp_mail.schemas.auth import ChangePasswordRequest, ExchangeTokenRequest, LoginRequest, LoginResponse, UserOut

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_db_session = Depends(get_db)
_current_user = Depends(get_current_user)


@router.post("/exchange-token", response_model=LoginResponse)
def exchange_token(payload: ExchangeTokenRequest, db: Session = _db_session) -> LoginResponse:
    user = exchange_login_token(db, payload.token)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired login token")
    settings = get_settings()
    token = create_access_token({"sub": str(user.id)})
    return LoginResponse(
        access_token=token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserOut(id=str(user.id), email=user.email, name=user.name, role=user.role),
    )


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, db: Session = _db_session) -> LoginResponse:
    settings = get_settings()
    try:
        email = canonicalize_or_legacy_address(str(payload.email))
    except InvalidAddressError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        ) from exc
    user = db.query(User).filter(User.email == email).first()
    if not user or user.hashed_password is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Mailbox login not enabled")
    if not verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    user.last_login_at = datetime.now(UTC)
    db.commit()
    token = create_access_token({"sub": str(user.id)})
    return LoginResponse(
        access_token=token,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserOut(id=str(user.id), email=user.email, name=user.name, role=user.role),
    )


@router.get("/me", response_model=UserOut)
def me(user: User = _current_user) -> UserOut:
    return UserOut(id=str(user.id), email=user.email, name=user.name, role=user.role)


@router.post("/change-password")
def change_password(
    payload: ChangePasswordRequest,
    db: Session = _db_session,
    user: User = _current_user,
) -> dict[str, str]:
    if user.hashed_password is None or not verify_password(payload.current_password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid current password")
    user.hashed_password = get_password_hash(payload.new_password)
    db.commit()
    return {"detail": "Password updated"}
