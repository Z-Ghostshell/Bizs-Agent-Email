"""Personal inbox visibility: threads visible when the user is the current holder of the mailbox."""

from __future__ import annotations

from fastapi import HTTPException
from sqlalchemy.orm import Query, Session

from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.user import User


def legacy_thread_filter():
    """Only legacy-owned threads belong in JWT, delegation, group or bk_ views."""
    return (
        EmailThread.is_managed.is_(False),
        EmailThread.managed_resource_id.is_(None),
        EmailThread.managed_epoch_id.is_(None),
    )


def legacy_message_filter():
    """Require every ownership marker to be legacy, even when the parent was checked."""
    return (
        MailMessage.is_managed.is_(False),
        MailMessage.managed_resource_id.is_(None),
        MailMessage.managed_epoch_id.is_(None),
        MailMessage.managed_receipt_id.is_(None),
    )


def assert_legacy_thread(thread: EmailThread | None) -> EmailThread:
    if thread is None or thread.is_managed is not False or thread.managed_resource_id is not None or thread.managed_epoch_id is not None:
        raise HTTPException(status_code=404, detail="Thread not found")
    return thread


def assert_legacy_message(message: MailMessage | None) -> MailMessage:
    if (
        message is None
        or message.is_managed is not False
        or message.managed_resource_id is not None
        or message.managed_epoch_id is not None
        or message.managed_receipt_id is not None
    ):
        raise HTTPException(status_code=404, detail="Message not found")
    return message


def visible_personal_threads_query(db: Session, user: User) -> Query:
    """Personal (non-group) threads where ``mailboxes.current_user_id`` is this user."""
    return (
        db.query(EmailThread)
        .join(Mailbox, EmailThread.mailbox_id == Mailbox.id)
        .filter(
            Mailbox.current_user_id == user.id,
            EmailThread.group_id.is_(None),
            *legacy_thread_filter(),
        )
    )


def assert_personal_thread_access(db: Session, user: User, thread_id: int) -> EmailThread:
    """Return thread if user holds its mailbox; else raise 404."""
    thread = db.query(EmailThread).filter(EmailThread.id == thread_id, *legacy_thread_filter()).first()
    if not thread or thread.group_id is not None:
        raise HTTPException(status_code=404, detail="Thread not found")
    if thread.mailbox_id is None:
        raise HTTPException(status_code=404, detail="Thread not found")
    mb = db.query(Mailbox).filter(Mailbox.id == thread.mailbox_id).first()
    if not mb or mb.current_user_id != user.id:
        raise HTTPException(status_code=404, detail="Thread not found")
    return thread


def apply_recipient_filter(q: Query, recipient_norm: str) -> Query:
    """Filter to threads whose mailbox identity matches the normalized recipient (within current visibility)."""
    return q.filter(Mailbox.normalized_address == recipient_norm)
