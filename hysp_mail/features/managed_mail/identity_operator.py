"""Operator lifecycle helpers for managed-mail service identities."""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from hysp_mail.auth.managed_service import hash_service_credential
from hysp_mail.database.models.managed_mail import PlatformServiceIdentity
from hysp_mail.features.managed_mail.policy import MANAGED_MAIL_SCOPES, managed_mail_domain
from hysp_mail.utils.snowflake import generate_snowflake_id

_CREDENTIAL_PREFIX = "bms_"
_CREDENTIAL_VISIBLE_PREFIX_LENGTH = 12
_DOMAIN_LABEL_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_ENVIRONMENT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_IDENTITY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")
_RESOURCE_PREFIX_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")


class IdentityValidationError(ValueError):
    """Raised when operator-supplied identity policy is invalid."""


class IdentityNotFoundError(LookupError):
    """Raised when an operator names an identity that does not exist."""


class IdentityConflictError(ValueError):
    """Raised when an identity lifecycle transition is not allowed."""


@dataclass(frozen=True)
class IssuedCredential:
    """One-time plaintext and its persisted identity."""

    identity: PlatformServiceIdentity
    plaintext: str


def validate_identity_policy(
    *,
    allowed_domain: str,
    scopes: list[str] | tuple[str, ...],
    environment: str | None,
    resource_prefix: str | None,
    supported_domains: set[str],
) -> tuple[str, list[str], str | None, str | None]:
    """Normalize and validate all operator-controlled policy fields."""
    domain = allowed_domain.strip().lower().rstrip(".")
    labels = domain.split(".")
    if not domain or len(domain) > 255 or len(labels) < 2 or any(_DOMAIN_LABEL_RE.fullmatch(label) is None for label in labels):
        raise IdentityValidationError("allowed domain must be a valid DNS domain")
    configured_domains = {item.strip().lower().rstrip(".") for item in supported_domains}
    required_domain = managed_mail_domain()
    if domain != required_domain:
        raise IdentityValidationError(f"managed-mail identities must use {required_domain}")
    if domain not in configured_domains:
        raise IdentityValidationError(f"allowed domain is not configured for this service: {domain}")

    normalized_scopes = sorted({scope.strip().lower() for scope in scopes if scope.strip()})
    if not normalized_scopes:
        raise IdentityValidationError("at least one scope is required")
    invalid_scopes = sorted(set(normalized_scopes) - MANAGED_MAIL_SCOPES)
    if invalid_scopes:
        raise IdentityValidationError(f"unsupported scope(s): {', '.join(invalid_scopes)}")

    normalized_environment = environment.strip().lower() if environment is not None else None
    if not normalized_environment:
        raise IdentityValidationError("environment is required")
    if _ENVIRONMENT_RE.fullmatch(normalized_environment) is None:
        raise IdentityValidationError("environment must use only lowercase letters, digits, '_' or '-'")

    normalized_prefix = resource_prefix.strip() if resource_prefix is not None else None
    if not normalized_prefix:
        normalized_prefix = None
    elif _RESOURCE_PREFIX_RE.fullmatch(normalized_prefix) is None:
        raise IdentityValidationError(
            "resource prefix must be 1-120 characters using letters, digits, '.', '_', ':' or '-'",
        )

    return domain, normalized_scopes, normalized_environment, normalized_prefix


def create_service_identity(
    db: Session,
    *,
    name: str,
    allowed_domain: str,
    scopes: list[str] | tuple[str, ...],
    environment: str | None,
    resource_prefix: str | None,
    supported_domains: set[str],
) -> IssuedCredential:
    """Create an identity and flush it without committing the transaction."""
    normalized_name = name.strip()
    if _IDENTITY_NAME_RE.fullmatch(normalized_name) is None:
        raise IdentityValidationError(
            "name must be 1-120 characters using letters, digits, '.', '_', ':' or '-'",
        )
    if db.query(PlatformServiceIdentity.id).filter(PlatformServiceIdentity.name == normalized_name).first():
        raise IdentityConflictError(f"service identity already exists: {normalized_name}")

    domain, normalized_scopes, normalized_environment, normalized_prefix = validate_identity_policy(
        allowed_domain=allowed_domain,
        scopes=scopes,
        environment=environment,
        resource_prefix=resource_prefix,
        supported_domains=supported_domains,
    )
    plaintext = _new_credential()
    identity = PlatformServiceIdentity(
        id=generate_snowflake_id(),
        name=normalized_name,
        credential_hash=hash_service_credential(plaintext),
        credential_prefix=plaintext[:_CREDENTIAL_VISIBLE_PREFIX_LENGTH],
        scopes=normalized_scopes,
        allowed_domain=domain,
        environment=normalized_environment,
        resource_prefix=normalized_prefix,
        is_active=True,
        revision=1,
        revoked_at=None,
    )
    db.add(identity)
    db.flush()
    return IssuedCredential(identity=identity, plaintext=plaintext)


def rotate_service_identity(
    db: Session,
    *,
    name: str,
    expected_revision: int,
) -> IssuedCredential:
    """Replace an active identity's credential behind a revision fence."""
    identity = _get_identity(db, name, for_update=True)
    if identity.revision != expected_revision:
        raise IdentityConflictError(f"service identity revision changed: {identity.name}")
    if not identity.is_active or identity.revoked_at is not None:
        raise IdentityConflictError(f"service identity is revoked: {identity.name}")

    plaintext = _new_credential()
    identity.credential_hash = hash_service_credential(plaintext)
    identity.credential_prefix = plaintext[:_CREDENTIAL_VISIBLE_PREFIX_LENGTH]
    identity.revision += 1
    db.flush()
    return IssuedCredential(identity=identity, plaintext=plaintext)


def revoke_service_identity(
    db: Session,
    *,
    name: str,
    expected_revision: int,
    now: datetime | None = None,
) -> PlatformServiceIdentity:
    """Revoke one identity behind a revision fence."""
    identity = _get_identity(db, name, for_update=True)
    if identity.revision != expected_revision:
        raise IdentityConflictError(f"service identity revision changed: {identity.name}")
    if not identity.is_active or identity.revoked_at is not None:
        raise IdentityConflictError(f"service identity is already revoked: {identity.name}")
    identity.is_active = False
    identity.revision += 1
    identity.revoked_at = now or datetime.now(UTC)
    db.flush()
    return identity


def list_service_identities(db: Session) -> list[PlatformServiceIdentity]:
    """List identities without exposing credential hashes."""
    return db.query(PlatformServiceIdentity).order_by(PlatformServiceIdentity.created_at, PlatformServiceIdentity.name).all()


def _get_identity(db: Session, name: str, *, for_update: bool = False) -> PlatformServiceIdentity:
    normalized_name = name.strip()
    query = db.query(PlatformServiceIdentity).filter(PlatformServiceIdentity.name == normalized_name)
    if for_update:
        query = query.with_for_update()
    identity = query.first()
    if identity is None:
        raise IdentityNotFoundError(f"service identity not found: {normalized_name}")
    return identity


def _new_credential() -> str:
    return _CREDENTIAL_PREFIX + secrets.token_urlsafe(32)
