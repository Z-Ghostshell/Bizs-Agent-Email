"""Operator-driven recovery of managed inbound receipts from exact object evidence."""

from __future__ import annotations

from dataclasses import dataclass

from azure.core.exceptions import AzureError
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.orm import Session

from hysp_mail.database.models.managed_mail import (
    EPOCH_ACTIVE,
    EPOCH_PURGED,
    ManagedMailEpoch,
    ManagedMailEpochPhysicalTarget,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
)
from hysp_mail.features.managed_mail.ingest import (
    MAX_MANAGED_PARSE_SIZE,
    ManagedInboundUnverifiable,
    _metadata_fields,
    _stored_at,
    _valid_metadata,
    ingest_managed_inbound,
)
from hysp_mail.features.managed_mail.receipt import verify_receipt_claim
from hysp_mail.features.managed_mail.service import ManagedMailError, utcnow
from hysp_mail.features.managed_mail.storage_targets import configured_target
from hysp_mail.storage.object_store import get_object_metadata


@dataclass(frozen=True)
class ReconcileProgress:
    scanned: int
    indexed: int
    blocked: int
    next_id: int | None


def _object_claim(metadata: dict) -> str | None:
    claim = _metadata_fields(metadata).get("managed-receipt-claim")
    return claim if isinstance(claim, str) and len(claim) <= 4096 else None


def recover_admitted_write(db: Session, *, receipt_id: int) -> str:
    """Promote an ambiguous intent only on affirmative, account-bound provider evidence.

    A missing object is never evidence that a late admitted PUT cannot still land.
    The command cannot repeat the PUT or promote a pre-protocol receipt.
    """
    locator = db.get(ManagedMailInboundReceipt, receipt_id)
    if locator is None:
        raise ManagedInboundUnverifiable("Managed receipt does not exist")
    resource = db.query(ManagedMailResource).filter_by(id=locator.resource_id).populate_existing().with_for_update().one_or_none()
    epoch = (
        db.query(ManagedMailEpoch).filter_by(id=locator.epoch_id, resource_id=locator.resource_id).populate_existing().with_for_update().one_or_none()
    )
    receipt = db.query(ManagedMailInboundReceipt).filter_by(id=receipt_id).populate_existing().with_for_update().one_or_none()
    if (
        resource is None
        or epoch is None
        or receipt is None
        or receipt.resource_id != resource.id
        or receipt.epoch_id != epoch.id
        or receipt.normalized_address != resource.normalized_address
    ):
        raise ManagedInboundUnverifiable("Managed receipt binding is unavailable")
    if receipt.write_state == "stored":
        if db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) is not None or epoch.state == EPOCH_PURGED:
            raise ManagedInboundUnverifiable("Managed receipt belongs to a purged epoch")
        db.rollback()
        return "stored"
    if (
        receipt.write_state != "writing"
        or receipt.status != "pending"
        or receipt.write_admitted_at is None
        or not receipt.physical_account
        or epoch.state == EPOCH_PURGED
        or db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) is not None
        or db.get(
            ManagedMailEpochPhysicalTarget,
            (resource.id, epoch.id, receipt.storage_backend, receipt.physical_account, receipt.bucket),
        )
        is None
    ):
        raise ManagedInboundUnverifiable("Managed write cannot be recovered")
    try:
        target = configured_target()
    except ManagedMailError as exc:
        raise ManagedInboundUnverifiable("Managed storage account is unavailable") from exc
    if target != (receipt.storage_backend, receipt.physical_account, receipt.bucket):
        raise ManagedInboundUnverifiable("Managed storage account differs from captured receipt")
    try:
        metadata = get_object_metadata(receipt.bucket, receipt.object_key, backend=receipt.storage_backend, physical_account=receipt.physical_account)
    except RuntimeError as exc:
        raise ManagedInboundUnverifiable("Managed storage is unavailable") from exc
    claim = _object_claim(metadata)
    size = metadata.get("ContentLength")
    if (
        claim is None
        or not isinstance(size, int)
        or not 0 <= size <= MAX_MANAGED_PARSE_SIZE
        or _stored_at(metadata) is None
        or not _valid_metadata(metadata, receipt, claim, verify_time=False)
    ):
        raise ManagedInboundUnverifiable("Managed object evidence does not match admitted write")
    # Verify the admitted-to-completed time window, including PUTs that finish
    # after claim expiry. Roll back the in-memory transition on any failure.
    receipt.write_state = "stored"
    receipt.write_completed_at = utcnow()
    if not verify_receipt_claim(claim, receipt, stored_at=_stored_at(metadata)):
        db.rollback()
        raise ManagedInboundUnverifiable("Managed object time does not match admitted write")
    db.commit()
    return "stored"


