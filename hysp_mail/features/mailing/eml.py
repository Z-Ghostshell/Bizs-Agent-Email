"""Build RFC822 .eml bytes for outbound messages archived to object storage."""

from __future__ import annotations

import secrets
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime, parseaddr

from hysp_mail.features.mailing.attachments import OutboundAttachment
from hysp_mail.protocol.addressing import domain_of, normalize_mail_address


def _first_to_address(to: str | list[str]) -> str:
    if isinstance(to, list):
        raw = to[0] if to else ""
    else:
        raw = to.split(",")[0].strip() if to else ""
    _, addr = parseaddr(raw)
    return normalize_mail_address(addr or raw)


def _format_message_id(message_id: str | None, *, fallback_domain: str, occurred_at: datetime) -> str:
    if message_id and message_id.strip():
        mid = message_id.strip()
        if not mid.startswith("<"):
            mid = f"<{mid}>"
        return mid
    domain = fallback_domain or "localhost"
    ts_ms = int(occurred_at.timestamp() * 1000)
    token = secrets.token_hex(4)
    return f"<outbound.{ts_ms}.{token}@{domain}>"


def _split_content_type(content_type: str) -> tuple[str, str]:
    main, _, sub = content_type.partition("/")
    return (main or "application", sub or "octet-stream")


def build_outbound_eml(
    *,
    from_addr: str,
    to: str | list[str],
    subject: str,
    text: str | None = None,
    html: str | None = None,
    cc: list[str] | None = None,
    bcc: list[str] | None = None,
    reply_to: str | None = None,
    headers: dict[str, str] | None = None,
    message_id: str | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
    occurred_at: datetime,
    attachments: tuple[OutboundAttachment, ...] | None = None,
) -> bytes:
    """Serialize an outbound message to RFC822 bytes."""
    to_list = [to] if isinstance(to, str) else list(to)
    fallback_domain = domain_of(normalize_mail_address(parseaddr(from_addr)[1] or from_addr))

    msg = EmailMessage(policy=policy.default)
    msg["From"] = from_addr
    msg["To"] = ", ".join(to_list)
    if cc:
        msg["Cc"] = ", ".join(cc)
    if bcc:
        msg["Bcc"] = ", ".join(bcc)
    msg["Subject"] = subject or "(no subject)"
    msg["Date"] = format_datetime(occurred_at, usegmt=True)
    msg["Message-ID"] = _format_message_id(message_id, fallback_domain=fallback_domain, occurred_at=occurred_at)
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
    if references:
        msg["References"] = references
    if reply_to:
        msg["Reply-To"] = reply_to
    if headers:
        for key, value in headers.items():
            if key.lower() not in {
                "from",
                "to",
                "cc",
                "bcc",
                "subject",
                "date",
                "message-id",
                "in-reply-to",
                "references",
                "reply-to",
            }:
                msg[key] = value

    text_clean = text.strip() if text else ""
    html_clean = html.strip() if html else ""

    if text_clean and html_clean:
        msg.set_content(text_clean)
        msg.add_alternative(html_clean, subtype="html")
    elif html_clean:
        msg.set_content(html_clean, subtype="html")
    elif text_clean:
        msg.set_content(text_clean)
    else:
        msg.set_content("(no body)")

    for att in attachments or ():
        maintype, subtype = _split_content_type(att.content_type)
        if att.content_id:
            msg.add_attachment(
                att.content,
                maintype=maintype,
                subtype=subtype,
                filename=att.filename,
                disposition="inline",
                cid=att.content_id,
            )
        else:
            msg.add_attachment(att.content, maintype=maintype, subtype=subtype, filename=att.filename)

    return msg.as_bytes()
