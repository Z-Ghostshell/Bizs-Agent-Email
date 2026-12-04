"""Record tombstone rows before hard-deleting mail_messages."""

from __future__ import annotations

from sqlalchemy.orm import Session

from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.protocol.addressing import normalize_mail_address
from hysp_mail.utils.snowflake import generate_snowflake_id


def _mailbox_normalized_address(db: Session, msg: MailMessage) -> str | None:
    if msg.mailbox_id is not None:
        mb = db.query(Mailbox).filter(Mailbox.id == msg.mailbox_id).first()
        if mb is not None:
            return mb.normalized_address
    if msg.group_id is not None:
        return None
    if msg.direction == "inbound":
        return normalize_mail_address(msg.to_address)
    return normalize_mail_address(msg.from_address)


def snapshot_message(
    db: Session,
    msg: MailMessage,
    *,
    source: str,
    deleted_by_user_id: int | None,
) -> DeletedMailMessage:
    return DeletedMailMessage(
        id=generate_snowflake_id(),
        deleted_by_user_id=deleted_by_user_id,
        deletion_source=source,
        original_message_id=msg.id,
        thread_id=msg.thread_id,
        user_id=msg.user_id,
        group_id=msg.group_id,
        mailbox_id=msg.mailbox_id,
        mailbox_normalized_address=_mailbox_normalized_address(db, msg),
        direction=msg.direction,
        message_id=msg.message_id,
        from_address=msg.from_address,
        to_address=msg.to_address,
        subject=msg.subject,
        occurred_at=msg.occurred_at,
        r2_bucket=msg.r2_bucket,
        r2_object_key=msg.r2_object_key,
        raw_size=msg.raw_size,
    )


def record_deleted_messages(
    db: Session,
    messages: list[MailMessage],
    *,
    source: str,
    deleted_by_user_id: int | None,
) -> int:
    """Insert tombstone rows for messages about to be deleted. Returns count inserted."""
    if not messages:
        return 0
    for msg in messages:
        db.add(snapshot_message(db, msg, source=source, deleted_by_user_id=deleted_by_user_id))
    return len(messages)
