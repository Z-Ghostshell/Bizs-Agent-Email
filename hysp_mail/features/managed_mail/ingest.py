"""Fail-closed materialization of one verifiably epoch-bound inbound receipt."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    EPOCH_ACTIVE,
    OWNER_MANAGED_MAILBOX,
    RESOURCE_ACTIVE,
    RESOURCE_READ_ONLY,
    AddressRegistry,
    ManagedMailEpoch,
    ManagedMailEpochPhysicalTarget,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
)
from hysp_mail.features.managed_mail.receipt import verify_receipt_claim
from hysp_mail.features.managed_mail.service import ManagedMailError, _as_utc, effective_restriction, utcnow
from hysp_mail.features.managed_mail.storage_targets import configured_target
from hysp_mail.protocol.parse import parse_eml
from hysp_mail.storage.object_store import ObjectSizeExceeded, fetch_eml, get_object_metadata
from hysp_mail.utils.snowflake import generate_snowflake_id

MAX_MANAGED_PARSE_SIZE = 10 * 1024 * 1024


class ManagedInboundUnverifiable(ValueError):
    """The notification cannot be used to materialize managed content."""


def _decimal_id(value: object) -> int:
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ManagedInboundUnverifiable("Invalid managed receipt identifier")
    number = int(value)
    if str(number) != value or number <= 0 or number > 2**63 - 1:
        raise ManagedInboundUnverifiable("Invalid managed receipt identifier")
    return number


def _stored_at(metadata: dict) -> datetime | None:
    value = metadata.get("LastModified")
    if isinstance(value, datetime):
        return _as_utc(value)
    return None


def _metadata_fields(metadata: dict) -> dict[str, object]:
    fields = metadata.get("Metadata")
    if not isinstance(fields, dict):
        return {}
    return {str(key).lower().replace("_", "-"): value for key, value in fields.items()}


def _valid_metadata(metadata: dict, receipt: ManagedMailInboundReceipt, notification_claim: str, *, verify_time: bool = True) -> bool:
    normalized = _metadata_fields(metadata)
    stored_claim = normalized.get("managed-receipt-claim")
    return (
        isinstance(stored_claim, str)
        and stored_claim == notification_claim
        and normalized.get("managed-receipt-id") == str(receipt.id)
        and normalized.get("managed-resource-id") == str(receipt.resource_id)
        and normalized.get("managed-epoch-id") == str(receipt.epoch_id)
        and normalized.get("registry-revision") == str(receipt.registry_revision)
        and normalized.get("storage-backend") == receipt.storage_backend
        and normalized.get("physical-account") == receipt.physical_account
        and normalized.get("bucket") == receipt.bucket
        and (not verify_time or verify_receipt_claim(stored_claim, receipt, stored_at=_stored_at(metadata)))
    )


def _reply_thread(db: Session, receipt: ManagedMailInboundReceipt, reference_ids: list[str]) -> EmailThread | None:
    if not reference_ids:
        return None
    candidate_ids = (
        db.query(MailMessage.thread_id)
        .filter(
            MailMessage.is_managed.is_(True),
            MailMessage.managed_resource_id == receipt.resource_id,
            MailMessage.managed_epoch_id == receipt.epoch_id,
            MailMessage.message_id.in_(reference_ids),
        )
        .order_by(MailMessage.occurred_at.desc(), MailMessage.id.desc())
        .limit(20)
        .all()
    )
    for (thread_id,) in candidate_ids:
        thread = (
            db.query(EmailThread)
            .filter(
                EmailThread.id == thread_id,
                EmailThread.is_managed.is_(True),
                EmailThread.managed_resource_id == receipt.resource_id,
                EmailThread.managed_epoch_id == receipt.epoch_id,
            )
            .with_for_update()
            .one_or_none()
        )
        if thread is not None:
            return thread
    return None


def ingest_managed_inbound(db: Session, data: dict, *, canonical_address: str) -> int | None:
    """Verify inventory, claim, object metadata and epoch *before* fetching MIME bytes.

    A delayed old-epoch notification can still be stored during an active transfer,
    but can never acquire the replacement epoch or be routed into legacy readers.
    """
    receipt_id = _decimal_id(data.get("receipt_id"))
    claim = data.get("signed_claim")
    if not isinstance(claim, str) or len(claim) > 4096:
        raise ManagedInboundUnverifiable("Managed inbound claim is missing")
    locator = db.get(ManagedMailInboundReceipt, receipt_id)
    if locator is None or locator.normalized_address != canonical_address:
        raise ManagedInboundUnverifiable("Managed receipt binding is absent")
    resource = db.query(ManagedMailResource).filter(ManagedMailResource.id == locator.resource_id).populate_existing().with_for_update().one_or_none()
    epoch = (
        db.query(ManagedMailEpoch)
        .filter(ManagedMailEpoch.id == locator.epoch_id, ManagedMailEpoch.resource_id == locator.resource_id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    receipt = (
        db.query(ManagedMailInboundReceipt).filter(ManagedMailInboundReceipt.id == receipt_id).populate_existing().with_for_update().one_or_none()
    )
    if (
        receipt is None
        or receipt.normalized_address != canonical_address
        or receipt.resource_id != locator.resource_id
        or receipt.epoch_id != locator.epoch_id
    ):
        raise ManagedInboundUnverifiable("Managed receipt binding changed")
    expected_notification = {
        "managed_resource_id": str(receipt.resource_id),
        "managed_epoch_id": str(receipt.epoch_id),
        "registry_revision": receipt.registry_revision,
        "storage_backend": receipt.storage_backend,
        "physical_account": receipt.physical_account,
        "bucket": receipt.bucket,
        "objectKey": receipt.object_key,
    }
    if any(data.get(key) != value for key, value in expected_notification.items()):
        raise ManagedInboundUnverifiable("Managed notification does not match captured receipt")
    registry = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == receipt.normalized_address).populate_existing().one_or_none()
    if (
        resource is None
        or epoch is None
        or epoch.resource_id != resource.id
        or resource.normalized_address != receipt.normalized_address
        or registry is None
        or registry.normalized_address != receipt.normalized_address
        or db.get(ManagedMailPurgeWatermark, (receipt.resource_id, receipt.epoch_id)) is not None
        or epoch.state != EPOCH_ACTIVE
        or not epoch.physical_targets_initialized
        or not receipt.physical_account
        or resource.current_epoch_id != epoch.id
        or resource.lifecycle_state not in {RESOURCE_ACTIVE, RESOURCE_READ_ONLY}
        or resource.read_access_until is None
        or (_as_utc(resource.read_access_until) or utcnow()) <= utcnow()
        or effective_restriction(resource) == "all"
        or registry.state != ADDRESS_ASSIGNED
        or registry.owner_kind != OWNER_MANAGED_MAILBOX
        or registry.owner_ref != str(resource.id)
        or registry.service_identity_id != resource.service_identity_id
        or registry.address_kind != "managed"
        or registry.source_ref != resource.platform_resource_ref
        or registry.managed_resource_ref != resource.platform_resource_ref
        or registry.organization_ref != resource.organization_ref
        or registry.beneficiary_ref != resource.beneficiary_ref
        or registry.revision != receipt.registry_revision
        or receipt.status not in {"pending", "indexed"}
        or receipt.write_state != "stored"
    ):
        raise ManagedInboundUnverifiable("Managed receipt is no longer materializable")
    existing = db.query(MailMessage).filter(MailMessage.managed_receipt_id == receipt.id).one_or_none()
    if existing is not None:
        if existing.managed_epoch_id != epoch.id or existing.managed_resource_id != resource.id or receipt.status != "indexed":
            raise ManagedInboundUnverifiable("Managed receipt content binding is inconsistent")
        return existing.id
    if receipt.status != "pending":
        raise ManagedInboundUnverifiable("Managed receipt index is inconsistent")

    if (
        db.get(
            ManagedMailEpochPhysicalTarget,
            (receipt.resource_id, receipt.epoch_id, receipt.storage_backend, receipt.physical_account, receipt.bucket),
        )
        is None
    ):
        raise ManagedInboundUnverifiable("Managed storage target is not anchored")
    try:
        target = configured_target()
    except ManagedMailError as exc:
        raise ManagedInboundUnverifiable("Managed storage account is unavailable") from exc
    if target != (receipt.storage_backend, receipt.physical_account, receipt.bucket):
        raise ManagedInboundUnverifiable("Managed storage account differs from captured receipt")
    metadata = get_object_metadata(receipt.bucket, receipt.object_key, backend=receipt.storage_backend, physical_account=receipt.physical_account)
    if not _valid_metadata(metadata, receipt, claim):
        raise ManagedInboundUnverifiable("Managed object evidence does not match receipt")
    size = metadata.get("ContentLength")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0 or size > MAX_MANAGED_PARSE_SIZE:
        raise ManagedInboundUnverifiable("Managed MIME size is not safely parseable")
    try:
        raw = fetch_eml(
            receipt.bucket,
            receipt.object_key,
            backend=receipt.storage_backend,
            physical_account=receipt.physical_account,
            max_bytes=size,
        )
    except ObjectSizeExceeded as exc:
        raise ManagedInboundUnverifiable("Managed MIME size differs from stored evidence") from exc
    if len(raw) != size:
        raise ManagedInboundUnverifiable("Managed MIME size differs from stored evidence")
    parsed = parse_eml(raw)
    from_address = parsed.header_from or str(data.get("envelopeFrom") or "")
    subject = (parsed.subject or "").strip() or None
    to_address = receipt.normalized_address
    reference_ids = [parsed.in_reply_to.strip()] if parsed.in_reply_to else []
    reference_ids.extend(token.strip() for token in (parsed.references or "").split() if token.strip())
    thread = _reply_thread(db, receipt, reference_ids)
    if thread is None:
        thread = EmailThread(
            id=generate_snowflake_id(),
            is_managed=True,
            managed_resource_id=resource.id,
            managed_epoch_id=epoch.id,
            user_id=None,
            group_id=None,
            mailbox_id=None,
            subject=subject or "(no subject)",
            participants=sorted({from_address.lower(), to_address}),
            message_count=0,
        )
        db.add(thread)
        db.flush()
    stored_at = _stored_at(metadata) or utcnow()
    occurred_at = _as_utc(stored_at) or stored_at.replace(tzinfo=UTC)
    message = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        is_managed=True,
        managed_resource_id=resource.id,
        managed_epoch_id=epoch.id,
        managed_receipt_id=receipt.id,
        direction="inbound",
        from_address=from_address,
        envelope_from=str(data.get("envelopeFrom") or "") or None,
        to_address=to_address,
        subject=subject,
        message_id=parsed.message_id_header,
        in_reply_to=parsed.in_reply_to,
        references_header=parsed.references,
        text_body=parsed.text_body or "",
        html_body=parsed.html_body,
        r2_object_key=receipt.object_key,
        r2_bucket=receipt.bucket,
        raw_size=size,
        has_attachments=parsed.has_attachments,
        attachment_meta=parsed.attachment_meta or None,
        inbox_status="unread",
        occurred_at=occurred_at,
    )
    db.add(message)
    thread.message_count += 1
    thread.last_activity_at = max(_as_utc(thread.last_activity_at) or occurred_at, occurred_at)
    receipt.status = "indexed"
    receipt.indexed_at = utcnow()
    db.commit()
    return message.id
