"""Durable managed send and reply. Resend runs only after the encrypted blob is committed."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
from sqlalchemy.orm import Session

from hysp_mail.auth.managed_content import MarketplaceAssertion
from hysp_mail.auth.managed_service import ManagedServicePrincipal
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db_session
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import SUSPENSION_NONE, SUSPENSION_OUTBOUND
from hysp_mail.database.models.managed_operations import ManagedOutboundOperation
from hysp_mail.features.mailing.resend_keys import resend_api_key_for
from hysp_mail.features.managed_mail.content import _authorized_resource
from hysp_mail.features.managed_mail.crypto import KeyWrapper, open_content, seal_content
from hysp_mail.features.managed_mail.kms import CloudKMSWrapper
from hysp_mail.features.managed_mail.outbox import is_opaque_operation_id, record_fact
from hysp_mail.features.managed_mail.policy import CONTENT_SEND_SCOPE
from hysp_mail.features.managed_mail.service import ManagedMailError, canonical_hash, effective_restriction, utcnow
from hysp_mail.utils.snowflake import generate_snowflake_id
from resend_client.client import ResendClient

_WINDOW = timedelta(hours=24)
_LEASE = timedelta(minutes=2)
_MAX_TEXT = 100_000


def _allowlist_accepts(recipient: str) -> bool:
    raw = get_settings().MANAGED_MAIL_RECIPIENT_ALLOWLIST.strip()
    if not raw:
        return False
    if raw == "*":
        return True
    return recipient in {item.strip().lower() for item in raw.split(",") if item.strip()}


def _intent(kind: str, recipient: str, subject: str, text: str, reply_to_message_id: int | None) -> str:
    return canonical_hash({"kind": kind, "to": recipient, "subject": subject, "text": text, "reply_to_message_id": reply_to_message_id})


def _rfc822(*, sender: str, recipient: str, subject: str, text: str, message_id: str, in_reply_to: str | None, when: datetime) -> bytes:
    headers = [
        f"From: {sender}",
        f"To: {recipient}",
        f"Subject: {subject}",
        f"Message-ID: {message_id}",
        f"Date: {format_datetime(when)}",
        "MIME-Version: 1.0",
        "Content-Type: text/plain; charset=utf-8",
    ]
    if in_reply_to:
        headers.append(f"In-Reply-To: {in_reply_to}")
        headers.append(f"References: {in_reply_to}")
    return ("\r\n".join(headers) + "\r\n\r\n" + text).encode("utf-8")


def _public(row: ManagedOutboundOperation) -> dict:
    return {
        "operation_id": row.operation_id,
        "resource_id": str(row.resource_id),
        "ownership_epoch_id": str(row.epoch_id),
        "status": row.status,
        "kind": row.kind,
    }


def accept_outbound(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    assertion: MarketplaceAssertion,
    resource_id: int,
    operation_id: str,
    kind: str,
    recipient: str,
    subject: str,
    text: str,
    reply_message_id: int | None,
    wrapper: KeyWrapper,
) -> dict:
    """Commit one encrypted send. A changed body under the same operation id conflicts."""
    if kind not in {"send", "reply"} or not is_opaque_operation_id(operation_id):
        raise ManagedMailError(422, "invalid_operation", "Unsupported outbound operation")
    subject = subject.strip()
    text = text.strip()
    if not text or len(text) > _MAX_TEXT:
        raise ManagedMailError(422, "invalid_outbound", "Managed send accepts one plain-text recipient")
    resource = _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_SEND_SCOPE, lock=True)
    if effective_restriction(resource) != SUSPENSION_NONE:
        raise ManagedMailError(409, "outbound_denied", "Managed mailbox cannot send")
    epoch_id = resource.current_epoch_id
    if epoch_id is None:
        raise ManagedMailError(409, "outbound_denied", "Managed mailbox cannot send")
    in_reply_to = None
    thread_id = None
    if kind == "reply":
        if reply_message_id is None:
            raise ManagedMailError(422, "invalid_outbound", "Reply requires the current-epoch message")
        prior = (
            db.query(MailMessage)
            .filter(
                MailMessage.id == reply_message_id,
                MailMessage.is_managed.is_(True),
                MailMessage.managed_resource_id == resource.id,
                MailMessage.managed_epoch_id == epoch_id,
            )
            .one_or_none()
        )
        if prior is None:
            raise ManagedMailError(404, "content_not_found", "Managed mail content not found")
        in_reply_to = prior.message_id
        thread_id = prior.thread_id
        recipient = (prior.from_address or "").strip().lower()
        if not subject:
            subject = f"Re: {prior.subject or ''}"[:200]
    recipient = recipient.strip().lower()
    if recipient.count("@") != 1 or any(ch in recipient for ch in " ,;<>") or not subject or len(subject) > 200 or "\n" in subject or "\r" in subject:
        raise ManagedMailError(422, "invalid_outbound", "Managed send accepts one plain-text recipient")
    if not _allowlist_accepts(recipient):
        raise ManagedMailError(403, "recipient_not_allowed", "Recipient is outside the managed allowlist")
    intent = _intent(kind, recipient, subject, text, reply_message_id)
    existing = db.get(ManagedOutboundOperation, (principal.identity_id, operation_id))
    if existing is not None:
        if existing.client_intent_hash != intent or existing.resource_id != resource.id or existing.epoch_id != epoch_id or existing.kind != kind:
            raise ManagedMailError(409, "operation_conflict", "Operation id was already used for a different request")
        db.rollback()
        return _public(existing)
    when = utcnow()
    message_id = f"<{operation_id}@{resource.normalized_address.split('@', 1)[-1]}>"
    blob = _rfc822(
        sender=resource.normalized_address,
        recipient=recipient,
        subject=subject,
        text=text,
        message_id=message_id,
        in_reply_to=in_reply_to,
        when=when,
    )
    sealed = seal_content(blob, wrapper=wrapper, resource_id=resource.id, epoch_id=epoch_id, operation_id=operation_id, purpose="outbound")
    row = ManagedOutboundOperation(
        service_identity_id=principal.identity_id,
        operation_id=operation_id,
        resource_id=resource.id,
        epoch_id=epoch_id,
        kind=kind,
        client_intent_hash=intent,
        policy_version="managed-outbound-v1",
        policy_snapshot={"recipient_units": 1, "thread_id": str(thread_id) if thread_id else None},
        provider_idempotency_key="mm-" + hashlib.sha256(f"{principal.identity_id}:{operation_id}".encode()).hexdigest(),
        provider_window_ends_at=when + _WINDOW,
        encryption_version=sealed.encryption_version,
        key_version=sealed.key_version,
        nonce=sealed.nonce,
        wrapped_dek=sealed.wrapped_dek,
        ciphertext=sealed.ciphertext,
        status="prepared",
    )
    db.add(row)
    db.commit()
    return _public(row)


def _finalize(
    db: Session,
    row: ManagedOutboundOperation,
    *,
    token: str,
    attempt: int,
    status: str,
    provider_message_id: str | None,
    fact: str,
    reason: str | None,
    plaintext: bytes | None = None,
) -> bool:
    current = (
        db.query(ManagedOutboundOperation)
        .filter_by(service_identity_id=row.service_identity_id, operation_id=row.operation_id)
        .with_for_update()
        .one_or_none()
    )
    if current is None or current.claim_token != token or current.attempt != attempt or current.status != "dispatching":
        db.rollback()
        return False
    current.status = status
    current.claim_token = None
    current.claim_expires_at = None
    current.provider_message_id = provider_message_id
    if status == "accepted":
        current.accepted_at = utcnow()
        _index_accepted(db, current, plaintext or b"")
        record_fact(
            db,
            kind="outbound.recipient_accepted",
            resource_id=current.resource_id,
            epoch_id=current.epoch_id,
            operation_id=current.operation_id,
            details={"quantity": 1, "unit": "accepted_recipient", "provider": "resend", "outcome": "accepted"},
        )
    else:
        record_fact(
            db,
            kind=fact,
            resource_id=current.resource_id,
            epoch_id=current.epoch_id,
            operation_id=current.operation_id,
            details={"reason_code": reason or "unknown"},
        )
    db.commit()
    return True


def _header_fields(plaintext: bytes) -> tuple[dict[str, str], str]:
    text = plaintext.decode("utf-8")
    header, _, body = text.partition("\r\n\r\n")
    fields: dict[str, str] = {}
    for line in header.split("\r\n"):
        if ":" in line:
            name, value = line.split(":", 1)
            fields[name.strip().lower()] = value.strip()
    return fields, body


def _index_accepted(db: Session, row: ManagedOutboundOperation, plaintext: bytes) -> None:
    fields, body = _header_fields(plaintext)
    thread_id = row.policy_snapshot.get("thread_id")
    thread = db.get(EmailThread, int(thread_id)) if thread_id else None
    if thread is None or thread.managed_epoch_id != row.epoch_id:
        thread = EmailThread(
            id=generate_snowflake_id(),
            is_managed=True,
            managed_resource_id=row.resource_id,
            managed_epoch_id=row.epoch_id,
            subject=fields.get("subject") or "(no subject)",
            participants=[fields.get("from", ""), fields.get("to", "")],
            last_activity_at=utcnow(),
            message_count=0,
            status="active",
        )
        db.add(thread)
        db.flush()
    db.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=thread.id,
            is_managed=True,
            managed_resource_id=row.resource_id,
            managed_epoch_id=row.epoch_id,
            managed_outbound_operation_id=row.operation_id,
            direction="outbound",
            from_address=fields.get("from", ""),
            to_address=fields.get("to", ""),
            subject=fields.get("subject") or "(no subject)",
            text_body=body,
            message_id=fields.get("message-id"),
            occurred_at=utcnow(),
        )
    )
    thread.message_count = int(thread.message_count or 0) + 1
    thread.last_activity_at = utcnow()


def dispatch_outbound_batch(
    db: Session, *, wrapper: KeyWrapper, limit: int = 10, sender: Callable[[ManagedOutboundOperation, bytes], str] | None = None
) -> int:
    """Claim prepared sends, call Resend outside the lock, and fence the result.

    A lost provider response stays dispatching until the snapshotted window ends,
    then becomes review_required. The same provider idempotency key is reused.
    """
    if not 1 <= limit <= 50:
        raise ValueError("Invalid outbound dispatch batch")
    now = utcnow()
    rows = (
        db.query(ManagedOutboundOperation)
        .filter(
            ManagedOutboundOperation.status.in_(("prepared", "dispatching")),
            (ManagedOutboundOperation.claim_expires_at.is_(None) | (ManagedOutboundOperation.claim_expires_at < now)),
        )
        .order_by(ManagedOutboundOperation.created_at)
        .limit(limit)
        .all()
    )
    claimed: list[tuple[ManagedOutboundOperation, str, int]] = []
    for row in rows:
        locked = (
            db.query(ManagedOutboundOperation)
            .filter_by(service_identity_id=row.service_identity_id, operation_id=row.operation_id)
            .with_for_update()
            .one()
        )
        resource_restriction = effective_restriction_for(db, locked)
        if locked.provider_window_ends_at <= now and locked.status == "dispatching":
            locked.status = "review_required"
            locked.claim_token = None
            locked.claim_expires_at = None
            record_fact(
                db,
                kind="outbound.ambiguous",
                resource_id=locked.resource_id,
                epoch_id=locked.epoch_id,
                operation_id=locked.operation_id,
                details={"reason_code": "unknown"},
            )
            continue
        if resource_restriction != SUSPENSION_NONE:
            locked.status = "rejected"
            record_fact(
                db,
                kind="outbound.failed",
                resource_id=locked.resource_id,
                epoch_id=locked.epoch_id,
                operation_id=locked.operation_id,
                details={"reason_code": "authorization"},
            )
            continue
        locked.status = "dispatching"
        locked.attempt += 1
        locked.claim_token = hashlib.sha256(f"{locked.operation_id}:{locked.attempt}:{now.timestamp()}".encode()).hexdigest()[:64]
        locked.claim_expires_at = now + _LEASE
        claimed.append((locked, locked.claim_token, locked.attempt))
    db.commit()
    delivered = 0
    for row, token, attempt in claimed:
        try:
            from hysp_mail.features.managed_mail.crypto import SealedContent

            plaintext = open_content(
                SealedContent(row.encryption_version, row.key_version, row.nonce or b"", row.wrapped_dek or b"", row.ciphertext or b""),
                wrapper=wrapper,
                resource_id=row.resource_id,
                epoch_id=row.epoch_id,
                operation_id=row.operation_id,
                purpose="outbound",
            )
            provider_id = (sender or _resend)(row, plaintext)
        except httpx.HTTPStatusError as exc:
            if 400 <= exc.response.status_code < 500 and _finalize(
                db, row, token=token, attempt=attempt, status="rejected", provider_message_id=None, fact="outbound.failed", reason="provider_rejected"
            ):
                delivered += 1
            continue
        except Exception:
            continue
        if _finalize(
            db,
            row,
            token=token,
            attempt=attempt,
            status="accepted",
            provider_message_id=provider_id,
            fact="outbound.recipient_accepted",
            reason=None,
            plaintext=plaintext,
        ):
            delivered += 1
    return delivered


def effective_restriction_for(db: Session, row: ManagedOutboundOperation) -> str:
    from hysp_mail.database.models.managed_mail import ManagedMailResource

    resource = db.get(ManagedMailResource, row.resource_id)
    if resource is None or resource.current_epoch_id != row.epoch_id:
        return SUSPENSION_OUTBOUND
    return effective_restriction(resource)


def _resend(row: ManagedOutboundOperation, plaintext: bytes) -> str:
    fields, body = _header_fields(plaintext)
    sender = fields.get("from", "")
    key = resend_api_key_for(sender)
    if not key:
        raise RuntimeError("Managed outbound provider is not configured")
    result = ResendClient(key).send_email(
        from_addr=sender,
        to=fields.get("to", ""),
        subject=fields.get("subject", ""),
        text=body,
        headers={"Message-ID": fields["message-id"]} if fields.get("message-id") else None,
        idempotency_key=row.provider_idempotency_key,
    )
    if not result.resend_id:
        raise RuntimeError("Managed outbound provider returned no id")
    return result.resend_id


def outbound_status(db: Session, *, service_identity_id: int, operation_id: str) -> dict | None:
    row = db.get(ManagedOutboundOperation, (service_identity_id, operation_id))
    if row is None:
        return None
    return _public(row)


def dispatch_once(*, limit: int = 10) -> int:
    wrapper = CloudKMSWrapper.from_environment()
    with get_db_session() as db:
        return dispatch_outbound_batch(db, wrapper=wrapper, limit=limit)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
