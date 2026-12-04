from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from hysp_mail.database.models.login_exchange_token import LoginExchangeToken
from hysp_mail.database.models.user import User
from hysp_mail.utils.snowflake import generate_snowflake_id

LOGIN_TOKEN_TTL_SECONDS = 120


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mint_login_exchange_token(db: Session, user_id: int) -> str:
    """Create a single-use login token valid for a short window."""
    plain = secrets.token_urlsafe(32)
    row = LoginExchangeToken(
        id=generate_snowflake_id(),
        token_hash=_hash_token(plain),
        user_id=user_id,
        expires_at=datetime.now(UTC) + timedelta(seconds=LOGIN_TOKEN_TTL_SECONDS),
    )
    db.add(row)
    db.flush()
    return plain


def exchange_login_token(db: Session, token: str) -> User | None:
    """Validate and consume a login exchange token; return the user or None."""
    now = datetime.now(UTC)
    token_hash = _hash_token(token.strip())
    row = (
        db.query(LoginExchangeToken)
        .filter(
            LoginExchangeToken.token_hash == token_hash,
            LoginExchangeToken.used_at.is_(None),
            LoginExchangeToken.expires_at >= now,
        )
        .first()
    )
    if row is None:
        return None
    user = db.query(User).filter(User.id == row.user_id, User.is_active.is_(True)).first()
    if user is None:
        return None
    row.used_at = now
    user.last_login_at = now
    db.commit()
    return user
