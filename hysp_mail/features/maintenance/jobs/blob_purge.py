"""Purge object-storage blobs for tombstoned deleted mail messages."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.features.maintenance.jobs.inbound_backfill import _dedupe_emails
from hysp_mail.features.maintenance.jobs.legacy_fence import is_protected_legacy_object
from hysp_mail.features.threads.blob_refs import mail_message_exists_for_object
from hysp_mail.features.threads.tombstone_lifecycle import pending_purge_filter
from hysp_mail.protocol.addressing import normalize_mail_address
from hysp_mail.storage.object_store import delete_object

logger = logging.getLogger(__name__)

_MAX_SAMPLE = 20
_SKIP_LIVE_REF = "skipped:live_mail_reference"
_SKIP_PROTECTED = "skipped:managed_mail_inventory"


def _base_pending_query(db: Session):
    return pending_purge_filter(db.query(DeletedMailMessage))


def _apply_filters(
    q,
    *,
    mailbox_addresses: list[str] | None,
    user_id: int | None,
    group_id: int | None,
    since: datetime | None,
    until: datetime | None,
):
    if since is not None:
        q = q.filter(DeletedMailMessage.occurred_at >= since)
    if until is not None:
        q = q.filter(DeletedMailMessage.occurred_at <= until)
    if user_id is not None:
        norms = {normalize_mail_address(a) for a in (mailbox_addresses or [])}
        if norms:
            q = q.filter((DeletedMailMessage.user_id == user_id) | (DeletedMailMessage.mailbox_normalized_address.in_(list(norms))))
        else:
            q = q.filter(DeletedMailMessage.user_id == user_id)
    elif group_id is not None:
        q = q.filter(DeletedMailMessage.group_id == group_id)
    return q


def _sample_rows(db: Session, rows: list[DeletedMailMessage]) -> list[dict]:
    out: list[dict] = []
    for row in rows[:_MAX_SAMPLE]:
        quarantined = bool(row.r2_object_key and is_protected_legacy_object(db, row.r2_object_key))
        out.append(
            {
                "id": str(row.id),
                "occurred_at": row.occurred_at.astimezone(UTC).isoformat(),
                "direction": row.direction,
                "mailbox": None if quarantined else row.mailbox_normalized_address,
                "subject": None if quarantined else row.subject,
                "r2_object_key": "[quarantined]" if quarantined else row.r2_object_key,
            }
        )
    return out


def _by_direction_counts(rows: list[DeletedMailMessage]) -> dict[str, int]:
    inbound = sum(1 for r in rows if r.direction == "inbound")
    outbound = sum(1 for r in rows if r.direction == "outbound")
    return {"inbound": inbound, "outbound": outbound, "other": len(rows) - inbound - outbound}


def run_blob_purge(
    db: Session,
    *,
    mailbox_addresses: list[str] | None = None,
    user_id: int | None = None,
    group_id: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    dry_run: bool = False,
) -> dict:
    """Scan tombstone rows and optionally delete blobs from object storage."""
    q = _apply_filters(
        _base_pending_query(db),
        mailbox_addresses=mailbox_addresses,
        user_id=user_id,
        group_id=group_id,
        since=since,
        until=until,
    )
    rows = q.order_by(DeletedMailMessage.occurred_at.asc()).all()
    matched = len(rows)
    with_blob = sum(1 for r in rows if r.r2_object_key)
    without_blob = matched - with_blob
    by_direction = _by_direction_counts(rows)

    skipped_live_reference = 0
    skipped_protected = 0
    for row in rows:
        if not row.r2_object_key:
            continue
        if is_protected_legacy_object(db, row.r2_object_key):
            skipped_protected += 1
            continue
        if row.r2_bucket and mail_message_exists_for_object(db, row.r2_bucket, row.r2_object_key):
            skipped_live_reference += 1

    if dry_run:
        return {
            "dry_run": True,
            "matched": matched,
            "with_blob": with_blob,
            "without_blob": without_blob,
            "skipped_live_reference": skipped_live_reference,
            "skipped_protected": skipped_protected,
            "by_direction": by_direction,
            "purged_keys": 0,
            "purged_rows": 0,
            "errors": 0,
            "sample": _sample_rows(db, rows),
        }

    purged_keys = 0
    purged_rows = 0
    errors = 0
    skipped_live_rows = 0
    skipped_protected_rows = 0
    now = datetime.now(UTC)

    keys_seen: set[tuple[str, str]] = set()
    for row in rows:
        if row.r2_object_key and is_protected_legacy_object(db, row.r2_object_key):
            row.blob_purge_error = _SKIP_PROTECTED
            skipped_protected_rows += 1
            continue
        if not row.r2_object_key or not row.r2_bucket:
            # Nothing in object storage; close the tombstone so it leaves the queue.
            row.blob_purged_at = now
            row.blob_purge_error = None
            purged_rows += 1
            continue
        key_pair = (row.r2_bucket, row.r2_object_key)
        if key_pair in keys_seen:
            continue
        keys_seen.add(key_pair)

        matching = [
            r
            for r in rows
            if r.r2_bucket == row.r2_bucket and r.r2_object_key == row.r2_object_key and r.blob_purged_at is None and r.restored_at is None
        ]

        if mail_message_exists_for_object(db, row.r2_bucket, row.r2_object_key):
            for r in matching:
                r.blob_purge_error = _SKIP_LIVE_REF
                skipped_live_rows += 1
            continue

        try:
            delete_object(row.r2_bucket, row.r2_object_key)
            purged_keys += 1
            for r in matching:
                r.blob_purged_at = now
                r.blob_purge_error = None
                purged_rows += 1
        except Exception:
            logger.error("Blob purge failed (details withheld)")
            errors += 1
            err = "blob purge failed"
            for r in matching:
                r.blob_purge_error = err

    db.commit()

    return {
        "dry_run": False,
        "matched": matched,
        "with_blob": with_blob,
        "without_blob": without_blob,
        "skipped_live_reference": skipped_live_rows,
        "skipped_protected": skipped_protected_rows,
        "by_direction": by_direction,
        "purged_keys": purged_keys,
        "purged_rows": purged_rows,
        "errors": errors,
        "sample": _sample_rows(db, [r for r in rows if r.r2_object_key][:_MAX_SAMPLE]),
    }


def normalize_mailbox_emails(emails: list[str] | None) -> list[str] | None:
    if not emails:
        return None
    return _dedupe_emails(emails)
