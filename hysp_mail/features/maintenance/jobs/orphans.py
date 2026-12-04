"""Find and optionally delete orphan personal email threads (DB hygiene)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from hysp_mail.database.models.deleted_mail_message import DELETION_SOURCE_ORPHAN_PRUNE
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.threads.tombstone_recorder import record_deleted_messages
from hysp_mail.features.threads.visibility import legacy_message_filter, legacy_thread_filter
from hysp_mail.protocol.addressing import normalize_mail_address

_MAX_SAMPLE = 20


def _claimed_addresses(db: Session) -> set[str]:
    claimed: set[str] = set()
    for row in db.query(User.email).all():
        claimed.add(normalize_mail_address(row[0]))
    for row in db.query(UserEmailAlias.email).all():
        claimed.add(normalize_mail_address(row[0]))
    return claimed


def collect_orphan_personal_thread_ids(db: Session, *, claimed: set[str] | None = None) -> list[int]:
    """Personal threads (`group_id` NULL) that are orphan: no mailbox, missing mailbox row, or unclaimed address."""
    if claimed is None:
        claimed = _claimed_addresses(db)
    ids: list[int] = []
    for t in db.query(EmailThread).filter(EmailThread.group_id.is_(None), *legacy_thread_filter()).all():
        if t.mailbox_id is None:
            ids.append(t.id)
            continue
        mb = db.query(Mailbox).filter(Mailbox.id == t.mailbox_id).first()
        if mb is None:
            ids.append(t.id)
            continue
        if mb.normalized_address not in claimed:
            ids.append(t.id)
    return ids


def prune_orphan_personal_threads(db: Session, *, dry_run: bool) -> dict:
    """Report or delete orphan personal threads and their messages. Returns a JSON-serializable dict."""
    claimed = _claimed_addresses(db)
    orphan_ids = collect_orphan_personal_thread_ids(db, claimed=claimed)
    sample = orphan_ids[:_MAX_SAMPLE]
    msg_count = db.query(MailMessage).filter(MailMessage.thread_id.in_(orphan_ids), *legacy_message_filter()).count() if orphan_ids else 0

    if dry_run:
        return {
            "dry_run": True,
            "would_delete_threads": len(orphan_ids),
            "would_delete_messages": msg_count,
            "deleted_threads": 0,
            "deleted_messages": 0,
            "sample_thread_ids": [str(x) for x in sample],
        }

    deleted_messages = 0
    deleted_threads = 0
    if orphan_ids:
        messages = db.query(MailMessage).filter(MailMessage.thread_id.in_(orphan_ids), *legacy_message_filter()).all()
        record_deleted_messages(
            db,
            messages,
            source=DELETION_SOURCE_ORPHAN_PRUNE,
            deleted_by_user_id=None,
        )
        deleted_messages = (
            db.query(MailMessage).filter(MailMessage.thread_id.in_(orphan_ids), *legacy_message_filter()).delete(synchronize_session=False)
        )
        deleted_threads = db.query(EmailThread).filter(EmailThread.id.in_(orphan_ids), *legacy_thread_filter()).delete(synchronize_session=False)
        db.commit()

    return {
        "dry_run": False,
        "would_delete_threads": 0,
        "would_delete_messages": 0,
        "deleted_threads": deleted_threads,
        "deleted_messages": deleted_messages,
        "sample_thread_ids": [str(x) for x in sample],
    }
