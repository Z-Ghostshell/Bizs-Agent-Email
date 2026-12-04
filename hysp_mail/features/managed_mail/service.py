"""Idempotent managed-mail control-plane commands."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from hysp_mail.auth.managed_service import ManagedServicePrincipal
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    ADDRESS_CLAIM_APPROVED,
    ADDRESS_CLAIM_CANCELLED,
    ADDRESS_CLAIM_EXPIRED,
    ADDRESS_CLAIM_PENDING,
    ADDRESS_CLAIM_REJECTED,
    ADDRESS_RECOVERY_HOLD,
    ADDRESS_RESERVED,
    ADDRESS_RETIRED,
    COMMAND_COMPLETED,
    COMMAND_FAILED,
    COMMAND_PENDING,
    EPOCH_ACTIVE,
    EPOCH_PROVISIONING,
    EPOCH_PURGED,
    EPOCH_PURGING,
    EPOCH_SEALED,
    OWNER_MANAGED_MAILBOX,
    RESOURCE_ACTIVE,
    RESOURCE_PROVISIONING,
    RESOURCE_PURGED,
    RESOURCE_PURGING,
    RESOURCE_READ_ONLY,
    RESOURCE_RETIRED,
    SUSPENSION_ALL,
    SUSPENSION_MODES,
    SUSPENSION_NONE,
    SUSPENSION_OUTBOUND,
    AddressClaim,
    AddressClaimReview,
    AddressRegistry,
    ManagedMailCommand,
    ManagedMailEpoch,
    ManagedMailEpochStorageTarget,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
)
from hysp_mail.features.managed_mail.policy import (
    managed_mail_domain,
)
from hysp_mail.utils.snowflake import generate_snowflake_id

POLICY_VERSION = "managed-mail-v1"
RESERVATION_TTL = timedelta(hours=24)

_ALLOWED_LOCAL_PART = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{0,62}[a-z0-9])?$")
_PROTECTED_LOCAL_PARTS = {
    "abuse",
    "account",
    "accounts",
    "admin",
    "administrator",
    "billing",
    "bizs",
    "compliance",
    "contact",
    "help",
    "hostmaster",
    "hysp",
    "info",
    "mailerdaemon",
    "noreply",
    "postmaster",
    "privacy",
    "root",
    "sales",
    "security",
    "support",
    "webmaster",
}
_CONFUSABLE_ASCII = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b"})


class ManagedMailError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CommandResult:
    response: dict[str, Any]
    replayed: bool


def canonical_hash(value: Any) -> str:
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    except (TypeError, ValueError) as exc:
        raise ManagedMailError(422, "invalid_json", "Payload cannot be represented as canonical JSON") from exc
    return hashlib.sha256(encoded).hexdigest()


def utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def normalize_local_part(raw: str) -> str:
    local = unicodedata.normalize("NFKC", raw.strip()).casefold()
    if not local or not local.isascii() or not _ALLOWED_LOCAL_PART.fullmatch(local) or ".." in local:
        raise ManagedMailError(422, "invalid_local_part", "Local part is not eligible for managed mail")
    return local


def review_class_for_local_part(local_part: str) -> str:
    policy_tokens = [token.translate(_CONFUSABLE_ASCII) for token in re.split(r"[._-]+", local_part)]
    policy_key = "".join(policy_tokens)
    protected = policy_key in _PROTECTED_LOCAL_PARTS or any(token in _PROTECTED_LOCAL_PARTS for token in policy_tokens)
    return "protected" if protected else "automatic"


def _target_address(local_part: str, principal: ManagedServicePrincipal) -> str:
    domain = principal.allowed_domain.lower()
    if domain != managed_mail_domain():
        raise ManagedMailError(403, "managed_domain_denied", "Identity is not authorized for the managed domain")
    return f"{normalize_local_part(local_part)}@{domain}"


def _assert_resource_ref(principal: ManagedServicePrincipal, resource_ref: str) -> None:
    if principal.resource_prefix is None:
        return
    prefix = principal.resource_prefix
    suffix = resource_ref[len(prefix) :] if resource_ref.startswith(prefix) else None
    delimiter_bounded = suffix is not None and (not suffix or prefix[-1] in "._:-" or suffix[0] in "._:-")
    if not delimiter_bounded:
        raise ManagedMailError(403, "resource_prefix_denied", "Resource reference is outside the identity namespace")


def _assert_resource_access(principal: ManagedServicePrincipal, resource: ManagedMailResource) -> None:
    if resource.service_identity_id != principal.identity_id:
        raise ManagedMailError(404, "resource_not_found", "Managed mailbox not found")
    _assert_resource_ref(principal, resource.platform_resource_ref)
    if resource.normalized_address.rsplit("@", 1)[-1] != principal.allowed_domain:
        raise ManagedMailError(403, "managed_domain_denied", "Resource is outside the identity domain")


def _assert_command_access(
    db: Session,
    principal: ManagedServicePrincipal,
    command: ManagedMailCommand,
) -> None:
    if command.resource_id is not None:
        resource = db.get(ManagedMailResource, command.resource_id)
        if resource is None:
            raise ManagedMailError(409, "operation_resource_inconsistent", "Operation resource is inconsistent")
        _assert_resource_access(principal, resource)
    elif command.command_kind == "resource.ensure":
        _assert_resource_ref(principal, command.target_ref)
    elif command.command_kind.startswith("resource."):
        try:
            resource_id = int(command.target_ref)
        except ValueError as exc:
            raise ManagedMailError(
                409,
                "operation_resource_inconsistent",
                "Operation resource is inconsistent",
            ) from exc
        resource = db.get(ManagedMailResource, resource_id)
        if resource is None:
            if command.status == COMMAND_FAILED and command.response_status == 404:
                return
            raise ManagedMailError(409, "operation_resource_inconsistent", "Operation resource is inconsistent")
        _assert_resource_access(principal, resource)


def _command_replay(
    db: Session,
    principal: ManagedServicePrincipal,
    command: ManagedMailCommand,
    *,
    command_kind: str,
    target_ref: str,
    request_hash: str,
) -> CommandResult:
    if command.command_kind != command_kind or command.target_ref != target_ref or command.request_hash != request_hash:
        raise ManagedMailError(409, "idempotency_conflict", "Operation ID was already used with another request")
    if command_kind == "message.mark":
        if command.resource_id is None or command.epoch_id is None:
            raise ManagedMailError(409, "operation_epoch_unbound", "Operation epoch is not bound")
        if db.get(ManagedMailPurgeWatermark, (command.resource_id, command.epoch_id)) is not None:
            raise ManagedMailError(404, "content_not_found", "Managed mail content not found")
    _assert_command_access(db, principal, command)
    if command.status == COMMAND_FAILED:
        error = command.response_json or {}
        raise ManagedMailError(
            command.response_status or 409,
            str(error.get("code") or "command_failed"),
            str(error.get("message") or "Command failed"),
        )
    if command.status != COMMAND_COMPLETED or command.response_json is None:
        raise ManagedMailError(409, "operation_in_progress", "Operation is still in progress")
    return CommandResult(response=dict(command.response_json), replayed=True)


def _try_command_lock(db: Session, principal: ManagedServicePrincipal, operation_id: str) -> bool:
    if db.get_bind().dialect.name != "postgresql":
        return True
    lock_key = hashlib.sha256(f"{principal.identity_id}:{operation_id}".encode()).digest()[:8]
    signed_key = int.from_bytes(lock_key, byteorder="big", signed=True)
    return bool(db.scalar(text("SELECT pg_try_advisory_xact_lock(:lock_key)"), {"lock_key": signed_key}))


def _claim_command(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    operation_id: str,
    command_kind: str,
    target_ref: str,
    request_hash: str,
    actor_ref: str,
    reason_code: str | None,
    expected_revision: int | None,
    command_resource_id: int | None = None,
    command_epoch_id: int | None = None,
) -> ManagedMailCommand | CommandResult:
    command_key = (principal.identity_id, operation_id)
    existing = db.get(ManagedMailCommand, command_key)
    if existing is not None:
        return _command_replay(
            db,
            principal,
            existing,
            command_kind=command_kind,
            target_ref=target_ref,
            request_hash=request_hash,
        )
    if not _try_command_lock(db, principal, operation_id):
        raise ManagedMailError(409, "operation_in_progress", "Operation is still in progress")

    # Recheck after taking the lock in case a preceding owner completed between
    # the optimistic lookup and lock acquisition.
    db.expire_all()
    existing = db.get(ManagedMailCommand, command_key)
    if existing is not None:
        return _command_replay(
            db,
            principal,
            existing,
            command_kind=command_kind,
            target_ref=target_ref,
            request_hash=request_hash,
        )

    values = {
        "operation_id": operation_id,
        "service_identity_id": principal.identity_id,
        "command_kind": command_kind,
        "target_ref": target_ref,
        "request_hash": request_hash,
        "expected_revision": expected_revision,
        "actor_ref": actor_ref,
        "reason_code": reason_code,
        "status": COMMAND_PENDING,
    }
    if command_kind == "message.mark":
        if command_resource_id is None or command_epoch_id is None:
            raise ValueError("message.mark requires an explicit resource and epoch binding")
        values.update(resource_id=command_resource_id, epoch_id=command_epoch_id)
    elif command_resource_id is not None or command_epoch_id is not None:
        raise ValueError("only message.mark can claim an epoch-bound command")
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:
        dialect_insert = None

    if dialect_insert is None:
        command = ManagedMailCommand(**values)
        db.add(command)
        db.flush()
        return command
    statement = (
        dialect_insert(ManagedMailCommand)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[ManagedMailCommand.service_identity_id, ManagedMailCommand.operation_id])
    )
    result = db.execute(statement.returning(ManagedMailCommand.service_identity_id))
    inserted = result.scalar_one_or_none()
    if inserted is None:
        db.expire_all()
        existing = db.get(ManagedMailCommand, command_key)
        if existing is None:
            raise ManagedMailError(409, "operation_in_progress", "Operation is still in progress")
        return _command_replay(
            db,
            principal,
            existing,
            command_kind=command_kind,
            target_ref=target_ref,
            request_hash=request_hash,
        )
    command = db.get(ManagedMailCommand, command_key)
    if command is None:
        raise RuntimeError("Managed-mail command claim disappeared")
    return command


def _ensure_command(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    operation_id: str,
    command_kind: str,
    target_ref: str,
    request: dict[str, Any],
    actor_ref: str,
    reason_code: str | None,
    expected_revision: int | None,
    execute: Callable[[], tuple[dict[str, Any], int | None, int | None, int | None]],
    success_status: int = 200,
    command_resource_id: int | None = None,
    command_epoch_id: int | None = None,
) -> CommandResult:
    request_hash = canonical_hash({**request, "actor_ref": actor_ref})
    claimed = _claim_command(
        db,
        principal=principal,
        operation_id=operation_id,
        command_kind=command_kind,
        target_ref=target_ref,
        request_hash=request_hash,
        actor_ref=actor_ref,
        reason_code=reason_code,
        expected_revision=expected_revision,
        command_resource_id=command_resource_id,
        command_epoch_id=command_epoch_id,
    )
    if isinstance(claimed, CommandResult):
        return claimed
    command = claimed

    try:
        with db.begin_nested():
            response, applied_revision, resource_id, claim_id = execute()
    except ManagedMailError as exc:
        command.status = COMMAND_FAILED
        command.response_status = exc.status_code
        command.response_json = {"code": exc.code, "message": exc.message}
        command.completed_at = utcnow()
        db.commit()
        raise
    except Exception:
        db.rollback()
        raise

    command.status = COMMAND_COMPLETED
    command.response_status = success_status
    command.response_json = response
    command.applied_revision = applied_revision
    if command_kind == "message.mark" and resource_id != command.resource_id:
        raise RuntimeError("Marked message resource differs from claimed epoch binding")
    command.resource_id = resource_id
    command.claim_id = claim_id
    command.completed_at = utcnow()
    db.commit()
    return CommandResult(response=response, replayed=False)


def _insert_registry_reservation(
    db: Session,
    *,
    address: str,
    principal: ManagedServicePrincipal,
    organization_ref: str,
    beneficiary_ref: str,
    claim_id: int,
    policy_version: str,
    reservation_expires_at: datetime | None,
) -> bool:
    values = {
        "normalized_address": address,
        "state": ADDRESS_RESERVED,
        "address_kind": "managed",
        "owner_kind": None,
        "owner_ref": None,
        "source_ref": None,
        "service_identity_id": principal.identity_id,
        "organization_ref": organization_ref,
        "beneficiary_ref": beneficiary_ref,
        "claim_id": claim_id,
        "revision": 1,
        "policy_version": policy_version,
        "reservation_expires_at": reservation_expires_at,
    }
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:
        dialect_insert = None

    if dialect_insert is None:
        db.add(AddressRegistry(**values))
        db.flush()
        return True
    statement = (
        dialect_insert(AddressRegistry)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[AddressRegistry.normalized_address])
        .returning(AddressRegistry.normalized_address)
    )
    return db.execute(statement).scalar_one_or_none() is not None


def _claim_payload(row: AddressClaim, *, replayed: bool = False) -> dict[str, Any]:
    return {
        "claim_id": str(row.id),
        "address": row.normalized_address,
        "status": row.status,
        "review_class": row.review_class,
        "expires_at": _as_utc(row.expires_at).isoformat() if row.expires_at else None,
        "replayed": replayed,
    }


def reserve_address(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    operation_id: str,
    local_part: str,
    organization_ref: str,
    beneficiary_ref: str,
    actor_ref: str,
) -> CommandResult:
    address = _target_address(local_part, principal)
    normalized_local = address.rsplit("@", 1)[0]
    review_class = review_class_for_local_part(normalized_local)
    request = {
        "local_part": address.rsplit("@", 1)[0],
        "organization_ref": organization_ref,
        "beneficiary_ref": beneficiary_ref,
    }

    def execute() -> tuple[dict[str, Any], int | None, int | None, int | None]:
        occupied = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == address).with_for_update().first()
        now = utcnow()
        if occupied is not None:
            reservation_expiry = _as_utc(occupied.reservation_expires_at)
            if occupied.state == ADDRESS_RESERVED and reservation_expiry is not None and reservation_expiry <= now:
                expired_claim = db.get(AddressClaim, occupied.claim_id)
                if (
                    expired_claim is None
                    or expired_claim.normalized_address != occupied.normalized_address
                    or expired_claim.service_identity_id != occupied.service_identity_id
                    or expired_claim.organization_ref != occupied.organization_ref
                    or expired_claim.beneficiary_ref != occupied.beneficiary_ref
                    or _as_utc(expired_claim.expires_at) != reservation_expiry
                ):
                    raise ManagedMailError(409, "registry_inconsistent", "Address reservation is inconsistent")
                if expired_claim.status == ADDRESS_CLAIM_APPROVED:
                    expired_claim.status = ADDRESS_CLAIM_EXPIRED
                    expired_claim.reviewed_at = now
                    db.add(
                        AddressClaimReview(
                            id=generate_snowflake_id(),
                            claim_id=expired_claim.id,
                            action="expire",
                            from_status=ADDRESS_CLAIM_APPROVED,
                            to_status=ADDRESS_CLAIM_EXPIRED,
                            actor_ref="policy:reservation-expiry",
                            reason_code="reservation_ttl_elapsed",
                        )
                    )
                db.delete(occupied)
                db.flush()
                occupied = None
            elif (
                occupied.state == ADDRESS_RESERVED
                and occupied.service_identity_id == principal.identity_id
                and occupied.organization_ref == organization_ref
                and occupied.beneficiary_ref == beneficiary_ref
            ):
                claim = db.get(AddressClaim, occupied.claim_id)
                if claim is None:
                    raise ManagedMailError(409, "registry_inconsistent", "Address reservation is inconsistent")
                return _claim_payload(claim), occupied.revision, None, claim.id
            else:
                raise ManagedMailError(409, "address_unavailable", "Address is not available")

        claim_id = generate_snowflake_id()
        auto_approved = review_class == "automatic"
        claim = AddressClaim(
            id=claim_id,
            service_identity_id=principal.identity_id,
            normalized_address=address,
            local_part=normalized_local,
            domain=principal.allowed_domain,
            organization_ref=organization_ref,
            beneficiary_ref=beneficiary_ref,
            status=ADDRESS_CLAIM_APPROVED if auto_approved else ADDRESS_CLAIM_PENDING,
            policy_version=POLICY_VERSION,
            review_class=review_class,
            expires_at=(now + RESERVATION_TTL) if auto_approved else None,
            reviewed_at=now if auto_approved else None,
        )
        db.add(claim)
        if auto_approved:
            db.flush()
            db.add(
                AddressClaimReview(
                    id=generate_snowflake_id(),
                    claim_id=claim_id,
                    action="approve",
                    from_status=ADDRESS_CLAIM_PENDING,
                    to_status=ADDRESS_CLAIM_APPROVED,
                    actor_ref="policy:automatic",
                    reason_code="automatic_policy_pass",
                )
            )
            inserted = _insert_registry_reservation(
                db,
                address=address,
                principal=principal,
                organization_ref=organization_ref,
                beneficiary_ref=beneficiary_ref,
                claim_id=claim_id,
                policy_version=claim.policy_version,
                reservation_expires_at=claim.expires_at,
            )
            if not inserted:
                raise ManagedMailError(409, "address_unavailable", "Address is not available")
        db.flush()
        return _claim_payload(claim), 1 if auto_approved else None, None, claim.id

    return _ensure_command(
        db,
        principal=principal,
        operation_id=operation_id,
        command_kind="address.reserve",
        target_ref=address,
        request=request,
        actor_ref=actor_ref,
        reason_code=None,
        expected_revision=None,
        execute=execute,
        success_status=201,
    )


def inspect_claim(db: Session, *, principal: ManagedServicePrincipal, claim_id: int) -> dict[str, Any]:
    claim = db.query(AddressClaim).filter(AddressClaim.id == claim_id, AddressClaim.service_identity_id == principal.identity_id).first()
    if claim is None:
        raise ManagedMailError(404, "claim_not_found", "Address claim not found")
    return _claim_payload(claim)


def transition_claim(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    operation_id: str,
    claim_id: int,
    action: str,
    actor_ref: str,
    reason_code: str | None,
) -> CommandResult:
    desired = {
        "approve": ADDRESS_CLAIM_APPROVED,
        "reject": ADDRESS_CLAIM_REJECTED,
        "cancel": ADDRESS_CLAIM_CANCELLED,
        "expire": ADDRESS_CLAIM_EXPIRED,
    }.get(action)
    if desired is None:
        raise ManagedMailError(422, "invalid_claim_action", "Unsupported claim action")
    request = {"claim_id": str(claim_id), "action": action, "reason_code": reason_code}

    def execute() -> tuple[dict[str, Any], int | None, int | None, int | None]:
        claim_snapshot = db.query(AddressClaim).filter(AddressClaim.id == claim_id, AddressClaim.service_identity_id == principal.identity_id).first()
        if claim_snapshot is None:
            raise ManagedMailError(404, "claim_not_found", "Address claim not found")
        registry = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == claim_snapshot.normalized_address).with_for_update().first()
        claim = (
            db.query(AddressClaim)
            .filter(AddressClaim.id == claim_id, AddressClaim.service_identity_id == principal.identity_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if claim is None:
            raise ManagedMailError(404, "claim_not_found", "Address claim not found")
        if claim.status == desired:
            return _claim_payload(claim), None, None, claim.id
        allowed_from = {ADDRESS_CLAIM_PENDING}
        if action in {"cancel", "expire"}:
            allowed_from.add(ADDRESS_CLAIM_APPROVED)
        if claim.status not in allowed_from:
            raise ManagedMailError(409, "invalid_claim_transition", "Address claim cannot make this transition")
        previous = claim.status
        now = utcnow()
        if action == "expire" and claim.status == ADDRESS_CLAIM_APPROVED:
            claim_expiry = _as_utc(claim.expires_at)
            if claim_expiry is None or claim_expiry > now:
                raise ManagedMailError(409, "claim_not_expired", "Address claim has not expired")
        claim.status = desired
        claim.reviewed_at = now
        db.add(
            AddressClaimReview(
                id=generate_snowflake_id(),
                claim_id=claim.id,
                action=action,
                from_status=previous,
                to_status=desired,
                actor_ref=actor_ref,
                reason_code=reason_code,
            )
        )
        registry = db.get(AddressRegistry, claim.normalized_address)
        if desired == ADDRESS_CLAIM_APPROVED:
            if registry is not None:
                raise ManagedMailError(409, "address_unavailable", "Address is not available")
            claim.expires_at = now + RESERVATION_TTL
            inserted = _insert_registry_reservation(
                db,
                address=claim.normalized_address,
                principal=principal,
                organization_ref=claim.organization_ref,
                beneficiary_ref=claim.beneficiary_ref,
                claim_id=claim.id,
                policy_version=claim.policy_version,
                reservation_expires_at=claim.expires_at,
            )
            if not inserted:
                raise ManagedMailError(409, "address_unavailable", "Address is not available")
            registry = db.get(AddressRegistry, claim.normalized_address)
            if registry is None:
                raise ManagedMailError(409, "registry_inconsistent", "Address reservation is inconsistent")
        elif desired in {ADDRESS_CLAIM_CANCELLED, ADDRESS_CLAIM_EXPIRED, ADDRESS_CLAIM_REJECTED}:
            if registry is not None and registry.claim_id == claim.id:
                if registry.state != ADDRESS_RESERVED:
                    raise ManagedMailError(409, "claim_in_use", "Claim reservation is no longer cancellable")
                db.delete(registry)
            elif previous == ADDRESS_CLAIM_APPROVED:
                raise ManagedMailError(409, "claim_in_use", "Claim reservation is no longer cancellable")
        return _claim_payload(claim), registry.revision if registry is not None else None, None, claim.id

    return _ensure_command(
        db,
        principal=principal,
        operation_id=operation_id,
        command_kind=f"address.{action}",
        target_ref=str(claim_id),
        request=request,
        actor_ref=actor_ref,
        reason_code=reason_code,
        expected_revision=None,
        execute=execute,
    )


_RESTRICTION_RANK = {
    SUSPENSION_NONE: 0,
    SUSPENSION_OUTBOUND: 1,
    SUSPENSION_ALL: 2,
}


def _lifecycle_restriction(resource: ManagedMailResource, *, now: datetime | None = None) -> str:
    """Derive fail-closed access restriction from lifecycle and absolute deadlines."""
    evaluated_at = now or utcnow()
    if resource.lifecycle_state == RESOURCE_PROVISIONING:
        return SUSPENSION_ALL
    if resource.lifecycle_state not in {RESOURCE_ACTIVE, RESOURCE_READ_ONLY}:
        return SUSPENSION_ALL
    if resource.read_access_until is None or (_as_utc(resource.read_access_until) or evaluated_at) <= evaluated_at:
        return SUSPENSION_ALL
    if resource.lifecycle_state == RESOURCE_READ_ONLY:
        return SUSPENSION_OUTBOUND
    if resource.term_expires_at is None or (_as_utc(resource.term_expires_at) or evaluated_at) <= evaluated_at:
        return SUSPENSION_OUTBOUND
    return SUSPENSION_NONE


def effective_restriction(resource: ManagedMailResource, *, now: datetime | None = None) -> str:
    lifecycle_mode = _lifecycle_restriction(resource, now=now)
    return max(
        (lifecycle_mode, resource.safety_suspension_mode),
        key=_RESTRICTION_RANK.__getitem__,
    )


def resource_payload(resource: ManagedMailResource, *, replayed: bool = False) -> dict[str, Any]:
    return {
        "resource_id": str(resource.id),
        "platform_resource_ref": resource.platform_resource_ref,
        "address": resource.normalized_address,
        "organization_ref": resource.organization_ref,
        "beneficiary_ref": resource.beneficiary_ref,
        "lifecycle_state": resource.lifecycle_state,
        "safety_suspension_mode": resource.safety_suspension_mode,
        "effective_restriction_mode": effective_restriction(resource),
        "revision": resource.revision,
        "current_epoch_id": str(resource.current_epoch_id) if resource.current_epoch_id is not None else None,
        "applied_entitlement_revision": resource.applied_entitlement_revision,
        "term_expires_at": _as_utc(resource.term_expires_at).isoformat() if resource.term_expires_at else None,
        "read_access_until": _as_utc(resource.read_access_until).isoformat() if resource.read_access_until else None,
        "recovery_expires_at": _as_utc(resource.recovery_expires_at).isoformat() if resource.recovery_expires_at else None,
        "replayed": replayed,
    }


def _insert_managed_resource(db: Session, *, values: dict[str, Any]) -> bool:
    """Insert one resource, returning false when its platform identity already exists."""
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:
        dialect_insert = None

    if dialect_insert is None:
        db.add(ManagedMailResource(**values))
        db.flush()
        return True
    statement = (
        dialect_insert(ManagedMailResource)
        .values(**values)
        .on_conflict_do_nothing(
            index_elements=[
                ManagedMailResource.service_identity_id,
                ManagedMailResource.platform_resource_ref,
            ]
        )
        .returning(ManagedMailResource.id)
    )
    return db.execute(statement).scalar_one_or_none() is not None


def ensure_resource(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    operation_id: str,
    platform_resource_ref: str,
    claim_id: int,
    organization_ref: str,
    beneficiary_ref: str,
    actor_ref: str,
) -> CommandResult:
    _assert_resource_ref(principal, platform_resource_ref)
    request = {
        "platform_resource_ref": platform_resource_ref,
        "claim_id": str(claim_id),
        "organization_ref": organization_ref,
        "beneficiary_ref": beneficiary_ref,
    }

    def execute() -> tuple[dict[str, Any], int | None, int | None, int | None]:
        existing = (
            db.query(ManagedMailResource)
            .filter(
                ManagedMailResource.service_identity_id == principal.identity_id,
                ManagedMailResource.platform_resource_ref == platform_resource_ref,
            )
            .first()
        )
        if existing is not None:
            if (
                existing.organization_ref != organization_ref
                or existing.beneficiary_ref != beneficiary_ref
                or existing.provisioning_claim_id != claim_id
            ):
                raise ManagedMailError(409, "resource_identity_conflict", "Resource reference is already bound")
            return resource_payload(existing), existing.revision, existing.id, claim_id

        claim_snapshot = db.query(AddressClaim).filter(AddressClaim.id == claim_id, AddressClaim.service_identity_id == principal.identity_id).first()
        if claim_snapshot is None:
            raise ManagedMailError(404, "claim_not_found", "Address claim not found")
        registry = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == claim_snapshot.normalized_address).with_for_update().first()
        claim = (
            db.query(AddressClaim)
            .filter(AddressClaim.id == claim_id, AddressClaim.service_identity_id == principal.identity_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if claim is None:
            raise ManagedMailError(404, "claim_not_found", "Address claim not found")
        if claim.status != ADDRESS_CLAIM_APPROVED:
            raise ManagedMailError(409, "claim_not_approved", "Address claim is not approved")
        if claim.organization_ref != organization_ref or claim.beneficiary_ref != beneficiary_ref:
            raise ManagedMailError(409, "reservation_owner_mismatch", "Reservation owner does not match resource")
        if claim.expires_at is not None and (_as_utc(claim.expires_at) or utcnow()) <= utcnow():
            raise ManagedMailError(409, "reservation_expired", "Address reservation expired")
        if registry is None or registry.claim_id != claim.id:
            raise ManagedMailError(409, "reservation_unavailable", "Address reservation is not available")
        if (
            registry.state == ADDRESS_ASSIGNED
            and registry.owner_kind == OWNER_MANAGED_MAILBOX
            and registry.owner_ref
            and registry.owner_ref.isdecimal()
        ):
            assigned = db.get(ManagedMailResource, int(registry.owner_ref))
            if (
                assigned is not None
                and assigned.service_identity_id == principal.identity_id
                and assigned.platform_resource_ref == platform_resource_ref
                and assigned.provisioning_claim_id == claim.id
                and assigned.organization_ref == organization_ref
                and assigned.beneficiary_ref == beneficiary_ref
            ):
                return resource_payload(assigned), assigned.revision, assigned.id, claim.id
        if registry.state != ADDRESS_RESERVED:
            raise ManagedMailError(409, "reservation_unavailable", "Address reservation is not available")
        if registry.service_identity_id != principal.identity_id:
            raise ManagedMailError(404, "claim_not_found", "Address claim not found")

        resource_id = generate_snowflake_id()
        inserted = _insert_managed_resource(
            db,
            values={
                "id": resource_id,
                "service_identity_id": principal.identity_id,
                "platform_resource_ref": platform_resource_ref,
                "normalized_address": claim.normalized_address,
                "provisioning_claim_id": claim.id,
                "organization_ref": organization_ref,
                "beneficiary_ref": beneficiary_ref,
                "lifecycle_state": RESOURCE_PROVISIONING,
                "safety_suspension_mode": SUSPENSION_NONE,
                "revision": 1,
                "applied_entitlement_revision": 0,
            },
        )
        if not inserted:
            conflicting = (
                db.query(ManagedMailResource)
                .filter(
                    ManagedMailResource.service_identity_id == principal.identity_id,
                    ManagedMailResource.platform_resource_ref == platform_resource_ref,
                )
                .first()
            )
            if conflicting is None:
                raise ManagedMailError(409, "resource_identity_conflict", "Resource reference is already bound")
            if (
                conflicting.organization_ref != organization_ref
                or conflicting.beneficiary_ref != beneficiary_ref
                or conflicting.provisioning_claim_id != claim_id
            ):
                raise ManagedMailError(409, "resource_identity_conflict", "Resource reference is already bound")
            return resource_payload(conflicting), conflicting.revision, conflicting.id, claim_id

        resource = db.get(ManagedMailResource, resource_id)
        if resource is None:
            raise ManagedMailError(409, "resource_inconsistent", "Managed mailbox resource is inconsistent")
        epoch = ManagedMailEpoch(
            id=generate_snowflake_id(),
            resource_id=resource_id,
            epoch_number=1,
            beneficiary_ref=beneficiary_ref,
            state=EPOCH_PROVISIONING,
            opened_at=utcnow(),
        )
        db.add(epoch)
        db.flush()
        resource.current_epoch_id = epoch.id
        registry.state = ADDRESS_ASSIGNED
        registry.owner_kind = OWNER_MANAGED_MAILBOX
        registry.owner_ref = str(resource_id)
        registry.source_ref = platform_resource_ref
        registry.managed_resource_ref = platform_resource_ref
        registry.reservation_expires_at = None
        registry.revision += 1
        response = resource_payload(resource)
        return response, resource.revision, resource.id, claim.id

    return _ensure_command(
        db,
        principal=principal,
        operation_id=operation_id,
        command_kind="resource.ensure",
        target_ref=platform_resource_ref,
        request=request,
        actor_ref=actor_ref,
        reason_code=None,
        expected_revision=None,
        execute=execute,
        success_status=201,
    )


def _anchor_new_epoch(db: Session, epoch: ManagedMailEpoch) -> None:
    """Bind a new epoch to its configured target before it can receive mail."""
    from hysp_mail.database.models.managed_mail import ManagedMailEpochPhysicalTarget
    from hysp_mail.features.managed_mail.storage_targets import configured_target

    backend, physical_account, bucket = configured_target()
    db.add_all(
        (
            ManagedMailEpochStorageTarget(
                resource_id=epoch.resource_id,
                epoch_id=epoch.id,
                storage_backend=backend,
                bucket=bucket,
            ),
            ManagedMailEpochPhysicalTarget(
                resource_id=epoch.resource_id,
                epoch_id=epoch.id,
                storage_backend=backend,
                physical_account=physical_account,
                bucket=bucket,
            ),
        )
    )
    epoch.storage_targets_initialized = True
    epoch.physical_targets_initialized = True
    db.flush()


def get_resource(db: Session, *, principal: ManagedServicePrincipal, resource_id: int) -> ManagedMailResource:
    row = (
        db.query(ManagedMailResource)
        .filter(ManagedMailResource.id == resource_id, ManagedMailResource.service_identity_id == principal.identity_id)
        .first()
    )
    if row is None:
        raise ManagedMailError(404, "resource_not_found", "Managed mailbox not found")
    _assert_resource_access(principal, row)
    return row


def transition_resource(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    operation_id: str,
    resource_id: int,
    action: str,
    expected_revision: int,
    entitlement_revision: int | None,
    actor_ref: str,
    reason_code: str | None,
    beneficiary_ref: str | None,
    safety_suspension_mode: str | None,
    term_expires_at: datetime | None,
    read_access_until: datetime | None,
    recovery_expires_at: datetime | None,
    old_epoch_purge_at: datetime | None,
) -> CommandResult:
    request = {
        "resource_id": str(resource_id),
        "action": action,
        "expected_revision": expected_revision,
        "entitlement_revision": entitlement_revision,
        "beneficiary_ref": beneficiary_ref,
        "safety_suspension_mode": safety_suspension_mode,
        "term_expires_at": _as_utc(term_expires_at).isoformat() if term_expires_at else None,
        "read_access_until": _as_utc(read_access_until).isoformat() if read_access_until else None,
        "recovery_expires_at": _as_utc(recovery_expires_at).isoformat() if recovery_expires_at else None,
        "old_epoch_purge_at": _as_utc(old_epoch_purge_at).isoformat() if old_epoch_purge_at else None,
        "reason_code": reason_code,
    }

    def execute() -> tuple[dict[str, Any], int | None, int | None, int | None]:
        resource = (
            db.query(ManagedMailResource)
            .filter(
                ManagedMailResource.id == resource_id,
                ManagedMailResource.service_identity_id == principal.identity_id,
            )
            .with_for_update()
            .first()
        )
        if resource is None:
            raise ManagedMailError(404, "resource_not_found", "Managed mailbox not found")
        _assert_resource_access(principal, resource)
        if resource.revision != expected_revision:
            raise ManagedMailError(409, "revision_conflict", "Expected resource revision does not match")
        previous_read_access_until = resource.read_access_until
        previous_recovery_expires_at = resource.recovery_expires_at
        entitlement_actions = {"activate", "renew", "recover"}
        has_entitlement_deadlines = any(
            deadline is not None
            for deadline in (
                term_expires_at,
                read_access_until,
                recovery_expires_at,
            )
        )
        if action not in entitlement_actions and (entitlement_revision is not None or has_entitlement_deadlines):
            raise ManagedMailError(
                422,
                "entitlement_fields_not_allowed",
                "Entitlement revision and deadlines are not valid for this action",
            )
        if entitlement_revision is None and has_entitlement_deadlines:
            raise ManagedMailError(
                422,
                "entitlement_revision_required",
                "Lifecycle deadlines require an entitlement revision",
            )
        if entitlement_revision is not None:
            if entitlement_revision <= resource.applied_entitlement_revision:
                raise ManagedMailError(409, "stale_entitlement_revision", "Entitlement revision must increase")
            if term_expires_at is None or read_access_until is None or recovery_expires_at is None:
                raise ManagedMailError(422, "missing_entitlement_deadline", "Entitlement updates require all absolute deadlines")
            normalized_term = _as_utc(term_expires_at)
            normalized_read = _as_utc(read_access_until)
            normalized_recovery = _as_utc(recovery_expires_at)
            if normalized_term is None or normalized_read is None or normalized_recovery is None:
                raise ManagedMailError(422, "missing_entitlement_deadline", "Entitlement updates require all absolute deadlines")
            if normalized_read <= normalized_term or normalized_recovery <= normalized_read:
                raise ManagedMailError(422, "invalid_lifecycle_deadline", "Entitlement deadlines are out of order")
            if resource.term_expires_at and normalized_term < _as_utc(resource.term_expires_at):
                raise ManagedMailError(409, "deadline_regression", "Term expiry cannot move backward")
            if resource.read_access_until and normalized_read < _as_utc(resource.read_access_until):
                raise ManagedMailError(409, "deadline_regression", "Read deadline cannot move backward")
            if resource.recovery_expires_at and normalized_recovery < _as_utc(resource.recovery_expires_at):
                raise ManagedMailError(409, "deadline_regression", "Recovery deadline cannot move backward")
            resource.applied_entitlement_revision = entitlement_revision
            resource.term_expires_at = term_expires_at
            resource.read_access_until = read_access_until
            resource.recovery_expires_at = recovery_expires_at

        epoch = None
        if resource.current_epoch_id:
            epoch = (
                db.query(ManagedMailEpoch)
                .filter(
                    ManagedMailEpoch.id == resource.current_epoch_id,
                    ManagedMailEpoch.resource_id == resource.id,
                )
                .first()
            )
            if epoch is None:
                raise ManagedMailError(409, "resource_epoch_inconsistent", "Current ownership epoch is inconsistent")
        registry = db.get(AddressRegistry, resource.normalized_address)
        if (
            registry is None
            or registry.owner_kind != OWNER_MANAGED_MAILBOX
            or registry.owner_ref != str(resource.id)
            or registry.service_identity_id != principal.identity_id
        ):
            raise ManagedMailError(409, "resource_registry_inconsistent", "Managed mailbox registry binding is inconsistent")
        now = utcnow()

        if action == "activate":
            if resource.lifecycle_state != RESOURCE_PROVISIONING:
                raise ManagedMailError(409, "invalid_resource_transition", "Resource cannot be activated")
            if epoch is None or epoch.state != EPOCH_PROVISIONING:
                raise ManagedMailError(409, "resource_epoch_inconsistent", "Resource has no activatable ownership epoch")
            if resource.term_expires_at is None or (_as_utc(resource.term_expires_at) or now) <= now:
                raise ManagedMailError(409, "term_expired", "Resource term is not active")
            if resource.read_access_until is None or (_as_utc(resource.read_access_until) or now) <= now:
                raise ManagedMailError(409, "read_access_expired", "Resource read-access period expired")
            _anchor_new_epoch(db, epoch)
            resource.lifecycle_state = RESOURCE_ACTIVE
            epoch.state = EPOCH_ACTIVE
        elif action == "renew":
            if resource.lifecycle_state not in {RESOURCE_ACTIVE, RESOURCE_READ_ONLY}:
                raise ManagedMailError(409, "invalid_resource_transition", "Resource cannot be renewed")
            if previous_read_access_until is None or (_as_utc(previous_read_access_until) or now) <= now:
                raise ManagedMailError(
                    409,
                    "read_access_expired",
                    "Expired content must be purged before renewal and recovery",
                )
            if entitlement_revision is None:
                raise ManagedMailError(422, "entitlement_revision_required", "Renewal requires a new entitlement revision")
            if epoch is None or epoch.state != EPOCH_ACTIVE:
                raise ManagedMailError(409, "resource_epoch_inconsistent", "Resource has no active ownership epoch")
            if resource.term_expires_at is None or (_as_utc(resource.term_expires_at) or now) <= now:
                raise ManagedMailError(409, "term_expired", "Renewed resource term is not active")
            if resource.read_access_until is None or (_as_utc(resource.read_access_until) or now) <= now:
                raise ManagedMailError(409, "read_access_expired", "Renewed read-access period expired")
            resource.lifecycle_state = RESOURCE_ACTIVE
        elif action == "fail":
            if resource.lifecycle_state != RESOURCE_PROVISIONING or epoch is None or epoch.state != EPOCH_PROVISIONING:
                raise ManagedMailError(409, "invalid_resource_transition", "Only a provisioning resource may fail")
            if not reason_code:
                raise ManagedMailError(422, "reason_code_required", "Provisioning failure requires an audit reason")
            epoch.state = EPOCH_PURGED
            epoch.sealed_at = now
            epoch.content_purge_at = now
            epoch.purged_at = now
            resource.sso_revocation_version += 1
            resource.lifecycle_state = RESOURCE_RETIRED
            resource.retired_at = now
            registry.state = ADDRESS_RETIRED
            registry.retired_at = now
            registry.reservation_expires_at = None
            registry.recovery_expires_at = None
            registry.revision += 1
        elif action == "suspend":
            if resource.lifecycle_state == RESOURCE_RETIRED:
                raise ManagedMailError(409, "invalid_resource_transition", "Resource cannot be suspended")
            if not reason_code:
                raise ManagedMailError(422, "reason_code_required", "Suspension requires an audit reason")
            if safety_suspension_mode not in SUSPENSION_MODES - {SUSPENSION_NONE}:
                raise ManagedMailError(422, "invalid_suspension_mode", "Suspension must be outbound or all")
            if _RESTRICTION_RANK[safety_suspension_mode] < _RESTRICTION_RANK[resource.safety_suspension_mode]:
                raise ManagedMailError(
                    409,
                    "suspension_weakening_requires_unsuspend",
                    "Use unsuspend to weaken an existing safety suspension",
                )
            if safety_suspension_mode == SUSPENSION_ALL and resource.safety_suspension_mode != SUSPENSION_ALL:
                resource.sso_revocation_version += 1
            resource.safety_suspension_mode = safety_suspension_mode
        elif action == "unsuspend":
            if resource.lifecycle_state == RESOURCE_RETIRED:
                raise ManagedMailError(409, "invalid_resource_transition", "Resource cannot be unsuspended")
            if not reason_code:
                raise ManagedMailError(422, "reason_code_required", "Unsuspension requires an audit reason")
            if safety_suspension_mode not in {None, SUSPENSION_NONE, SUSPENSION_OUTBOUND}:
                raise ManagedMailError(422, "invalid_suspension_mode", "Unsuspension may retain outbound safety restriction or clear it")
            target_mode = safety_suspension_mode or SUSPENSION_NONE
            if _RESTRICTION_RANK[target_mode] > _RESTRICTION_RANK[resource.safety_suspension_mode]:
                raise ManagedMailError(409, "invalid_suspension_transition", "Unsuspension cannot strengthen a safety restriction")
            resource.safety_suspension_mode = target_mode
        elif action == "read-only":
            if resource.lifecycle_state not in {RESOURCE_ACTIVE, RESOURCE_READ_ONLY}:
                raise ManagedMailError(409, "invalid_resource_transition", "Resource cannot enter read-only mode")
            resource.lifecycle_state = RESOURCE_READ_ONLY
        elif action == "recover":
            if resource.lifecycle_state != RESOURCE_PURGED or registry.state != ADDRESS_RECOVERY_HOLD:
                raise ManagedMailError(409, "resource_not_recoverable", "Resource is not recoverable")
            if entitlement_revision is None:
                raise ManagedMailError(422, "entitlement_revision_required", "Recovery requires a new entitlement revision")
            if previous_recovery_expires_at is None or (_as_utc(previous_recovery_expires_at) or now) <= now:
                raise ManagedMailError(409, "recovery_expired", "Resource recovery period expired")
            if resource.term_expires_at is None or (_as_utc(resource.term_expires_at) or now) <= now:
                raise ManagedMailError(409, "term_expired", "Resource term is not active")
            if resource.read_access_until is None or (_as_utc(resource.read_access_until) or now) <= now:
                raise ManagedMailError(409, "read_access_expired", "Resource read-access period expired")
            watermark = db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) if epoch is not None else None
            if epoch is None or epoch.state != EPOCH_PURGED or watermark is None or not watermark.physical_accounts_verified:
                raise ManagedMailError(409, "old_epoch_not_purged", "Previous ownership epoch is not verified purged")
            next_epoch = ManagedMailEpoch(
                id=generate_snowflake_id(),
                resource_id=resource.id,
                epoch_number=(epoch.epoch_number + 1) if epoch else 1,
                beneficiary_ref=resource.beneficiary_ref,
                state=EPOCH_ACTIVE,
                opened_at=now,
            )
            db.add(next_epoch)
            db.flush()
            _anchor_new_epoch(db, next_epoch)
            resource.current_epoch_id = next_epoch.id
            resource.sso_revocation_version += 1
            resource.lifecycle_state = RESOURCE_ACTIVE
            resource.purging_started_at = None
            resource.purged_at = None
            registry.state = ADDRESS_ASSIGNED
            registry.recovery_expires_at = None
            registry.revision += 1
        elif action == "transfer":
            if resource.lifecycle_state != RESOURCE_ACTIVE or epoch is None or epoch.state != EPOCH_ACTIVE:
                raise ManagedMailError(409, "resource_not_transferable", "Resource is not transferable")
            if resource.term_expires_at is None or (_as_utc(resource.term_expires_at) or now) <= now:
                raise ManagedMailError(409, "term_expired", "Resource term is not active")
            if resource.read_access_until is None or (_as_utc(resource.read_access_until) or now) <= now:
                raise ManagedMailError(409, "read_access_expired", "Resource read-access period expired")
            if not beneficiary_ref or beneficiary_ref == resource.beneficiary_ref:
                raise ManagedMailError(422, "invalid_beneficiary", "Transfer requires a different beneficiary")
            if old_epoch_purge_at is None or _as_utc(old_epoch_purge_at) <= now:
                raise ManagedMailError(422, "missing_purge_deadline", "Transfer must snapshot a future old-epoch purge deadline")
            epoch.state = EPOCH_SEALED
            epoch.sealed_at = now
            epoch.content_purge_at = old_epoch_purge_at
            next_epoch = ManagedMailEpoch(
                id=generate_snowflake_id(),
                resource_id=resource.id,
                epoch_number=epoch.epoch_number + 1,
                beneficiary_ref=beneficiary_ref,
                state=EPOCH_ACTIVE,
                opened_at=now,
            )
            db.add(next_epoch)
            db.flush()
            _anchor_new_epoch(db, next_epoch)
            resource.beneficiary_ref = beneficiary_ref
            resource.current_epoch_id = next_epoch.id
            resource.sso_revocation_version += 1
            registry.beneficiary_ref = beneficiary_ref
            registry.revision += 1
        elif action == "purge":
            if resource.lifecycle_state not in {RESOURCE_READ_ONLY, RESOURCE_PURGING}:
                raise ManagedMailError(409, "resource_not_purgeable", "Resource is not purgeable")
            if resource.read_access_until is None or (_as_utc(resource.read_access_until) or now) > now:
                raise ManagedMailError(409, "purge_not_due", "Resource content-retention deadline has not elapsed")
            if resource.lifecycle_state != RESOURCE_PURGING:
                resource.sso_revocation_version += 1
            resource.lifecycle_state = RESOURCE_PURGING
            resource.purging_started_at = resource.purging_started_at or now
            if epoch is not None and epoch.state in {EPOCH_ACTIVE, EPOCH_SEALED}:
                epoch.state = EPOCH_PURGING
            registry.state = ADDRESS_RECOVERY_HOLD
            registry.recovery_expires_at = resource.recovery_expires_at
            registry.revision += 1
        elif action == "retire":
            if resource.lifecycle_state != RESOURCE_PURGED:
                raise ManagedMailError(409, "resource_not_retirable", "Resource is not retirable")
            if resource.recovery_expires_at is None or (_as_utc(resource.recovery_expires_at) or now) > now:
                raise ManagedMailError(409, "retirement_not_due", "Resource recovery period has not elapsed")
            resource.lifecycle_state = RESOURCE_RETIRED
            resource.retired_at = now
            resource.sso_revocation_version += 1
            registry.state = ADDRESS_RETIRED
            registry.retired_at = registry.retired_at or now
            registry.recovery_expires_at = None
            registry.revision += 1
        else:
            raise ManagedMailError(422, "invalid_resource_action", "Unsupported resource action")

        resource.revision += 1
        db.flush()
        from hysp_mail.features.managed_mail.outbox import record_fact

        event_details = {"resource_revision": resource.revision}
        if action == "activate":
            record_fact(
                db,
                kind="resource.provisioned",
                resource_id=resource.id,
                epoch_id=resource.current_epoch_id,
                operation_id=operation_id,
                details=event_details,
            )
        elif action in {"renew", "read-only", "unsuspend", "fail"}:
            record_fact(
                db,
                kind={"renew": "resource.renewed", "read-only": "resource.read_only", "unsuspend": "resource.unsuspended", "fail": "resource.failed"}[
                    action
                ],
                resource_id=resource.id,
                epoch_id=resource.current_epoch_id,
                operation_id=operation_id,
                details=event_details,
            )
        elif action == "suspend":
            record_fact(
                db,
                kind="resource.suspended",
                resource_id=resource.id,
                epoch_id=resource.current_epoch_id,
                operation_id=operation_id,
                details={**event_details, "mode": resource.safety_suspension_mode, "reason_code": "safety"},
            )
        elif action == "transfer":
            record_fact(
                db,
                kind="resource.epoch_closed",
                resource_id=resource.id,
                epoch_id=epoch.id,
                operation_id=operation_id,
                details=event_details,
            )
            record_fact(
                db,
                kind="resource.epoch_opened",
                resource_id=resource.id,
                epoch_id=resource.current_epoch_id,
                operation_id=operation_id,
                details=event_details,
            )
        elif action == "recover":
            record_fact(
                db,
                kind="resource.epoch_opened",
                resource_id=resource.id,
                epoch_id=resource.current_epoch_id,
                operation_id=operation_id,
                details=event_details,
            )
        elif action == "retire":
            record_fact(
                db,
                kind="resource.retired",
                resource_id=resource.id,
                epoch_id=resource.current_epoch_id,
                operation_id=operation_id,
                details=event_details,
            )
        return resource_payload(resource), resource.revision, resource.id, None

    return _ensure_command(
        db,
        principal=principal,
        operation_id=operation_id,
        command_kind=f"resource.{action}",
        target_ref=str(resource_id),
        request=request,
        actor_ref=actor_ref,
        reason_code=reason_code,
        expected_revision=expected_revision,
        execute=execute,
    )


def get_operation(db: Session, *, principal: ManagedServicePrincipal, operation_id: str) -> dict[str, Any]:
    row = db.get(ManagedMailCommand, (principal.identity_id, operation_id))
    if row is None or row.command_kind == "message.mark":
        # The control-plane status surface has no Marketplace assertion. Content
        # operation identifiers and message IDs must never be returned here.
        raise ManagedMailError(404, "operation_not_found", "Operation not found")
    _assert_command_access(db, principal, row)
    return {
        "operation_id": row.operation_id,
        "command_kind": row.command_kind,
        "status": row.status,
        "target_ref": row.target_ref,
        "expected_revision": row.expected_revision,
        "applied_revision": row.applied_revision,
        "response_status": row.response_status,
        "response": row.response_json,
        "created_at": _as_utc(row.created_at).isoformat(),
        "completed_at": _as_utc(row.completed_at).isoformat(),
    }
