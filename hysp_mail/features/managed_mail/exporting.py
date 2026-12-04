"""Epoch export: one active encrypted artifact, then a one-time handoff."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy.orm import Session

from hysp_mail.auth.managed_content import MarketplaceAssertion
from hysp_mail.auth.managed_service import ManagedServicePrincipal
from hysp_mail.database.connection import get_db_session
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import ManagedMailEpochPhysicalTarget
from hysp_mail.database.models.managed_operations import ManagedExportHandoff, ManagedExportOperation
from hysp_mail.features.managed_mail.content import _authorized_resource
from hysp_mail.features.managed_mail.crypto import KeyWrapper, seal_content
from hysp_mail.features.managed_mail.kms import CloudKMSWrapper
from hysp_mail.features.managed_mail.outbox import is_opaque_operation_id, record_fact
from hysp_mail.features.managed_mail.policy import CONTENT_EXPORT_SCOPE
from hysp_mail.features.managed_mail.service import ManagedMailError, canonical_hash, utcnow
from hysp_mail.features.managed_mail.storage_targets import configured_target
from hysp_mail.storage.object_store import put_eml

_TTL = timedelta(hours=24)
_HANDOFF_TTL = timedelta(minutes=5)


def _public(row: ManagedExportOperation) -> dict:
    return {
        "operation_id": row.operation_id,
        "resource_id": str(row.resource_id),
        "ownership_epoch_id": str(row.epoch_id),
        "status": row.status,
    }


def accept_export(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    assertion: MarketplaceAssertion,
    resource_id: int,
    operation_id: str,
    wrapper: KeyWrapper,
) -> dict:
    if not is_opaque_operation_id(operation_id):
        raise ManagedMailError(422, "invalid_operation", "Unsupported export operation")
    resource = _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_EXPORT_SCOPE, lock=True)
    epoch_id = resource.current_epoch_id
    if epoch_id is None:
        raise ManagedMailError(409, "export_denied", "Managed mailbox cannot export")
    caller_hash = hashlib.sha256(assertion.subject.encode()).hexdigest()
    intent = canonical_hash({"resource_id": resource.id, "epoch_id": epoch_id, "caller": caller_hash})
    existing = db.get(ManagedExportOperation, (principal.identity_id, operation_id))
    if existing is not None:
        if existing.client_intent_hash != intent or existing.epoch_id != epoch_id:
            raise ManagedMailError(409, "operation_conflict", "Operation id was already used for a different request")
        db.rollback()
        return _public(existing)
    active = (
        db.query(ManagedExportOperation.id)
        .filter(
            ManagedExportOperation.resource_id == resource.id,
            ManagedExportOperation.epoch_id == epoch_id,
            ManagedExportOperation.status.in_(("queued", "processing")),
        )
        .first()
    )
    if active is not None:
        raise ManagedMailError(409, "export_in_progress", "This epoch already has an active export")
    messages = (
        db.query(MailMessage.id)
        .filter(MailMessage.is_managed.is_(True), MailMessage.managed_resource_id == resource.id, MailMessage.managed_epoch_id == epoch_id)
        .count()
    )
    sealed = seal_content(
        str(messages).encode(),
        wrapper=wrapper,
        resource_id=resource.id,
        epoch_id=epoch_id,
        operation_id=operation_id,
        purpose="export",
    )
    row = ManagedExportOperation(
        service_identity_id=principal.identity_id,
        operation_id=operation_id,
        resource_id=resource.id,
        epoch_id=epoch_id,
        client_intent_hash=intent,
        caller_hash=caller_hash,
        recipient_key_fingerprint=hashlib.sha256(sealed.wrapped_dek).hexdigest(),
        content_revision=1,
        byte_limit=10_000_000,
        status="queued",
        wrapped_dek=sealed.wrapped_dek,
        recipient_wrapped_dek=sealed.wrapped_dek,
        encryption_version=sealed.encryption_version,
        key_version=sealed.key_version,
        expires_at=utcnow() + _TTL,
    )
    db.add(row)
    db.commit()
    return _public(row)


def _bundle(db: Session, row: ManagedExportOperation) -> bytes:
    messages = (
        db.query(MailMessage)
        .filter(MailMessage.is_managed.is_(True), MailMessage.managed_resource_id == row.resource_id, MailMessage.managed_epoch_id == row.epoch_id)
        .order_by(MailMessage.id)
        .all()
    )
    parts = []
    for message in messages:
        parts.append(
            "\r\n".join(
                [
                    f"From: {message.from_address}",
                    f"To: {message.to_address}",
                    f"Subject: {message.subject or ''}",
                    f"Message-ID: {message.message_id or message.id}",
                    "Content-Type: text/plain; charset=utf-8",
                    "",
                    message.text_body or "",
                ]
            )
        )
    blob = ("\r\n\r\n".join(parts)).encode("utf-8")
    if len(blob) > row.byte_limit:
        raise ManagedMailError(413, "export_too_large", "Export exceeds the epoch byte limit")
    return blob


def process_exports(db: Session, *, wrapper: KeyWrapper, limit: int = 5, uploader: Callable[[str, str, bytes], None] | None = None) -> int:
    if not 1 <= limit <= 20:
        raise ValueError("Invalid export batch")
    rows = db.query(ManagedExportOperation).filter(ManagedExportOperation.status == "queued").limit(limit).all()
    done = 0
    store = uploader or (lambda bucket, key, body: put_eml(bucket, key, body))
    for row in rows:
        locked = (
            db.query(ManagedExportOperation)
            .filter_by(service_identity_id=row.service_identity_id, operation_id=row.operation_id)
            .with_for_update()
            .one()
        )
        if locked.status != "queued":
            continue
        locked.status = "processing"
        locked.attempt += 1
        try:
            backend, account, bucket = configured_target()
            target = db.get(ManagedMailEpochPhysicalTarget, (locked.resource_id, locked.epoch_id, backend, account, bucket))
            if target is None:
                raise ManagedMailError(409, "export_storage_unavailable", "Export storage target is not recorded")
            blob = _bundle(db, locked)
            sealed = seal_content(
                blob, wrapper=wrapper, resource_id=locked.resource_id, epoch_id=locked.epoch_id, operation_id=locked.operation_id, purpose="export"
            )
            object_key = f"managed/{locked.resource_id}/{locked.epoch_id}/export/{locked.operation_id}.bin"
            store(bucket, object_key, sealed.ciphertext)
        except Exception:
            locked.status = "failed"
            db.commit()
            continue
        locked.storage_backend = backend
        locked.physical_account = account
        locked.bucket = bucket
        locked.object_key = object_key
        locked.write_state = "stored"
        locked.wrapped_dek = sealed.wrapped_dek
        locked.recipient_wrapped_dek = sealed.wrapped_dek
        locked.encryption_version = sealed.encryption_version
        locked.key_version = sealed.key_version
        locked.byte_count = len(blob)
        locked.status = "ready"
        record_fact(
            db,
            kind="export.ready",
            resource_id=locked.resource_id,
            epoch_id=locked.epoch_id,
            operation_id=locked.operation_id,
            details={"export_operation_id": locked.operation_id},
        )
        db.commit()
        done += 1
    return done


def expire_exports(db: Session, *, limit: int = 20) -> int:
    now = utcnow()
    rows = (
        db.query(ManagedExportOperation).filter(ManagedExportOperation.status == "ready", ManagedExportOperation.expires_at <= now).limit(limit).all()
    )
    expired = 0
    for row in rows:
        row.status = "expired"
        row.wrapped_dek = None
        row.recipient_wrapped_dek = None
        record_fact(
            db,
            kind="export.expired",
            resource_id=row.resource_id,
            epoch_id=row.epoch_id,
            operation_id=row.operation_id,
            details={"export_operation_id": row.operation_id},
        )
        expired += 1
    db.commit()
    return expired


def mint_handoff(db: Session, *, principal: ManagedServicePrincipal, assertion: MarketplaceAssertion, resource_id: int, operation_id: str) -> str:
    resource = _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_EXPORT_SCOPE, lock=True)
    row = db.get(ManagedExportOperation, (principal.identity_id, operation_id))
    caller_hash = hashlib.sha256(assertion.subject.encode()).hexdigest()
    if (
        row is None
        or row.resource_id != resource.id
        or row.epoch_id != resource.current_epoch_id
        or row.status != "ready"
        or row.caller_hash != caller_hash
    ):
        raise ManagedMailError(404, "export_not_found", "Export is not available")
    if row.expires_at <= utcnow():
        raise ManagedMailError(410, "export_expired", "Export is no longer available")
    token = secrets.token_urlsafe(32)
    db.add(
        ManagedExportHandoff(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            service_identity_id=principal.identity_id,
            export_operation_id=operation_id,
            caller_hash=caller_hash,
            expires_at=utcnow() + _HANDOFF_TTL,
        )
    )
    db.commit()
    return token


def process_once(*, limit: int = 5) -> int:
    wrapper = CloudKMSWrapper.from_environment()
    with get_db_session() as db:
        return process_exports(db, wrapper=wrapper, limit=limit)


def expire_once(*, limit: int = 20) -> int:
    with get_db_session() as db:
        return expire_exports(db, limit=limit)
