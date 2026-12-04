"""Helpers for mail_messages object-storage references."""

from __future__ import annotations

from sqlalchemy.orm import Session

from hysp_mail.database.models.mail_message import MailMessage


def mail_message_exists_for_object(db: Session, bucket: str, object_key: str) -> bool:
    """Return True if a live mail_messages row references this object."""
    if not bucket or not object_key:
        return False
    return (
        db.query(MailMessage.id)
        .filter(
            MailMessage.r2_bucket == bucket,
            MailMessage.r2_object_key == object_key,
        )
        .first()
        is not None
    )
