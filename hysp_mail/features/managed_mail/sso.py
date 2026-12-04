"""Single-use managed SSO exchange, separate from legacy user authentication.

Marketplace must authenticate its beneficiary *before* issuance and sign an
independent redemption proof *after* beneficiary authentication in the browser.
Neither a leaked exchange URL nor the machine credential alone is a webmail
session. The proof is scoped to the token hash and all immutable bindings.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from hysp_mail.auth.managed_service import ManagedServicePrincipal
from hysp_mail.auth.managed_webmail import (
    EXCHANGE_TTL_SECONDS,
    MANAGED_SURFACE,
    SESSION_TTL_SECONDS,
    as_utc,
    current_managed_resource,
    issue_token,
    safe_return_path,
    token_hash,
    valid_token,
)
from hysp_mail.config.settings import get_settings
from hysp_mail.database.models.managed_mail import ManagedMailResource, PlatformServiceIdentity
from hysp_mail.database.models.managed_sso import ManagedMailSSOExchange, ManagedMailWebSession
from hysp_mail.features.managed_mail.policy import SSO_SCOPE, managed_mail_domain
from hysp_mail.features.managed_mail.service import ManagedMailError
from hysp_mail.utils.snowflake import generate_snowflake_id

_REDEMPTION_WINDOW = timedelta(seconds=60)
_PROOF_RE = re.compile(r"^[a-f0-9]{64}$")


def _invalid() -> ManagedMailError:
    return ManagedMailError(401, "invalid_exchange", "Invalid or expired exchange")


def _canonical_proof(
    exchange: ManagedMailSSOExchange,
    *,
    proof_expires_at: datetime,
    nonce: str,
) -> bytes:
    return json.dumps(
        {
            "version": 1,
            "token_hash": exchange.token_hash,
            "issuer": exchange.issuer,
            "subject": exchange.subject,
            "resource_id": str(exchange.resource_id),
            "epoch_id": str(exchange.epoch_id),
            "audience": exchange.audience,
            "return_path": exchange.return_path,
            "proof_expires_at": as_utc(proof_expires_at).isoformat(timespec="seconds"),
            "nonce": nonce,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode()


def _validate_proof(
    exchange: ManagedMailSSOExchange,
    *,
    proof_expires_at: datetime,
    nonce: str,
    signature: str,
    now: datetime,
) -> None:
    if (
        proof_expires_at.utcoffset() is None
        or as_utc(proof_expires_at) <= now
        or as_utc(proof_expires_at) > now + _REDEMPTION_WINDOW
        or proof_expires_at.microsecond != 0
        or len(nonce) < 16
        or len(nonce) > 128
        or not nonce.isascii()
        or not nonce.isalnum()
        or _PROOF_RE.fullmatch(signature) is None
    ):
        raise _invalid()
    key = get_settings().MANAGED_SSO_REDEMPTION_HMAC_KEY.encode()
    expected = hmac.new(key, _canonical_proof(exchange, proof_expires_at=proof_expires_at, nonce=nonce), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise _invalid()


def mint_exchange(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    resource_id: int,
    epoch_id: int,
    subject: str,
    return_path: str,
    signing_key: bytes,
    audience: str,
    allowed_return_paths: frozenset[str],
) -> tuple[str, ManagedMailSSOExchange]:
    """Issue only for the current beneficiary using a scoped service identity.

    Marketplace is the beneficiary authorization authority. The service identity
    is separately scoped; Mail repeats its exact persisted resource/epoch match.
    """
    if SSO_SCOPE not in principal.scopes or principal.allowed_domain != managed_mail_domain():
        raise ManagedMailError(403, "sso_scope_denied", "Managed SSO scope denied")
    if not subject or len(subject) > 255 or not safe_return_path(return_path) or return_path not in allowed_return_paths:
        raise ManagedMailError(422, "invalid_exchange_binding", "Invalid managed SSO binding")
    now = datetime.now(UTC)
    # Read the identity again: a credential revoked during this request must not mint a session.
    resource = db.query(ManagedMailResource).filter(ManagedMailResource.id == resource_id).populate_existing().with_for_update(read=True).first()
    if resource is None or resource.current_epoch_id != epoch_id or resource.beneficiary_ref != subject:
        raise ManagedMailError(404, "resource_not_found", "Managed mailbox not found")
    # Always recheck after locking the resource. The service credential may have
    # been rotated or revoked after the initial request authentication query.
    identity = (
        db.query(PlatformServiceIdentity)
        .filter(PlatformServiceIdentity.id == principal.identity_id)
        .populate_existing()
        .with_for_update(read=True)
        .first()
    )
    if (
        identity is None
        or identity.name != principal.name
        or SSO_SCOPE not in (identity.scopes or [])
        or principal.identity_revision is None
        or principal.credential_hash is None
        or identity.revision != principal.identity_revision
        or not hmac.compare_digest(identity.credential_hash, principal.credential_hash)
    ):
        raise ManagedMailError(403, "sso_scope_denied", "Managed SSO scope denied")
    if identity.resource_prefix is not None:
        prefix = identity.resource_prefix
        suffix = resource.platform_resource_ref[len(prefix) :] if resource.platform_resource_ref.startswith(prefix) else None
        if suffix is None or (suffix and prefix[-1] not in "._:-" and suffix[0] not in "._:-"):
            raise ManagedMailError(404, "resource_not_found", "Managed mailbox not found")
    current = current_managed_resource(
        db,
        resource_id=resource_id,
        epoch_id=epoch_id,
        service_identity_id=principal.identity_id,
        issuer=principal.name,
        subject=subject,
        revocation_version=resource.sso_revocation_version,
        identity_revision=identity.revision,
        now=now,
        lock=False,
    )
    if current is None:
        raise ManagedMailError(404, "resource_not_found", "Managed mailbox not found")
    token = issue_token("msx", signing_key)
    exchange = ManagedMailSSOExchange(
        id=generate_snowflake_id(),
        token_hash=token_hash(token),
        service_identity_id=principal.identity_id,
        issuer=identity.name,
        subject=subject,
        resource_id=resource_id,
        epoch_id=epoch_id,
        audience=audience,
        return_path=return_path,
        revocation_version=resource.sso_revocation_version,
        identity_revision=identity.revision,
        expires_at=now + timedelta(seconds=EXCHANGE_TTL_SECONDS),
    )
    db.add(exchange)
    db.commit()
    return token, exchange


def consume_exchange(
    db: Session,
    *,
    token: str,
    proof_expires_at: datetime,
    nonce: str,
    signature: str,
    signing_key: bytes,
    audience: str,
) -> tuple[str, ManagedMailWebSession, str]:
    """Consume via a conditional UPDATE and commit the session atomically.

    On PostgreSQL the UPDATE owns the exchange-row lock. The resource shared lock
    is taken first via the exchange snapshot, so lifecycle exclusive locks cannot
    race an accepted exchange. Used tokens and unknown tokens fail identically.
    """
    if not valid_token(token, "msx", signing_key):
        raise _invalid()
    digest = token_hash(token)
    snapshot = db.query(ManagedMailSSOExchange).filter(ManagedMailSSOExchange.token_hash == digest).first()
    now = datetime.now(UTC)
    config = get_settings().MANAGED_SSO_RETURN_PATHS.split(",")
    if snapshot is None or snapshot.audience != audience or not safe_return_path(snapshot.return_path) or snapshot.return_path not in config:
        raise _invalid()
    # Read the resource under a shared lock before the exchange-row lock. This is
    # the same lock order as issuance and lifecycle transitions (resource first).
    current = current_managed_resource(
        db,
        resource_id=snapshot.resource_id,
        epoch_id=snapshot.epoch_id,
        service_identity_id=snapshot.service_identity_id,
        issuer=snapshot.issuer,
        subject=snapshot.subject,
        revocation_version=snapshot.revocation_version,
        identity_revision=snapshot.identity_revision,
        now=now,
    )
    if current is None:
        raise _invalid()
    _validate_proof(snapshot, proof_expires_at=proof_expires_at, nonce=nonce, signature=signature, now=now)
    proof_hash = hashlib.sha256(_canonical_proof(snapshot, proof_expires_at=proof_expires_at, nonce=nonce)).hexdigest()
    consumed = db.execute(
        update(ManagedMailSSOExchange)
        .where(
            ManagedMailSSOExchange.id == snapshot.id,
            ManagedMailSSOExchange.consumed_at.is_(None),
            ManagedMailSSOExchange.expires_at > now,
            ManagedMailSSOExchange.redemption_proof_hash.is_(None),
        )
        .values(consumed_at=now, redemption_proof_hash=proof_hash)
        .returning(ManagedMailSSOExchange.id),
        execution_options={"synchronize_session": False},
    ).scalar_one_or_none()
    if consumed is None:
        raise _invalid()
    session_token = issue_token("mws", signing_key)
    session = ManagedMailWebSession(
        id=generate_snowflake_id(),
        token_hash=token_hash(session_token),
        service_identity_id=snapshot.service_identity_id,
        issuer=snapshot.issuer,
        subject=snapshot.subject,
        resource_id=snapshot.resource_id,
        epoch_id=snapshot.epoch_id,
        audience=snapshot.audience,
        surface=MANAGED_SURFACE,
        revocation_version=snapshot.revocation_version,
        identity_revision=snapshot.identity_revision,
        expires_at=min(now + timedelta(seconds=SESSION_TTL_SECONDS), as_utc(current[0].read_access_until)),
    )
    db.add(session)
    db.commit()
    return session_token, session, snapshot.return_path


def revoke_resource_sessions(db: Session, resource_id: int) -> int:
    """Explicit revocation, under the same resource row lock as transfer.

    The version fence invalidates outstanding exchanges and all sessions even
    before expired credential rows are pruned. Caller owns commit/audit.
    """
    resource = db.query(ManagedMailResource).filter(ManagedMailResource.id == resource_id).populate_existing().with_for_update().first()
    if resource is None:
        raise ManagedMailError(404, "resource_not_found", "Managed mailbox not found")
    resource.sso_revocation_version += 1
    db.flush()
    return resource.sso_revocation_version
