"""Serialize MailMessage rows to API MessageOut."""

from __future__ import annotations

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.protocol.sanitize import sanitize_email_html
from hysp_mail.schemas.mail import AttachmentMetaOut, MessageOut


def message_to_out(m: MailMessage) -> MessageOut:
    attachment_meta: list[AttachmentMetaOut] | None = None
    if m.has_attachments and m.attachment_meta:
        attachment_meta = [
            AttachmentMetaOut(
                filename=str(item.get("filename", "unnamed")),
                content_type=str(item.get("content_type", "application/octet-stream")),
                size=int(item.get("size", 0)),
            )
            for item in m.attachment_meta
        ]

    return MessageOut(
        id=str(m.id),
        thread_id=str(m.thread_id),
        direction=m.direction,
        from_address=m.from_address,
        to_address=m.to_address,
        subject=m.subject,
        text_body=m.text_body,
        html_body=sanitize_email_html(m.html_body) if m.html_body else None,
        message_id=m.message_id,
        occurred_at=m.occurred_at,
        forwarded_to=m.forwarded_to,
        has_attachments=bool(m.has_attachments),
        attachment_meta=attachment_meta,
        outbound_source=m.outbound_source if m.direction == "outbound" and m.outbound_source else None,
        outbound_source_label=m.outbound_source_label if m.direction == "outbound" and m.outbound_source else None,
    )
