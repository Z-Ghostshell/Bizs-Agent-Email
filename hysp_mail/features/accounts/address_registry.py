"""Canonical address ownership and legacy mailbox projection helpers."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    AddressRegistry,
)
from hysp_mail.protocol.addressing import (
    canonicalize_address,
    canonicalize_or_legacy_address,
)
from hysp_mail.utils.snowflake import generate_snowflake_id

LEGACY_POLICY_VERSION = "legacy-v1"


class AddressConflictError(ValueError):
    pass


def _same_owner(
    row: AddressRegistry,
    *,
    owner_kind: str,
    owner_ref: str,
    source_ref: str,
) -> bool:
    return row.owner_kind == owner_kind and row.owner_ref == owner_ref and row.source_ref == source_ref


def _is_exact_legacy_assignment(
    row: AddressRegistry,
    *,
    owner_kind: str,
    owner_ref: str,
    source_ref: str,
) -> bool:
    return (
        row.state == ADDRESS_ASSIGNED
        and row.address_kind == "legacy"
        and row.revision == 1
        and row.policy_version == LEGACY_POLICY_VERSION
        and row.service_identity_id is None
        and row.organization_ref is None
        and row.beneficiary_ref is None
        and row.claim_id is None
        and row.managed_resource_ref is None
        and row.reservation_expires_at is None
        and row.recovery_expires_at is None
        and row.retired_at is None
        and _same_owner(
            row,
            owner_kind=owner_kind,
            owner_ref=owner_ref,
            source_ref=source_ref,
        )
    )


def claim_legacy_address(
    db: Session,
    *,
    address: str,
    owner_kind: str,
    owner_ref: int | str,
    source_ref: int | str,
    allow_malformed_historical: bool = False,
) -> AddressRegistry:
    """Claim a canonical legacy address without committing.

    An exact replay is idempotent. Any different owner, managed reservation, hold,
    or retirement conflicts. The registry primary key serializes unlike legacy
    address kinds at the database boundary. ``allow_malformed_historical`` exists
    only for repairing an address already present in a legacy owner table.
    """
    normalized = canonicalize_or_legacy_address(address) if allow_malformed_historical else canonicalize_address(address)
    owner = str(owner_ref)
    source = str(source_ref)
    existing = db.get(AddressRegistry, normalized)
    if existing is not None:
        if _is_exact_legacy_assignment(
            existing,
            owner_kind=owner_kind,
            owner_ref=owner,
            source_ref=source,
        ):
            return existing
        raise AddressConflictError("This email address is already in use")

    values = {
        "normalized_address": normalized,
        "state": ADDRESS_ASSIGNED,
        "address_kind": "legacy",
        "owner_kind": owner_kind,
        "owner_ref": owner,
        "source_ref": source,
        "revision": 1,
        "policy_version": LEGACY_POLICY_VERSION,
    }
    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert
    else:
        dialect_insert = None

    if dialect_insert is None:
        row = AddressRegistry(**values)
        db.add(row)
        try:
            db.flush()
        except IntegrityError as exc:
            # The caller owns rollback because this service never commits.
            raise AddressConflictError("This email address is already in use") from exc
        return row

    statement = (
        dialect_insert(AddressRegistry)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[AddressRegistry.normalized_address])
        .returning(AddressRegistry.normalized_address)
    )
    if db.execute(statement).scalar_one_or_none() is None:
        raise AddressConflictError("This email address is already in use")
    row = db.get(AddressRegistry, normalized)
    if row is None:
        raise AddressConflictError("Address registry claim disappeared")
    return row


def release_legacy_address(
    db: Session,
    *,
    address: str,
    owner_kind: str,
    owner_ref: int | str,
    source_ref: int | str,
) -> None:
    """Release only an exact legacy ownership claim, without committing."""
    normalized = canonicalize_or_legacy_address(address)
    row = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == normalized).populate_existing().with_for_update().one_or_none()
    if row is None:
        return
    if not _is_exact_legacy_assignment(
        row,
        owner_kind=owner_kind,
        owner_ref=str(owner_ref),
        source_ref=str(source_ref),
    ):
        raise AddressConflictError("Address ownership changed; refusing stale release")
    db.delete(row)
    db.flush()


def ensure_personal_mailbox_projection(
    db: Session,
    *,
    address: str,
    user_id: int,
    owner_kinds: set[str],
) -> Mailbox:
    """Create/assert a personal mailbox projection; never transfer it implicitly."""
    normalized = canonicalize_or_legacy_address(address)
    registry = db.get(AddressRegistry, normalized)
    if registry is None or registry.state != ADDRESS_ASSIGNED:
        raise AddressConflictError("Address is not assigned in the registry")
    if registry.owner_kind not in owner_kinds or registry.owner_ref != str(user_id):
        raise AddressConflictError("Address is assigned to another owner")

    row = db.query(Mailbox).filter(Mailbox.normalized_address == normalized).first()
    if row is not None:
        if row.current_user_id not in {None, user_id}:
            raise AddressConflictError("Mailbox projection belongs to another user")
        row.current_user_id = user_id
        row.updated_at = datetime.now(UTC)
        return row

    row = Mailbox(
        id=generate_snowflake_id(),
        normalized_address=normalized,
        current_user_id=user_id,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError as exc:
        raise AddressConflictError("Mailbox projection already exists") from exc
    return row
