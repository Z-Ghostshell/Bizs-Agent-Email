"""Tombstone lifecycle helpers for deleted mail messages."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage

RESTORATION_SOURCE_EML_SYNC = "eml_sync"


def pending_purge_filter(q):
    """Restrict query to tombstones still eligible for blob purge."""
    return q.filter(
        DeletedMailMessage.blob_purged_at.is_(None),
        DeletedMailMessage.restored_at.is_(None),
    )


def mark_tombstones_restored_for_object(
    db: Session,
    *,
    bucket: str,
    object_key: str,
    source: str = RESTORATION_SOURCE_EML_SYNC,
) -> int:
    """Mark matching tombstones as restored via EML sync; exit purge queue."""
    if not bucket or not object_key:
        return 0
    now = datetime.now(UTC)
    rows = (
        db.query(DeletedMailMessage)
        .filter(
            DeletedMailMessage.r2_bucket == bucket,
            DeletedMailMessage.r2_object_key == object_key,
            DeletedMailMessage.blob_purged_at.is_(None),
            DeletedMailMessage.restored_at.is_(None),
        )
        .all()
    )
    for row in rows:
        row.restored_at = now
        row.restoration_source = source
    if rows:
        db.flush()
    return len(rows)
