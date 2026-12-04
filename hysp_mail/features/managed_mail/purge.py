"""Resumable, fail-closed purge of one immutable managed-mail ownership epoch.

Run repeatedly from the operator CLI. Each call commits at most one bounded unit of
work. Backend-qualified epoch targets remain durable through receipt compaction,
so an empty epoch or a crashed step can still relist every storage location.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from azure.core.exceptions import AzureError
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    ADDRESS_RECOVERY_HOLD,
    EPOCH_ACTIVE,
    EPOCH_PURGED,
    EPOCH_PURGING,
    EPOCH_SEALED,
    RESOURCE_ACTIVE,
    RESOURCE_PURGED,
    RESOURCE_PURGING,
    RESOURCE_READ_ONLY,
    AddressRegistry,
    ManagedMailCommand,
    ManagedMailEpoch,
    ManagedMailEpochPhysicalTarget,
    ManagedMailEpochStorageTarget,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
)
from hysp_mail.database.models.managed_operations import (
    ManagedExportHandoff,
    ManagedExportOperation,
    ManagedMailContentRevision,
    ManagedOutboundOperation,
)
from hysp_mail.database.models.managed_sso import ManagedMailSSOExchange, ManagedMailWebSession
from hysp_mail.storage import object_store
from hysp_mail.storage.physical_account import UnknownPhysicalAccount

# Receipt expiry bounds admission, not provider PUT completion. A timed-out PUT
# could commit after any finite grace window; only durable completion fences it.
_STORAGE_BACKENDS = frozenset({"r2", "azure_blob"})
_MAX_STORAGE_TARGETS = 32


class PurgeBlocked(RuntimeError):
    """Inventory, state, or storage could not be verified; retry after repair."""


@dataclass(frozen=True)
class PurgeProgress:
    resource_id: int
    epoch_id: int
    state: str
    deleted: int = 0


def _prefix(resource_id: int, epoch_id: int) -> str:
    return f"managed/{resource_id}/{epoch_id}/"


def _targets(db: Session, epoch: ManagedMailEpoch) -> list[tuple[str, str, str]]:
    """Never infer an old physical account from a bucket or current settings."""
    if not epoch.storage_targets_initialized or not epoch.physical_targets_initialized:
        raise PurgeBlocked("Epoch physical storage provenance requires operator reconciliation")
    rows = (
        db.query(
            ManagedMailEpochPhysicalTarget.storage_backend,
            ManagedMailEpochPhysicalTarget.physical_account,
            ManagedMailEpochPhysicalTarget.bucket,
        )
        .filter(ManagedMailEpochPhysicalTarget.resource_id == epoch.resource_id, ManagedMailEpochPhysicalTarget.epoch_id == epoch.id)
        .order_by(
            ManagedMailEpochPhysicalTarget.storage_backend,
            ManagedMailEpochPhysicalTarget.physical_account,
            ManagedMailEpochPhysicalTarget.bucket,
        )
        .limit(_MAX_STORAGE_TARGETS + 1)
        .all()
    )
    if (
        not rows
        or len(rows) > _MAX_STORAGE_TARGETS
        or any(backend not in _STORAGE_BACKENDS or not account or not bucket for backend, account, bucket in rows)
    ):
        raise PurgeBlocked("Epoch physical object inventory is missing, invalid, or exceeds the bounded target limit")
    # The older backend+bucket table is retained until independent historical
    # reconciliation. An unmatched entry could point to another account and must
    # not disappear from purge merely because no physical row was recorded.
    old_targets = (
        db.query(ManagedMailEpochStorageTarget.storage_backend, ManagedMailEpochStorageTarget.bucket)
        .filter(ManagedMailEpochStorageTarget.resource_id == epoch.resource_id, ManagedMailEpochStorageTarget.epoch_id == epoch.id)
        .limit(_MAX_STORAGE_TARGETS + 1)
        .all()
    )
    if len(old_targets) > _MAX_STORAGE_TARGETS or {tuple(row) for row in old_targets} != {(backend, bucket) for backend, _, bucket in rows}:
        raise PurgeBlocked("Epoch backend inventory has unverified physical accounts")
    return [(backend, account, bucket) for backend, account, bucket in rows]


def _check_receipts(db: Session, resource_id: int, epoch_id: int, prefix: str, targets: list[tuple[str, str, str]]) -> None:
    # SQL predicates avoid ever materializing an unbounded set of receipt keys.
    bad = (
        db.query(ManagedMailInboundReceipt.id)
        .filter(
            ManagedMailInboundReceipt.resource_id == resource_id,
            ManagedMailInboundReceipt.epoch_id == epoch_id,
            or_(
                ~ManagedMailInboundReceipt.object_key.startswith(prefix),
                ManagedMailInboundReceipt.bucket == "",
                ManagedMailInboundReceipt.physical_account.is_(None),
                ManagedMailInboundReceipt.physical_account == "",
                ~ManagedMailInboundReceipt.storage_backend.in_(_STORAGE_BACKENDS),
                ~db.query(ManagedMailEpochPhysicalTarget.resource_id)
                .filter(
                    ManagedMailEpochPhysicalTarget.resource_id == ManagedMailInboundReceipt.resource_id,
                    ManagedMailEpochPhysicalTarget.epoch_id == ManagedMailInboundReceipt.epoch_id,
                    ManagedMailEpochPhysicalTarget.storage_backend == ManagedMailInboundReceipt.storage_backend,
                    ManagedMailEpochPhysicalTarget.physical_account == ManagedMailInboundReceipt.physical_account,
                    ManagedMailEpochPhysicalTarget.bucket == ManagedMailInboundReceipt.bucket,
                )
                .exists(),
            ),
        )
        .first()
    )
    if bad:
        raise PurgeBlocked("Epoch receipt inventory contains an invalid object target")
    if not targets:
        raise PurgeBlocked("Epoch has no storage targets")


def _due(resource: ManagedMailResource, epoch: ManagedMailEpoch, now: datetime) -> bool:
    def utc(value: datetime | None) -> datetime | None:
        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value.astimezone(UTC) if value else None

    if epoch.resource_id != resource.id or epoch.state == EPOCH_PURGED:
        return False
    if epoch.id == resource.current_epoch_id:
        # A sealed epoch is never the current holder. The current active epoch
        # can be purged even if a delayed scheduler did not transition read-only.
        deadline = utc(resource.read_access_until)
        return (
            epoch.state in {EPOCH_ACTIVE, EPOCH_PURGING}
            and resource.lifecycle_state in {RESOURCE_ACTIVE, RESOURCE_READ_ONLY, RESOURCE_PURGING}
            and deadline is not None
            and deadline <= now
        )
    deadline = utc(epoch.content_purge_at)
    return epoch.state in {EPOCH_SEALED, EPOCH_PURGING} and epoch.sealed_at is not None and deadline is not None and deadline <= now


def _mark_purging(db: Session, resource: ManagedMailResource, epoch: ManagedMailEpoch, now: datetime) -> None:
    if epoch.state != EPOCH_PURGING:
        epoch.state = EPOCH_PURGING
    if epoch.id != resource.current_epoch_id:
        return  # A former holder must not change the current holder's state/address.
    registry = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == resource.normalized_address).with_for_update().one_or_none()
    if (
        registry is None
        or registry.owner_ref != str(resource.id)
        or registry.owner_kind != "managed_mailbox"
        or registry.service_identity_id != resource.service_identity_id
        or registry.state not in {ADDRESS_ASSIGNED, ADDRESS_RECOVERY_HOLD}
    ):
        raise PurgeBlocked("Managed address binding cannot be verified")
    if resource.lifecycle_state != RESOURCE_PURGING:
        resource.lifecycle_state = RESOURCE_PURGING
        resource.sso_revocation_version += 1
        resource.purging_started_at = now
        resource.revision += 1
    if registry.state != ADDRESS_RECOVERY_HOLD:
        registry.state = ADDRESS_RECOVERY_HOLD
        registry.recovery_expires_at = resource.recovery_expires_at
        registry.revision += 1


def _remove_messages(db: Session, resource_id: int, epoch_id: int, prefix: str, limit: int, targets: list[tuple[str, str, str]]) -> int:
    messages = (
        db.query(MailMessage)
        .filter(MailMessage.managed_resource_id == resource_id, MailMessage.managed_epoch_id == epoch_id, MailMessage.is_managed.is_(True))
        .order_by(MailMessage.id)
        .limit(limit)
        .all()
    )
    for message in messages:
        if message.direction == "outbound":
            operation = (
                db.query(ManagedOutboundOperation)
                .filter(
                    ManagedOutboundOperation.operation_id == message.managed_outbound_operation_id,
                    ManagedOutboundOperation.resource_id == resource_id,
                    ManagedOutboundOperation.epoch_id == epoch_id,
                )
                .one_or_none()
            )
            if (
                operation is None
                or operation.status not in {"accepted", "rejected", "review_required", "cancelled"}
                or message.managed_receipt_id is not None
                or message.r2_object_key is not None
                or message.r2_bucket is not None
                or message.text_body
                or message.subject
            ):
                raise PurgeBlocked("Outbound projection lacks safe operation provenance")
        elif message.direction == "inbound":
            if (
                not message.r2_object_key
                or not message.r2_bucket
                or not message.managed_receipt_id
                or message.managed_outbound_operation_id is not None
                or not message.r2_object_key.startswith(prefix)
            ):
                raise PurgeBlocked("Indexed object lacks exact receipt provenance")
            receipt = db.get(ManagedMailInboundReceipt, message.managed_receipt_id)
            if (
                receipt is None
                or receipt.resource_id != resource_id
                or receipt.epoch_id != epoch_id
                or receipt.status != "indexed"
                or receipt.physical_account is None
                or receipt.object_key != message.r2_object_key
                or receipt.bucket != message.r2_bucket
                or (receipt.storage_backend, receipt.physical_account, receipt.bucket) not in targets
            ):
                raise PurgeBlocked("Indexed object receipt does not match the physical epoch inventory")
        else:
            raise PurgeBlocked("Indexed message has unknown direction")
        db.delete(message)
    db.flush()
    return len(messages)


def _remove_threads(db: Session, resource_id: int, epoch_id: int, limit: int) -> int:
    threads = (
        db.query(EmailThread)
        .filter(EmailThread.managed_resource_id == resource_id, EmailThread.managed_epoch_id == epoch_id, EmailThread.is_managed.is_(True))
        .order_by(EmailThread.id)
        .limit(limit)
        .all()
    )
    for thread in threads:
        if db.query(MailMessage.id).filter(MailMessage.thread_id == thread.id).first():
            raise PurgeBlocked("Epoch thread has messages outside the epoch boundary")
        db.delete(thread)
    db.flush()
    return len(threads)


def _remove_sso_credentials(db: Session, resource_id: int, epoch_id: int, limit: int) -> int:
    for model in (ManagedMailSSOExchange, ManagedMailWebSession):
        rows = db.query(model).filter(model.resource_id == resource_id, model.epoch_id == epoch_id).order_by(model.id).limit(limit).all()
        if rows:
            for row in rows:
                db.delete(row)
            db.flush()
            return len(rows)
    return 0


def _check_unbound_mark_commands(db: Session, resource_id: int) -> None:
    # Historical commands cannot be assigned by message ID, timing, or the
    # resource's current epoch. An unbound row may belong to any holder.
    if (
        db.query(ManagedMailCommand.operation_id)
        .filter(
            ManagedMailCommand.command_kind == "message.mark",
            ManagedMailCommand.epoch_id.is_(None),
            or_(ManagedMailCommand.resource_id == resource_id, ManagedMailCommand.resource_id.is_(None)),
        )
        .first()
    ):
        raise PurgeBlocked("Unbound historical mark commands require operator reconciliation")


def _remove_mark_commands(db: Session, resource_id: int, epoch_id: int, limit: int) -> int:
    rows = (
        db.query(ManagedMailCommand)
        .filter(
            ManagedMailCommand.command_kind == "message.mark",
            ManagedMailCommand.resource_id == resource_id,
            ManagedMailCommand.epoch_id == epoch_id,
        )
        .order_by(ManagedMailCommand.service_identity_id, ManagedMailCommand.operation_id)
        .limit(limit)
        .all()
    )
    for row in rows:
        db.delete(row)
    db.flush()
    return len(rows)


def _remove_operation_content(db: Session, resource_id: int, epoch_id: int, limit: int, targets: list[tuple[str, str, str]]) -> tuple[str, int]:
    # An expired claim does not prove a provider call or object PUT has stopped.
    # Preserve acceptance evidence without preserving the encrypted message.
    in_flight = (
        db.query(ManagedOutboundOperation.operation_id)
        .filter(
            ManagedOutboundOperation.resource_id == resource_id,
            ManagedOutboundOperation.epoch_id == epoch_id,
            ManagedOutboundOperation.status == "dispatching",
        )
        .first()
    )
    if in_flight:
        raise PurgeBlocked("Outbound provider dispatch requires independent reconciliation before content purge")
    unresolved_write = (
        db.query(ManagedExportOperation.operation_id)
        .filter(
            ManagedExportOperation.resource_id == resource_id,
            ManagedExportOperation.epoch_id == epoch_id,
            ManagedExportOperation.write_state == "writing",
        )
        .first()
    )
    if unresolved_write:
        raise PurgeBlocked("Export provider write requires independent reconciliation before content purge")
    active_export = (
        db.query(ManagedExportOperation.operation_id)
        .filter(
            ManagedExportOperation.resource_id == resource_id,
            ManagedExportOperation.epoch_id == epoch_id,
            ManagedExportOperation.status == "processing",
        )
        .first()
    )
    if active_export:
        raise PurgeBlocked("Export processing must be fenced before content purge")

    exports = (
        db.query(ManagedExportOperation)
        .filter(ManagedExportOperation.resource_id == resource_id, ManagedExportOperation.epoch_id == epoch_id)
        .order_by(ManagedExportOperation.service_identity_id, ManagedExportOperation.operation_id)
        .limit(limit)
        .all()
    )
    if exports:
        for export in exports:
            if export.object_key is not None:
                expected_prefix = f"managed/{resource_id}/{epoch_id}/"
                if not export.object_key.startswith(expected_prefix):
                    raise PurgeBlocked("Export artifact is outside the recorded epoch prefix")
                target = (export.storage_backend, export.physical_account, export.bucket)
                if target not in targets:
                    raise PurgeBlocked("Export artifact has an unknown physical account")
            db.query(ManagedExportHandoff).filter(
                ManagedExportHandoff.service_identity_id == export.service_identity_id,
                ManagedExportHandoff.export_operation_id == export.operation_id,
            ).delete(synchronize_session=False)
            db.delete(export)
        db.flush()
        return "deleting_exports", len(exports)

    operations = (
        db.query(ManagedOutboundOperation)
        .filter(
            ManagedOutboundOperation.resource_id == resource_id,
            ManagedOutboundOperation.epoch_id == epoch_id,
            ManagedOutboundOperation.content_purged_at.is_(None),
        )
        .order_by(ManagedOutboundOperation.service_identity_id, ManagedOutboundOperation.operation_id)
        .limit(limit)
        .all()
    )
    for operation in operations:
        if operation.status not in {"accepted", "rejected", "review_required", "cancelled"}:
            raise PurgeBlocked("Unresolved outbound operation requires independent reconciliation before content purge")
        operation.ciphertext = None
        operation.wrapped_dek = None
        operation.nonce = None
        operation.policy_snapshot = {}
        operation.client_intent_hash = "0" * 64
        operation.content_purged_at = datetime.now(UTC)
        operation.claim_token = None
        operation.claim_expires_at = None
    if operations:
        db.flush()
        return "destroying_outbound_content", len(operations)
    revision = db.get(ManagedMailContentRevision, (resource_id, epoch_id))
    if revision is not None:
        db.delete(revision)
        db.flush()
        return "deleting_content_revision", 1
    return "", 0


def _still_indexed(db: Session, resource_id: int, epoch_id: int, prefix: str, targets: list[tuple[str, str, str]]) -> bool:
    # Also reject inconsistent (untagged or cross-epoch) references under this
    # namespace rather than deleting another holder's object out from under it.
    return (
        any(
            db.query(model.id).filter(model.managed_resource_id == resource_id, model.managed_epoch_id == epoch_id).first()
            for model in (MailMessage, EmailThread)
        )
        or any(
            db.query(model.id).filter(model.resource_id == resource_id, model.epoch_id == epoch_id).first()
            for model in (ManagedMailSSOExchange, ManagedMailWebSession)
        )
        or db.query(ManagedMailCommand.operation_id)
        .filter(
            ManagedMailCommand.command_kind == "message.mark",
            ManagedMailCommand.resource_id == resource_id,
            ManagedMailCommand.epoch_id == epoch_id,
        )
        .first()
        or db.query(ManagedOutboundOperation.operation_id)
        .filter(
            ManagedOutboundOperation.resource_id == resource_id,
            ManagedOutboundOperation.epoch_id == epoch_id,
            ManagedOutboundOperation.content_purged_at.is_(None),
        )
        .first()
        or db.query(ManagedExportOperation.operation_id)
        .filter(ManagedExportOperation.resource_id == resource_id, ManagedExportOperation.epoch_id == epoch_id)
        .first()
        or db.query(ManagedMailContentRevision.epoch_id)
        .filter(ManagedMailContentRevision.resource_id == resource_id, ManagedMailContentRevision.epoch_id == epoch_id)
        .first()
        or any(
            db.query(MailMessage.id).filter(MailMessage.r2_bucket == bucket, MailMessage.r2_object_key.startswith(prefix)).first()
            for _, _, bucket in targets
        )
        or any(
            db.query(DeletedMailMessage.id)
            .filter(DeletedMailMessage.r2_bucket == bucket, DeletedMailMessage.r2_object_key.startswith(prefix))
            .first()
            for _, _, bucket in targets
        )
    )


def _drop_receipts(db: Session, resource_id: int, epoch_id: int, limit: int) -> int:
    receipts = (
        db.query(ManagedMailInboundReceipt)
        .filter(ManagedMailInboundReceipt.resource_id == resource_id, ManagedMailInboundReceipt.epoch_id == epoch_id)
        .order_by(ManagedMailInboundReceipt.id)
        .limit(limit)
        .all()
    )
    if any(row.write_state in {"legacy_unknown", "writing"} for row in receipts):
        raise PurgeBlocked("Unresolved provider write intent cannot be compacted")
    for row in receipts:
        db.delete(row)
    db.flush()
    return len(receipts)


def purge_epoch(db: Session, *, resource_id: int, epoch_id: int, batch_size: int = 100, now: datetime | None = None) -> PurgeProgress:
    """Commit one bounded step; call again until state is ``purged``.

    The caller owns an otherwise unused session. Storage errors propagate after a
    rollback. A retry can safely re-delete objects from a previously failed step.
    """
    if not 1 <= batch_size <= 1000:
        raise ValueError("batch_size must be between 1 and 1000")
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    try:
        # All writers/preflight must lock resource before epoch. Hold both locks
        # across each unit of work; another purge worker cannot race finalization.
        resource = db.query(ManagedMailResource).filter(ManagedMailResource.id == resource_id).populate_existing().with_for_update().one_or_none()
        epoch = (
            db.query(ManagedMailEpoch)
            .filter(ManagedMailEpoch.id == epoch_id, ManagedMailEpoch.resource_id == resource_id)
            .populate_existing()
            .with_for_update()
            .one_or_none()
        )
        if resource is None or epoch is None:
            raise PurgeBlocked("Managed resource or epoch is missing")
        if epoch.state == EPOCH_PURGED:
            watermark = db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id))
            if watermark is None or not watermark.physical_accounts_verified:
                raise PurgeBlocked("Purged epoch has no verified physical-account purge watermark")
            _targets(db, epoch)
            _check_unbound_mark_commands(db, resource_id)
            deleted = _remove_mark_commands(db, resource_id, epoch_id, batch_size)
            if deleted:
                db.commit()
                return PurgeProgress(resource_id, epoch_id, "deleting_mark_commands", deleted)
            db.rollback()
            return PurgeProgress(resource_id, epoch_id, "purged")
        if not _due(resource, epoch, now):
            raise PurgeBlocked("Epoch is not due for purge")
        prefix = _prefix(resource_id, epoch_id)
        targets = _targets(db, epoch)
        _check_receipts(db, resource_id, epoch_id, prefix, targets)
        _check_unbound_mark_commands(db, resource_id)
        _mark_purging(db, resource, epoch, now)
        db.commit()  # Deny new ingress before any object or content deletion.

        resource = db.query(ManagedMailResource).filter(ManagedMailResource.id == resource_id).populate_existing().with_for_update().one()
        epoch = (
            db.query(ManagedMailEpoch)
            .filter(ManagedMailEpoch.id == epoch_id, ManagedMailEpoch.resource_id == resource_id)
            .populate_existing()
            .with_for_update()
            .one()
        )
        if not _due(resource, epoch, now) or epoch.state != EPOCH_PURGING:
            raise PurgeBlocked("Epoch changed while purge was running")
        targets = _targets(db, epoch)
        _check_receipts(db, resource_id, epoch_id, prefix, targets)
        _check_unbound_mark_commands(db, resource_id)
        awaiting_upload = (
            db.query(ManagedMailInboundReceipt.id)
            .filter(
                ManagedMailInboundReceipt.resource_id == resource_id,
                ManagedMailInboundReceipt.epoch_id == epoch_id,
                ManagedMailInboundReceipt.write_state.in_(("legacy_unknown", "writing")),
            )
            .first()
        )

        deleted = _remove_messages(db, resource_id, epoch_id, prefix, batch_size, targets)
        if deleted:
            db.commit()
            return PurgeProgress(resource_id, epoch_id, "deleting_messages", deleted)
        deleted = _remove_threads(db, resource_id, epoch_id, batch_size)
        if deleted:
            db.commit()
            return PurgeProgress(resource_id, epoch_id, "deleting_threads", deleted)
        deleted = _remove_sso_credentials(db, resource_id, epoch_id, batch_size)
        if deleted:
            db.commit()
            return PurgeProgress(resource_id, epoch_id, "deleting_sso_credentials", deleted)
        deleted = _remove_mark_commands(db, resource_id, epoch_id, batch_size)
        if deleted:
            db.commit()
            return PurgeProgress(resource_id, epoch_id, "deleting_mark_commands", deleted)
        state, deleted = _remove_operation_content(db, resource_id, epoch_id, batch_size, targets)
        if deleted:
            db.commit()
            return PurgeProgress(resource_id, epoch_id, state, deleted)
        if _still_indexed(db, resource_id, epoch_id, prefix, targets):
            raise PurgeBlocked("Epoch has unaccounted indexed content")
        if awaiting_upload:
            # Neither expiry nor empty LIST proves a provider PUT cannot commit
            # after this transaction. Keep the receipt and skip object deletion.
            db.commit()
            return PurgeProgress(resource_id, epoch_id, "waiting_for_uploads")

        # Always start at the beginning, never persist a cursor over a mutating
        # listing. Repeat first-page listing on the next invocation; an empty
        # first page on *each* target is required for finalization.
        for backend, account, bucket in targets:
            keys, token = object_store.list_object_keys_page(bucket, prefix, limit=batch_size, backend=backend, physical_account=account)
            if any(not key.startswith(prefix) for key in keys) or (token is not None and not keys):
                raise PurgeBlocked("Object listing is incomplete or outside the epoch")
            if keys:
                for key in keys:
                    object_store.delete_object(bucket, key, backend=backend, physical_account=account)
                db.commit()
                return PurgeProgress(resource_id, epoch_id, "deleting_objects", len(keys))
            if token is not None:
                raise PurgeBlocked("Object listing reported more pages without inventory")

        # Durable epoch targets survive receipt deletion and are relisted on
        # every subsequent step, including an epoch that never got a receipt.
        # Completion locks the same resource/epoch rows; no unresolved intent
        # can disappear between the object listing and receipt compaction.
        if (
            db.query(ManagedMailInboundReceipt.id)
            .filter(
                ManagedMailInboundReceipt.resource_id == resource_id,
                ManagedMailInboundReceipt.epoch_id == epoch_id,
                ManagedMailInboundReceipt.write_state.in_(("legacy_unknown", "writing")),
            )
            .first()
        ):
            raise PurgeBlocked("Unresolved provider write intent cannot be compacted")
        deleted = _drop_receipts(db, resource_id, epoch_id, batch_size)
        if deleted:
            db.commit()
            return PurgeProgress(resource_id, epoch_id, "deleting_receipts", deleted)
        if _still_indexed(db, resource_id, epoch_id, prefix, targets):
            raise PurgeBlocked("Epoch index reappeared during finalization")
        for backend, account, bucket in targets:
            keys, token = object_store.list_object_keys_page(bucket, prefix, limit=batch_size, backend=backend, physical_account=account)
            if keys or token is not None:
                db.commit()
                return PurgeProgress(resource_id, epoch_id, "objects_reappeared")
        if db.query(ManagedMailInboundReceipt.id).filter_by(resource_id=resource_id, epoch_id=epoch_id).first():
            raise PurgeBlocked("Receipt inventory changed during finalization")
        _check_unbound_mark_commands(db, resource_id)
        if _targets(db, epoch) != targets:
            raise PurgeBlocked("Epoch storage targets changed during finalization")
        # Keep the content-free target provenance for later audits and retries.
        # The schema has final-only counters, not resumable progress counters.
        # Report zero rather than inventing cumulative deletion totals on retry.
        db.add(
            ManagedMailPurgeWatermark(
                resource_id=resource_id,
                epoch_id=epoch_id,
                purged_at=now,
                physical_accounts_verified=True,
                receipt_count=0,
                message_count=0,
                thread_count=0,
                object_count=0,
            )
        )
        epoch.state = EPOCH_PURGED
        epoch.purged_at = now
        if epoch.id == resource.current_epoch_id:
            resource.lifecycle_state = RESOURCE_PURGED
            resource.purged_at = now
            resource.revision += 1
        from hysp_mail.features.managed_mail.outbox import record_fact

        record_fact(
            db,
            kind="resource.purged",
            resource_id=resource_id,
            epoch_id=epoch_id,
            operation_id=None,
            details={"resource_revision": resource.revision},
            occurred_at=now,
        )
        db.commit()
        return PurgeProgress(resource_id, epoch_id, "purged")
    except Exception:
        db.rollback()
        raise


def purge_due_epochs(db: Session, *, batch_size: int = 100, max_epochs: int = 10, now: datetime | None = None) -> list[PurgeProgress]:
    """Rotate due candidates and run one independent bounded step per epoch.

    Attempt timestamps prevent a permanently blocked oldest epoch from starving the
    rest of the queue. The caller must observe blocked results and alert operators;
    marking an attempt is never evidence that content was actually purged.
    """
    if not 1 <= batch_size <= 1000 or not 1 <= max_epochs <= 1000:
        raise ValueError("batch_size and max_epochs must be between 1 and 1000")
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    results: list[PurgeProgress] = []
    for _ in range(max_epochs):
        try:
            # Row lock prevents another scheduler invocation from picking the
            # same candidate. Every iteration commits its claim and releases
            # locks before purge_epoch obtains the resource/epoch locks.
            candidate = (
                db.query(ManagedMailEpoch)
                .join(ManagedMailResource, ManagedMailResource.id == ManagedMailEpoch.resource_id)
                .filter(
                    or_(
                        (ManagedMailEpoch.id == ManagedMailResource.current_epoch_id)
                        & ManagedMailEpoch.state.in_([EPOCH_ACTIVE, EPOCH_PURGING])
                        & ManagedMailResource.lifecycle_state.in_([RESOURCE_ACTIVE, RESOURCE_READ_ONLY, RESOURCE_PURGING])
                        & (ManagedMailResource.read_access_until <= now),
                        (ManagedMailEpoch.id != ManagedMailResource.current_epoch_id)
                        & ManagedMailEpoch.state.in_([EPOCH_SEALED, EPOCH_PURGING])
                        & (ManagedMailEpoch.content_purge_at <= now),
                    ),
                    or_(ManagedMailEpoch.last_purge_attempt_at.is_(None), ManagedMailEpoch.last_purge_attempt_at < now),
                )
                .order_by(ManagedMailEpoch.last_purge_attempt_at.asc().nullsfirst(), ManagedMailEpoch.id)
                .with_for_update(of=ManagedMailEpoch, skip_locked=True)
                .first()
            )
            if candidate is None:
                db.rollback()
                break
            resource_id, epoch_id = candidate.resource_id, candidate.id
            candidate.last_purge_attempt_at = now
            db.commit()
        except Exception:
            db.rollback()
            raise
        try:
            results.append(purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=batch_size, now=now))
        except (PurgeBlocked, UnknownPhysicalAccount, OSError, RuntimeError, SQLAlchemyError, BotoCoreError, ClientError, AzureError):
            db.rollback()
            results.append(PurgeProgress(resource_id, epoch_id, "blocked"))
    return results
