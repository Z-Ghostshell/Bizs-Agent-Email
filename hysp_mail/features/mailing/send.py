"""Unified Resend delivery + outbound .eml archive."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from hysp_mail.features.mailing.archive import ArchiveKind, StoredOutboundEml, store_outbound_eml_best_effort
from hysp_mail.features.mailing.attachments import OutboundAttachment, attachments_for_resend
from hysp_mail.features.mailing.resend_keys import make_resend_client_for
from resend_client.client import SendResult


@dataclass(frozen=True)
class OutboundEmail:
    """Payload aligned with ResendClient.send_email."""

    from_addr: str
    to: str | list[str]
    subject: str
    text: str | None = None
    html: str | None = None
    cc: list[str] | None = None
    bcc: list[str] | None = None
    reply_to: str | None = None
    headers: dict[str, str] | None = None
    in_reply_to: str | None = None
    references: str | None = None
    attachments: tuple[OutboundAttachment, ...] | None = None


@dataclass(frozen=True)
class DeliverAndArchiveResult:
    send: SendResult
    storage: StoredOutboundEml | None
    occurred_at: datetime


def deliver_and_archive(
    email: OutboundEmail,
    *,
    archive_kind: ArchiveKind,
    system_domain: str | None = None,
    occurred_at: datetime | None = None,
) -> DeliverAndArchiveResult:
    """Send via Resend, then best-effort archive .eml under outbound/."""
    client = make_resend_client_for(email.from_addr)
    resend_attachments = attachments_for_resend(email.attachments) if email.attachments else None
    result = client.send_email(
        from_addr=email.from_addr,
        to=email.to,
        subject=email.subject,
        text=email.text,
        html=email.html,
        cc=email.cc,
        bcc=email.bcc,
        reply_to=email.reply_to,
        headers=_merge_threading_headers(email),
        attachments=resend_attachments,
    )
    when = occurred_at or datetime.now(UTC)
    storage = store_outbound_eml_best_effort(
        kind=archive_kind,
        from_addr=email.from_addr,
        to=email.to,
        subject=email.subject,
        text=email.text,
        html=email.html,
        cc=email.cc,
        bcc=email.bcc,
        reply_to=email.reply_to,
        headers=email.headers,
        message_id=result.message_id,
        in_reply_to=email.in_reply_to,
        references=email.references,
        occurred_at=when,
        system_domain=system_domain,
        attachments=email.attachments,
    )
    return DeliverAndArchiveResult(send=result, storage=storage, occurred_at=when)


def _merge_threading_headers(email: OutboundEmail) -> dict[str, str] | None:
    merged: dict[str, str] = dict(email.headers or {})
    if email.in_reply_to and "In-Reply-To" not in merged:
        merged["In-Reply-To"] = email.in_reply_to
    if email.references and "References" not in merged:
        merged["References"] = email.references
    return merged or None
