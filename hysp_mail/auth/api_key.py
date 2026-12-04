"""API key generation and persistence for user_api_keys."""

from __future__ import annotations

import hashlib
import secrets

from sqlalchemy.orm import Session

from hysp_mail.database.models.user_api_key import (
    DEFAULT_EMAIL_SCOPES,
    MANUAL_EMAIL_SCOPES,
    SOURCE_MANUAL,
    SOURCE_PROVISION,
    UserApiKey,
)
from hysp_mail.utils.snowflake import generate_snowflake_id


def hash_api_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def create_user_api_key(
    db: Session,
    user_id: int,
    *,
    name: str = "Default",
    source: str = SOURCE_PROVISION,
    scopes: list[str] | None = None,
) -> str:
    """Create a new bk_ key for the user and return the plaintext.

    Manual keys also keep the plaintext so the owner can copy it later.
    Provision keys store only the hash.
    """
    if source not in {SOURCE_PROVISION, SOURCE_MANUAL}:
        raise ValueError(f"Unknown API key source: {source}")
    if scopes is None:
        scopes = list(MANUAL_EMAIL_SCOPES if source == SOURCE_MANUAL else DEFAULT_EMAIL_SCOPES)
    plaintext = "bk_" + secrets.token_urlsafe(32)
    db.add(
        UserApiKey(
            id=generate_snowflake_id(),
            user_id=user_id,
            key_hash=hash_api_key(plaintext),
            key_prefix=plaintext[:12],
            key_secret=plaintext if source == SOURCE_MANUAL else None,
            name=name,
            scopes=list(scopes),
            source=source,
            is_active=True,
        )
    )
    db.flush()
    return plaintext


def rotate_user_api_keys(db: Session, user_id: int) -> str:
    """Replace provision keys for the user and mint a new one.

    Manual keys (menu bar and other user-created keys) are left in place.
    """
    db.query(UserApiKey).filter(
        UserApiKey.user_id == user_id,
        UserApiKey.source == SOURCE_PROVISION,
    ).delete(synchronize_session=False)
    db.flush()
    return create_user_api_key(db, user_id, source=SOURCE_PROVISION)
