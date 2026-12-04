"""Map ``EmailThread`` rows to ``ThreadSummary`` API models."""

from __future__ import annotations

from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.schemas.mail import ThreadSummary


def thread_summary_to_out(
    t: EmailThread,
    *,
    mailbox_address: str | None = None,
    preview: str | None = None,
    has_attachments: bool = False,
    unread: bool = False,
) -> ThreadSummary:
    return ThreadSummary(
        id=str(t.id),
        subject=t.subject,
        last_activity_at=t.last_activity_at,
        message_count=t.message_count,
        mailbox_address=mailbox_address,
        preview=preview,
        has_attachments=has_attachments,
        unread=unread,
    )
