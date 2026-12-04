"""External API key authentication (bk_ prefix) for agent/bizs inbox access."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from hysp_mail.database.connection import get_db
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_api_key import SCOPE_EMAIL_READ, SCOPE_EMAIL_WRITE, UserApiKey

_db = Depends(get_db)


def _hash_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def get_api_key_user(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    db: Session = _db,
) -> tuple[User, UserApiKey]:
    if not x_api_key or not x_api_key.startswith("bk_"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or invalid API key")

    row = (
        db.query(UserApiKey)
        .filter(
            UserApiKey.key_hash == _hash_key(x_api_key),
            UserApiKey.is_active.is_(True),
        )
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")

    user = db.query(User).filter(User.id == row.user_id, User.is_active.is_(True)).first()
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")

    row.last_used_at = datetime.now(UTC)
    db.commit()
    return user, row


def _require_scope(scopes: list, required: str) -> None:
    if required not in scopes:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"API key missing scope: {required}")


def ext_read_user(
    ctx: Annotated[tuple[User, UserApiKey], Depends(get_api_key_user)],
) -> User:
    user, row = ctx
    _require_scope(list(row.scopes or []), SCOPE_EMAIL_READ)
    return user


def ext_write_user(
    ctx: Annotated[tuple[User, UserApiKey], Depends(get_api_key_user)],
) -> User:
    user, row = ctx
    _require_scope(list(row.scopes or []), SCOPE_EMAIL_WRITE)
    return user


ExtReadUser = Annotated[User, Depends(ext_read_user)]
ExtWriteUser = Annotated[User, Depends(ext_write_user)]
