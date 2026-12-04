"""Scoped authentication for the managed-mail control plane."""

from __future__ import annotations

import hmac
from dataclasses import dataclass

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from hysp_mail.auth.api_key import hash_api_key
from hysp_mail.auth.deps import security
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.managed_mail import PlatformServiceIdentity


@dataclass(frozen=True)
class ManagedServicePrincipal:
    identity_id: int
    name: str
    scopes: frozenset[str]
    allowed_domain: str
    resource_prefix: str | None
    identity_revision: int | None = None
    credential_hash: str | None = None


def hash_service_credential(plaintext: str) -> str:
    return hash_api_key(plaintext)


_bearer_credentials = Depends(security)
_db_session = Depends(get_db)


def require_managed_service_identity(
    credentials: HTTPAuthorizationCredentials | None = _bearer_credentials,
    db: Session = _db_session,
) -> ManagedServicePrincipal:
    """Authenticate a hash-only bearer credential without any admin-key fallback."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid service credential")

    digest = hash_service_credential(credentials.credentials)
    row = db.query(PlatformServiceIdentity).filter(PlatformServiceIdentity.credential_hash == digest).first()
    settings = get_settings()
    if (
        row is None
        or not row.is_active
        or row.revoked_at is not None
        or row.environment != settings.ENVIRONMENT
        or not hmac.compare_digest(row.credential_hash, digest)
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid service credential")
    return ManagedServicePrincipal(
        identity_id=row.id,
        name=row.name,
        scopes=frozenset(str(scope) for scope in (row.scopes or [])),
        allowed_domain=row.allowed_domain,
        resource_prefix=row.resource_prefix,
        identity_revision=row.revision,
        credential_hash=digest,
    )


def assert_current_service_identity(db: Session, principal: ManagedServicePrincipal, scope: str) -> PlatformServiceIdentity:
    """Recheck the authenticated credential under a row lock before a scoped operation.

    Authentication runs before route code, so a credential can rotate while the
    request waits on a resource lock. Call this after that lock, in the same
    transaction as the operation; do not trust the earlier identity snapshot.
    """
    row = (
        db.query(PlatformServiceIdentity)
        .filter(PlatformServiceIdentity.id == principal.identity_id)
        .populate_existing()
        .with_for_update(read=True)
        .one_or_none()
    )
    if (
        row is None
        or not row.is_active
        or row.revoked_at is not None
        or row.environment != get_settings().ENVIRONMENT
        or row.name != principal.name
        or row.allowed_domain != principal.allowed_domain
        or row.resource_prefix != principal.resource_prefix
        or principal.identity_revision is None
        or principal.credential_hash is None
        or row.revision != principal.identity_revision
        or not hmac.compare_digest(row.credential_hash, principal.credential_hash)
        or scope not in (row.scopes or [])
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Service identity scope denied")
    return row


def require_managed_scope(principal: ManagedServicePrincipal, scope: str) -> None:
    if scope not in principal.scopes:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Service identity scope denied")
