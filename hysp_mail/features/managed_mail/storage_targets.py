"""Immutable, backend-qualified storage provenance for an ownership epoch."""

from __future__ import annotations

from sqlalchemy.orm import Session

from hysp_mail.config.settings import get_settings
from hysp_mail.database.models.managed_mail import ManagedMailEpoch, ManagedMailEpochPhysicalTarget, ManagedMailEpochStorageTarget
from hysp_mail.storage.physical_account import UnknownPhysicalAccount, configured_physical_account

STORAGE_BACKENDS = frozenset({"r2", "azure_blob"})
MAX_STORAGE_TARGETS = 32


def configured_target() -> tuple[str, str, str]:
    from hysp_mail.features.managed_mail.service import ManagedMailError

    settings = get_settings()
    backend = settings.MAIL_STORAGE_BACKEND.strip().lower()
    if backend not in STORAGE_BACKENDS:
        raise ManagedMailError(503, "inbound_storage_unavailable", "Inbound storage target is not configured")
    bucket = (settings.AZURE_BLOB_CONTAINER if backend == "azure_blob" else settings.R2_INBOUND_BUCKET).strip()
    if not bucket or len(bucket) > 255 or not bucket.isascii():
        raise ManagedMailError(503, "inbound_storage_unavailable", "Inbound storage target is not configured")
    try:
        account = configured_physical_account(backend, settings=settings)
    except UnknownPhysicalAccount as exc:
        raise ManagedMailError(503, "inbound_storage_unavailable", "Inbound storage account cannot be verified") from exc
    return backend, account, bucket


def record_storage_target(db: Session, epoch: ManagedMailEpoch, backend: str, physical_account: str, bucket: str) -> None:
    """Call under the resource/epoch locks before accepting mail on this target.

    Stage 1 epochs have no reliable empty-epoch target history. They must be
    explicitly reconciled; their first Stage 2 receipt cannot initialize them.
    """
    from hysp_mail.features.managed_mail.service import ManagedMailError

    if not epoch.storage_targets_initialized:
        raise ManagedMailError(409, "storage_provenance_missing", "Epoch storage provenance requires operator reconciliation")
    if not epoch.physical_targets_initialized:
        raise ManagedMailError(409, "storage_provenance_missing", "Epoch physical account requires operator reconciliation")
    if (backend, physical_account, bucket) != configured_target():
        raise ManagedMailError(503, "inbound_storage_unavailable", "Inbound storage account changed during preflight")
    legacy_key = (epoch.resource_id, epoch.id, backend, bucket)
    physical_key = (epoch.resource_id, epoch.id, backend, physical_account, bucket)
    legacy = db.get(ManagedMailEpochStorageTarget, legacy_key)
    physical = db.get(ManagedMailEpochPhysicalTarget, physical_key)
    if legacy is not None and physical is not None:
        return
    count = (
        db.query(ManagedMailEpochPhysicalTarget)
        .filter(ManagedMailEpochPhysicalTarget.resource_id == epoch.resource_id, ManagedMailEpochPhysicalTarget.epoch_id == epoch.id)
        .limit(MAX_STORAGE_TARGETS)
        .count()
    )
    if physical is None and count >= MAX_STORAGE_TARGETS:
        raise ManagedMailError(409, "storage_targets_exhausted", "Epoch storage target inventory is full")
    if legacy is None:
        db.add(ManagedMailEpochStorageTarget(resource_id=epoch.resource_id, epoch_id=epoch.id, storage_backend=backend, bucket=bucket))
    if physical is None:
        db.add(
            ManagedMailEpochPhysicalTarget(
                resource_id=epoch.resource_id, epoch_id=epoch.id, storage_backend=backend, physical_account=physical_account, bucket=bucket
            )
        )
    db.flush()
