"""Content-free, transactional managed-mail facts and fenced publication claims."""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from hysp_mail.database.models.managed_operations import ManagedMailOutbox
from hysp_mail.features.managed_mail.service import canonical_hash
from hysp_mail.utils.snowflake import generate_snowflake_id

_SOURCE = "hysp-mail"
# An explicit schema and key allowlist keeps private content out of durable facts.
_FIELDS: dict[str, frozenset[str]] = {
    "resource.provisioned": frozenset({"resource_revision"}),
    "resource.renewed": frozenset({"resource_revision"}),
    "resource.read_only": frozenset({"resource_revision"}),
    "resource.unsuspended": frozenset({"resource_revision"}),
    "resource.failed": frozenset({"resource_revision"}),
    "resource.suspended": frozenset({"resource_revision", "mode", "reason_code"}),
    "resource.epoch_opened": frozenset({"resource_revision"}),
    "resource.epoch_closed": frozenset({"resource_revision"}),
    "resource.purged": frozenset({"resource_revision"}),
    "resource.retired": frozenset({"resource_revision"}),
    "outbound.recipient_accepted": frozenset({"quantity", "unit", "provider", "outcome"}),
    "outbound.failed": frozenset({"reason_code"}),
    "outbound.ambiguous": frozenset({"reason_code"}),
    "storage.checkpointed": frozenset({"byte_count", "soft_cap_state"}),
    "export.ready": frozenset({"export_operation_id"}),
    "export.expired": frozenset({"export_operation_id"}),
}
_REASONS = frozenset({"safety", "policy", "term_expired", "authorization", "provider_rejected", "unknown"})


def is_opaque_operation_id(value: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,254}", value) is not None


def record_fact(
    db: Session,
    *,
    kind: str,
    resource_id: int,
    epoch_id: int | None,
    operation_id: str | None,
    details: dict[str, Any],
    occurred_at: datetime | None = None,
) -> ManagedMailOutbox:
    """Add a fact in the caller's transaction. Never commit/publish here."""
    if kind not in _FIELDS or details.keys() != _FIELDS[kind]:
        raise ValueError("Unsupported managed-mail event contract")
    if resource_id <= 0 or epoch_id is not None and epoch_id <= 0:
        raise ValueError("Invalid event resource or epoch")
    if operation_id is not None and not is_opaque_operation_id(operation_id):
        raise ValueError("Invalid opaque event operation identity")
    if kind == "resource.suspended" and (details["mode"] not in {"outbound", "all"} or details["reason_code"] not in _REASONS):
        raise ValueError("Unknown safety reason")
    if kind in {"outbound.failed", "outbound.ambiguous"} and details["reason_code"] not in _REASONS:
        raise ValueError("Unknown provider failure reason")
    if kind == "outbound.recipient_accepted" and details != {
        "quantity": 1,
        "unit": "accepted_recipient",
        "provider": "resend",
        "outcome": "accepted",
    }:
        raise ValueError("Acceptance must count exactly one Resend recipient")
    if any(type(value) is not int or value < 0 for key, value in details.items() if key in {"resource_revision", "byte_count"}):
        raise ValueError("Invalid event quantity or revision")
    if kind.startswith("resource.") and details["resource_revision"] < 1:
        raise ValueError("Resource revision must increase")
    if kind == "storage.checkpointed" and details["soft_cap_state"] not in {"below", "near", "over"}:
        raise ValueError("Invalid storage checkpoint")
    if kind.startswith("export.") and (details["export_operation_id"] != operation_id or not operation_id):
        raise ValueError("Export event identity mismatch")
    if kind.startswith("outbound.") and (not operation_id or epoch_id is None):
        raise ValueError("Outbound event must be operation and epoch bound")
    if kind == "resource.epoch_opened" and epoch_id is None:
        raise ValueError("Opened epoch must be identified")
    occurred_at = occurred_at or datetime.now(UTC)
    if occurred_at.tzinfo is None:
        raise ValueError("Event timestamp must include timezone")
    payload = {
        "schema_version": "v1",
        "event_type": kind,
        "occurred_at": occurred_at.astimezone(UTC).isoformat(),
        "resource_id": str(resource_id),
        "ownership_epoch_id": str(epoch_id) if epoch_id is not None else None,
        "operation_id": operation_id,
        **details,
    }
    row = ManagedMailOutbox(
        id=generate_snowflake_id(),
        source=_SOURCE,
        event_kind=kind,
        schema_version=1,
        payload=payload,
        payload_hash=canonical_hash(payload),
        resource_id=resource_id,
        epoch_id=epoch_id,
        operation_id=operation_id,
    )
    row.payload["event_id"] = str(row.id)
    row.payload_hash = canonical_hash(row.payload)
    db.add(row)
    return row


def claim_facts(db: Session, *, limit: int = 50, lease: timedelta = timedelta(minutes=2)) -> list[tuple[int, str, int, dict]]:
    if not 1 <= limit <= 100 or lease <= timedelta(0) or lease > timedelta(minutes=10):
        raise ValueError("Invalid outbox claim bounds")
    now = datetime.now(UTC)
    rows = (
        db.query(ManagedMailOutbox)
        .filter(ManagedMailOutbox.published_at.is_(None), (ManagedMailOutbox.claim_expires_at.is_(None) | (ManagedMailOutbox.claim_expires_at < now)))
        .order_by(ManagedMailOutbox.id)
        .with_for_update(skip_locked=True)
        .limit(limit)
        .all()
    )
    claimed = []
    for row in rows:
        row.attempt += 1
        row.claim_token = secrets.token_hex(24)
        row.claim_expires_at = now + lease
        claimed.append((row.id, row.claim_token, row.attempt, row.payload))
    db.commit()
    return claimed


def complete_fact(db: Session, *, event_id: int, token: str, attempt: int) -> bool:
    row = db.query(ManagedMailOutbox).filter(ManagedMailOutbox.id == event_id).with_for_update().one_or_none()
    if row is None or row.published_at is not None or row.claim_token != token or row.attempt != attempt:
        db.rollback()
        return False
    expires_at = row.claim_expires_at
    if expires_at is None or expires_at.replace(tzinfo=expires_at.tzinfo or UTC) <= datetime.now(UTC):
        db.rollback()
        return False
    row.published_at = datetime.now(UTC)
    row.claim_token = None
    row.claim_expires_at = None
    db.commit()
    return True
