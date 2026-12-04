"""Separate managed-webmail authentication; never accepted by the legacy user JWT routes.

Every managed request rechecks the persisted credential, issuer, resource, epoch,
revocation fence, effective restriction and absolute read deadline. The resource
share lock is held through the request transaction, serializing lifecycle changes
with authorization (PostgreSQL). Managed content routes must depend on this
principal, not on get_current_user or the broad mailbox-key authentication.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from hysp_mail.config.settings import Settings, get_settings
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    EPOCH_ACTIVE,
    OWNER_MANAGED_MAILBOX,
    RESOURCE_ACTIVE,
    RESOURCE_READ_ONLY,
    SUSPENSION_ALL,
    AddressRegistry,
    ManagedMailEpoch,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.database.models.managed_sso import ManagedMailWebSession
from hysp_mail.features.managed_mail.policy import managed_mail_domain
from hysp_mail.features.managed_mail.service import effective_restriction

EXCHANGE_TTL_SECONDS = 120
SESSION_TTL_SECONDS = 15 * 60
SESSION_COOKIE = "__Secure-managed_webmail"
SESSION_COOKIE_PATH = "/api/v1/managed-mail"
MANAGED_SURFACE = "managed_webmail"
_TOKEN_RE = re.compile(r"^(msx|mws)_[A-Za-z0-9_-]{43}\.[a-f0-9]{64}$")
_db_session = Depends(get_db)


@dataclass(frozen=True)
class ManagedWebmailPrincipal:
    session_id: int
    issuer: str
    subject: str
    resource_id: int
    epoch_id: int
    audience: str
    surface: str
    restriction: str
    expires_at: datetime


def sso_configuration(settings: Settings) -> tuple[bytes, str, frozenset[str]] | None:
    """Fail closed for incomplete/unsafe settings (no legacy JWT fallback)."""
    if not settings.MANAGED_SSO_ENABLED:
        return None
    key = settings.MANAGED_SSO_SIGNING_KEY
    audience = settings.MANAGED_SSO_AUDIENCE
    parsed = urlsplit(audience)
    redemption_key = settings.MANAGED_SSO_REDEMPTION_HMAC_KEY
    if (
        not key
        or len(key.encode()) < 32
        or not redemption_key
        or len(redemption_key.encode()) < 32
        or redemption_key in {key, settings.JWT_SECRET}
        or key == settings.JWT_SECRET
        or parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or audience != f"https://{parsed.netloc}"
        or not parsed.hostname.isascii()
        or parsed.hostname != parsed.hostname.lower()
    ):
        return None
    paths = settings.MANAGED_SSO_RETURN_PATHS.split(",")
    if not paths or any(not safe_return_path(path) for path in paths):
        return None
    return key.encode(), audience, frozenset(paths)


def safe_return_path(value: str) -> bool:
    """Accept only a literal, canonical, same-origin absolute path."""
    return (
        isinstance(value, str)
        and 1 < len(value) <= 255
        and value.startswith("/")
        and not value.startswith("//")
        and not any(char in value for char in ("\\", "%", "?", "#"))
        and all(32 < ord(char) < 127 for char in value)
        and all(segment not in {".", ".."} for segment in value.split("/"))
    )


def require_sso_configuration() -> tuple[bytes, str, frozenset[str]]:
    config = sso_configuration(get_settings())
    if config is None:
        raise HTTPException(status_code=503, detail="Managed webmail is unavailable")
    return config


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def issue_token(prefix: str, signing_key: bytes) -> str:
    raw = f"{prefix}_{secrets.token_urlsafe(32)}"
    signature = hmac.new(signing_key, raw.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{raw}.{signature}"


def valid_token(token: str, prefix: str, signing_key: bytes) -> bool:
    if len(token) != 112 or _TOKEN_RE.fullmatch(token) is None or not token.startswith(f"{prefix}_"):
        return False
    raw, signature = token.rsplit(".", 1)
    expected = hmac.new(signing_key, raw.encode("ascii"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _resource_prefix_matches(prefix: str, ref: str) -> bool:
    suffix = ref[len(prefix) :] if ref.startswith(prefix) else None
    return suffix is not None and (not suffix or prefix[-1] in "._:-" or suffix[0] in "._:-")


def current_managed_resource(
    db: Session,
    *,
    resource_id: int,
    epoch_id: int,
    service_identity_id: int,
    issuer: str,
    subject: str,
    revocation_version: int,
    identity_revision: int,
    now: datetime,
    lock: bool = True,
) -> tuple[ManagedMailResource, str] | None:
    """Recheck current authority, holding the resource lock until transaction end.

    A lifecycle transition acquires the same row exclusively; it cannot interleave
    with issuing or consuming an exchange or a managed read. The service identity
    is checked after the resource (never the reverse). A past epoch always fails.
    """
    query = db.query(ManagedMailResource).filter(ManagedMailResource.id == resource_id).populate_existing()
    resource = (query.with_for_update(read=True) if lock else query).first()
    if (
        resource is None
        or resource.current_epoch_id != epoch_id
        or resource.service_identity_id != service_identity_id
        or resource.beneficiary_ref != subject
        or resource.sso_revocation_version != revocation_version
        or resource.lifecycle_state not in {RESOURCE_ACTIVE, RESOURCE_READ_ONLY}
        or resource.read_access_until is None
        or as_utc(resource.read_access_until) <= now
    ):
        return None
    restriction = effective_restriction(resource, now=now)
    if restriction == SUSPENSION_ALL:
        return None
    epoch = (
        db.query(ManagedMailEpoch).filter(ManagedMailEpoch.id == epoch_id, ManagedMailEpoch.resource_id == resource_id).populate_existing().first()
    )
    identity = (
        db.query(PlatformServiceIdentity)
        .filter(PlatformServiceIdentity.id == service_identity_id)
        .populate_existing()
        .with_for_update(read=True)
        .first()
    )
    registry = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == resource.normalized_address).populate_existing().first()
    if (
        registry is None
        or registry.state != ADDRESS_ASSIGNED
        or registry.owner_kind != OWNER_MANAGED_MAILBOX
        or registry.address_kind != "managed"
        or registry.owner_ref != str(resource.id)
        or registry.managed_resource_ref != resource.platform_resource_ref
        or registry.source_ref != resource.platform_resource_ref
        or registry.service_identity_id != service_identity_id
        or registry.beneficiary_ref != subject
        or registry.organization_ref != resource.organization_ref
        or epoch is None
        or epoch.state != EPOCH_ACTIVE
        or epoch.beneficiary_ref != subject
        or identity is None
        or not identity.is_active
        or identity.revoked_at is not None
        or identity.revision != identity_revision
        or identity.name != issuer
        or identity.environment != get_settings().ENVIRONMENT
        or identity.allowed_domain != managed_mail_domain()
        or "managed-mail:sso" not in (identity.scopes or [])
        or resource.normalized_address.rsplit("@", 1)[-1] != managed_mail_domain()
        or (identity.resource_prefix is not None and not _resource_prefix_matches(identity.resource_prefix, resource.platform_resource_ref))
    ):
        return None
    return resource, restriction


def require_managed_webmail_session(request: Request, db: Session = _db_session) -> ManagedWebmailPrincipal:
    """Request dependency for *only* the managed webmail surface."""
    key, audience, _paths = require_sso_configuration()
    token = request.cookies.get(SESSION_COOKIE, "")
    invalid = HTTPException(status_code=401, detail="Invalid managed webmail session")
    if not valid_token(token, "mws", key):
        raise invalid
    # Browser origin is mandatory for mutations. GET is protected by SameSite;
    # managed handlers must keep safe HTTP methods side-effect-free.
    if request.method not in {"GET", "HEAD", "OPTIONS"} and request.headers.get("origin") != audience:
        raise HTTPException(status_code=403, detail="Invalid managed webmail origin")
    session = db.query(ManagedMailWebSession).filter(ManagedMailWebSession.token_hash == token_hash(token)).populate_existing().first()
    now = datetime.now(UTC)
    if (
        session is None
        or session.revoked_at is not None
        or as_utc(session.expires_at) <= now
        or session.audience != audience
        or session.surface != MANAGED_SURFACE
    ):
        raise invalid
    current = current_managed_resource(
        db,
        resource_id=session.resource_id,
        epoch_id=session.epoch_id,
        service_identity_id=session.service_identity_id,
        issuer=session.issuer,
        subject=session.subject,
        revocation_version=session.revocation_version,
        identity_revision=session.identity_revision,
        now=now,
    )
    if current is None:
        raise invalid
    return ManagedWebmailPrincipal(
        session_id=session.id,
        issuer=session.issuer,
        subject=session.subject,
        resource_id=session.resource_id,
        epoch_id=session.epoch_id,
        audience=session.audience,
        surface=session.surface,
        restriction=current[1],
        expires_at=as_utc(session.expires_at),
    )
