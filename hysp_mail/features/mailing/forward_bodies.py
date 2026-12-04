"""Build MIME-forward payloads from source .eml (cid: HTML + inline CID attachments)."""

from __future__ import annotations

import email
import email.policy
import logging
import mimetypes
from dataclasses import dataclass
from email.message import EmailMessage

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.mailing.attachments import OutboundAttachment
from hysp_mail.protocol.inline_cid import extract_cid_refs_from_html
from hysp_mail.protocol.mime_walk import build_cid_map, iter_downloadable_attachments
from hysp_mail.protocol.parse import extract_bodies_from_msg
from hysp_mail.protocol.sanitize import sanitize_email_html
from hysp_mail.storage.object_store import fetch_eml

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MimeForwardPayload:
    text: str
    html: str | None
    attachments: tuple[OutboundAttachment, ...]


def _inline_filename(content_type: str, content_id: str) -> str:
    ext = mimetypes.guess_extension(content_type.split(";", 1)[0].strip()) or ".img"
    safe = content_id.replace("@", "_at_").replace("/", "_")[:80]
    return f"inline-{safe}{ext}"


def _forward_attachments(msg: EmailMessage, html: str) -> tuple[OutboundAttachment, ...]:
    """Inline CID parts referenced in HTML plus downloadable file attachments."""
    cid_map = build_cid_map(msg)
    inline: list[OutboundAttachment] = []
    for cid in extract_cid_refs_from_html(html):
        if cid not in cid_map:
            continue
        content_type, content = cid_map[cid]
        inline.append(
            OutboundAttachment(
                filename=_inline_filename(content_type, cid),
                content_type=content_type,
                content=content,
                content_id=cid,
            )
        )
    files = tuple(
        OutboundAttachment(
            filename=att.filename,
            content_type=att.content_type,
            content=att.content,
        )
        for att in iter_downloadable_attachments(msg, html)
    )
    return tuple(inline) + files


def _payload_from_eml_bytes(raw: bytes) -> MimeForwardPayload:
    msg: EmailMessage = email.message_from_bytes(raw, policy=email.policy.default)  # type: ignore[assignment]
    text, html = extract_bodies_from_msg(msg)
    html_clean = sanitize_email_html(html) if html else ""
    attachments = _forward_attachments(msg, html_clean or "")
    if not text and not html_clean:
        text = "(no body)"
    return MimeForwardPayload(text=text, html=html_clean or None, attachments=attachments)


def _fallback_payload(fallback_text: str | None, fallback_html: str | None) -> MimeForwardPayload:
    """Used only when source .eml is unavailable (no inline parts can be attached)."""
    text_clean = fallback_text.strip() if fallback_text else ""
    html_clean = sanitize_email_html(fallback_html.strip()) if fallback_html else ""
    if not text_clean and not html_clean:
        text_clean = "(no body)"
        html_clean = ""
    return MimeForwardPayload(text=text_clean, html=html_clean or None, attachments=())


def prepare_mime_forward(
    *,
    source_bucket: str | None = None,
    source_object_key: str | None = None,
    fallback_text: str | None = None,
    fallback_html: str | None = None,
) -> MimeForwardPayload:
    """Build forward payload from source .eml; DB fields are fallback when .eml is missing."""
    if source_bucket and source_object_key:
        try:
            raw = fetch_eml(source_bucket, source_object_key)
            payload = _payload_from_eml_bytes(raw)
            db_text = fallback_text.strip() if fallback_text else ""
            if not payload.text and db_text:
                return MimeForwardPayload(
                    text=db_text,
                    html=payload.html,
                    attachments=payload.attachments,
                )
            return payload
        except Exception:
            logger.warning(
                "MIME forward: failed to load source .eml %s/%s; using DB fallback",
                source_bucket,
                source_object_key,
                exc_info=True,
            )
    return _fallback_payload(fallback_text, fallback_html)


def prepare_mime_forward_from_message(source: MailMessage) -> MimeForwardPayload:
    return prepare_mime_forward(
        source_bucket=source.r2_bucket,
        source_object_key=source.r2_object_key,
        fallback_text=source.text_body,
        fallback_html=source.html_body,
    )
