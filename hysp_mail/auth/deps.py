from __future__ import annotations

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from hysp_mail.auth.jwt_utils import decode_token
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.user import User

IMPERSONATE_USER_ID_HEADER = "X-Impersonate-User-Id"

security = HTTPBearer(auto_error=False)

_bearer_credentials = Depends(security)
_db_session = Depends(get_db)


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = _bearer_credentials,
    db: Session = _db_session,
) -> User:
    if creds is None or creds.scheme.lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    payload = decode_token(creds.credentials)
    if not payload or "sub" not in payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    user = db.query(User).filter(User.id == user_id, User.is_active.is_(True)).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


def get_impersonate_user_id(
    x_impersonate_user_id: str | None = Header(default=None, alias=IMPERSONATE_USER_ID_HEADER),
) -> int | None:
    if x_impersonate_user_id is None or not str(x_impersonate_user_id).strip():
        return None
    try:
        return int(str(x_impersonate_user_id).strip())
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid impersonate user id")


def get_effective_user(
    current: User = Depends(get_current_user),
    impersonate_id: int | None = Depends(get_impersonate_user_id),
    db: Session = _db_session,
) -> User:
    """JWT user, or grantor when a valid delegation exists for the impersonation header."""
    if impersonate_id is None:
        return current
    if impersonate_id == current.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cannot impersonate yourself")
    grantor = db.query(User).filter(User.id == impersonate_id, User.is_active.is_(True)).first()
    if not grantor:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    delegation = (
        db.query(AccountDelegation)
        .filter(
            AccountDelegation.grantor_user_id == grantor.id,
            AccountDelegation.delegate_user_id == current.id,
        )
        .first()
    )
    if not delegation:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Delegation not granted")
    return grantor


def reject_impersonation_header(
    impersonate_id: int | None = Depends(get_impersonate_user_id),
) -> None:
    if impersonate_id is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Exit impersonation before using this feature",
        )
