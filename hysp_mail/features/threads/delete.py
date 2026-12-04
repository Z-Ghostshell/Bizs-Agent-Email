"""Hard-delete an email thread and all its messages (DB only, with tombstones)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.threads.tombstone_recorder import record_deleted_messages
from hysp_mail.features.threads.visibility import assert_legacy_thread, legacy_message_filter, legacy_thread_filter


def delete_thread_messages_and_row(
    db: Session,
    thread_id: int,
    *,
    source: str,
    deleted_by_user_id: int | None = None,
) -> None:
    """Delete all ``mail_messages`` for ``thread_id``, then the ``email_threads`` row."""
    assert_legacy_thread(db.query(EmailThread).filter(EmailThread.id == thread_id, *legacy_thread_filter()).first())
    messages = db.query(MailMessage).filter(MailMessage.thread_id == thread_id, *legacy_message_filter()).all()
    record_deleted_messages(db, messages, source=source, deleted_by_user_id=deleted_by_user_id)
    db.query(MailMessage).filter(MailMessage.thread_id == thread_id, *legacy_message_filter()).delete(synchronize_session=False)
    db.query(EmailThread).filter(EmailThread.id == thread_id, *legacy_thread_filter()).delete(synchronize_session=False)