def reconcile_stored_receipts(db: Session, *, resource_id: int, epoch_id: int, batch_size: int = 100, after_id: int = 0) -> ReconcileProgress:
    """Index one bounded page of completed receipts through normal managed verification.

    Pass the returned cursor to reach later receipts even when an earlier object
    is unavailable. Restart at zero on the next scheduled pass for retries.
    """
    if not 1 <= batch_size <= 1000 or after_id < 0:
        raise ValueError("Invalid managed reconciliation page")
    if (
        db.get(ManagedMailResource, resource_id) is None
        or db.query(ManagedMailEpoch.id).filter_by(id=epoch_id, resource_id=resource_id).one_or_none() is None
    ):
        raise ManagedInboundUnverifiable("Managed reconciliation epoch is unavailable")
    candidates = (
        db.query(ManagedMailInboundReceipt.id)
        .filter(
            ManagedMailInboundReceipt.resource_id == resource_id,
            ManagedMailInboundReceipt.epoch_id == epoch_id,
            ManagedMailInboundReceipt.status == "pending",
            ManagedMailInboundReceipt.write_state == "stored",
            ManagedMailInboundReceipt.id > after_id,
        )
        .order_by(ManagedMailInboundReceipt.id)
        .limit(batch_size + 1)
        .all()
    )
    page = [row_id for (row_id,) in candidates[:batch_size]]
    blocked = 0
    indexed = 0
    for receipt_id in page:
        try:
            receipt = db.get(ManagedMailInboundReceipt, receipt_id)
            if receipt is None:
                raise ManagedInboundUnverifiable("Managed receipt is unavailable")
            epoch = db.get(ManagedMailEpoch, receipt.epoch_id)
            if epoch is None or epoch.state != EPOCH_ACTIVE:
                raise ManagedInboundUnverifiable("Managed epoch is no longer active")
            if (receipt.storage_backend, receipt.physical_account, receipt.bucket) != configured_target():
                raise ManagedInboundUnverifiable("Managed storage account differs from captured receipt")
            try:
                metadata = get_object_metadata(
                    receipt.bucket, receipt.object_key, backend=receipt.storage_backend, physical_account=receipt.physical_account
                )
            except RuntimeError as exc:
                raise ManagedInboundUnverifiable("Managed storage is unavailable") from exc
            claim = _object_claim(metadata)
            fields = _metadata_fields(metadata)
            envelope_from = fields.get("envelopefrom")
            if claim is None or not isinstance(envelope_from, str) or len(envelope_from) > 256:
                raise ManagedInboundUnverifiable("Managed object delivery evidence is unavailable")
            notification = {
                "envelopeFrom": envelope_from,
                "receipt_id": str(receipt.id),
                "signed_claim": claim,
                "managed_resource_id": str(receipt.resource_id),
                "managed_epoch_id": str(receipt.epoch_id),
                "registry_revision": receipt.registry_revision,
                "storage_backend": receipt.storage_backend,
                "physical_account": receipt.physical_account,
                "bucket": receipt.bucket,
                "objectKey": receipt.object_key,
            }
            canonical_address = receipt.normalized_address
            db.expire_all()
            ingest_managed_inbound(db, notification, canonical_address=canonical_address)
            indexed += 1
        except (ManagedInboundUnverifiable, ManagedMailError, OSError, BotoCoreError, ClientError, AzureError):
            db.rollback()
            blocked += 1
    return ReconcileProgress(scanned=len(page), indexed=indexed, blocked=blocked, next_id=page[-1] if len(candidates) > batch_size else None)


@dataclass(frozen=True)
class SweepProgress:
    epochs: int
    scanned: int
    indexed: int
    blocked: int


def reconcile_pending_receipts(db: Session, *, batch_size: int = 100, max_epochs: int = 10) -> SweepProgress:
    """Index one page on each epoch that still has a stored pending receipt.

    A scheduler can repeat this without naming resource or epoch ids. Writing
    intents are not promoted here.
    """
    if not 1 <= batch_size <= 1000 or not 1 <= max_epochs <= 1000:
        raise ValueError("Invalid managed reconciliation sweep")
    pairs = (
        db.query(ManagedMailInboundReceipt.resource_id, ManagedMailInboundReceipt.epoch_id)
        .filter(ManagedMailInboundReceipt.status == "pending", ManagedMailInboundReceipt.write_state == "stored")
        .distinct()
        .order_by(ManagedMailInboundReceipt.resource_id, ManagedMailInboundReceipt.epoch_id)
        .limit(max_epochs)
        .all()
    )
    scanned = indexed = blocked = 0
    for resource_id, epoch_id in pairs:
        try:
            progress = reconcile_stored_receipts(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=batch_size)
        except (ManagedInboundUnverifiable, ManagedMailError):
            db.rollback()
            blocked += 1
            continue
        scanned += progress.scanned
        indexed += progress.indexed
        blocked += progress.blocked
    return SweepProgress(epochs=len(pairs), scanned=scanned, indexed=indexed, blocked=blocked)
