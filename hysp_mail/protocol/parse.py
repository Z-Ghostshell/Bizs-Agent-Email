"""Parse raw .eml bytes into structured fields."""

from __future__ import annotations

import email
import email.policy
import logging
from dataclasses import dataclass, field
from email.message import EmailMessage

from hysp_mail.config.limits import MAX_MAIL_BODY_CHARS
from hysp_mail.protocol.header_decode import decode_mime_header
from hysp_mail.protocol.hysp_headers import eml_has_hysp_rule_outbound, eml_is_hysp_loop_guard
from hysp_mail.protocol.mime_walk import (
    ExtractedAttachment,
    attachment_meta_from_msg,
    classify_mime_part,
    iter_downloadable_attachments,
    iter_leaf_parts,
)

logger = logging.getLogger(__name__)

MAX_TEXT_BODY_CHARS = MAX_MAIL_BODY_CHARS
MAX_HTML_BODY_CHARS = MAX_MAIL_BODY_CHARS

# Re-export for backward compatibility
__all__ = [
    "ExtractedAttachment",
    "ParsedEmail",
    "extract_attachment_from_eml",
    "extract_bodies_from_msg",
    "parse_eml",
]


@dataclass
class ParsedEmail:
    text_body: str = ""
    html_body: str | None = None
    has_attachments: bool = False
    attachment_meta: list[dict[str, str | int]] = field(default_factory=list)
    in_reply_to: str | None = None
    references: str | None = None
    # True when hysp-mail already sent this as user forward or smart rule outbound;
    # ingestion skips user forward and rule-eval publish.
    is_auto_forwarded: bool = False
    # True when outbound .eml was sent by a smart rule reply/forward/sendto (X-Hysp-Rule-* headers).
    is_rule_outbound: bool = False
    subject: str | None = None
    # MIME From header (full value when present, e.g. "Name <addr@example.com>")
    header_from: str | None = None
    message_id_header: str | None = None


def parse_eml(raw: bytes) -> ParsedEmail:
    result = ParsedEmail()
    try:
        msg: EmailMessage = email.message_from_bytes(raw, policy=email.policy.default)  # type: ignore[assignment]
    except Exception:
        logger.exception("Failed to parse .eml bytes")
        result.text_body = "[Parse error]"
        return result

    result.in_reply_to = msg.get("In-Reply-To", "").strip() or None
    result.references = msg.get("References", "").strip() or None
    result.is_auto_forwarded = eml_is_hysp_loop_guard(msg)
    result.is_rule_outbound = eml_has_hysp_rule_outbound(msg)

    raw_subj = msg.get("Subject")
    if raw_subj is not None:
        result.subject = decode_mime_header(str(raw_subj).strip())

    from_raw = msg.get("From", "")
    if from_raw is not None:
        from_str = decode_mime_header(str(from_raw).strip())
        if from_str:
            result.header_from = from_str

    mid = msg.get("Message-ID", "").strip()
    result.message_id_header = mid if mid else None

    _extract_body_and_attachments(msg, result)

    if len(result.text_body) > MAX_TEXT_BODY_CHARS:
        result.text_body = result.text_body[:MAX_TEXT_BODY_CHARS] + "\n[truncated]"
    if result.html_body and len(result.html_body) > MAX_HTML_BODY_CHARS:
        result.html_body = result.html_body[:MAX_HTML_BODY_CHARS] + "\n[truncated]"

    return result


def _decode_text_payload(part: EmailMessage, payload: bytes) -> str:
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except (LookupError, UnicodeDecodeError):
        return payload.decode("utf-8", errors="replace")


def extract_bodies_from_msg(msg: EmailMessage) -> tuple[str, str | None]:
    """Extract plain text and HTML bodies from a parsed MIME message."""
    text_parts: list[str] = []
    html_parts: list[str] = []
    for part in iter_leaf_parts(msg):
        kind = classify_mime_part(part)
        payload = part.get_payload(decode=True)
        if kind == "text" and payload:
            text_parts.append(_decode_text_payload(part, payload))
        elif kind == "html" and payload:
            html_parts.append(_decode_text_payload(part, payload))
    text = "\n".join(text_parts).strip()
    html_joined = "\n".join(html_parts).strip()
    return text, html_joined or None


def _extract_body_and_attachments(msg: EmailMessage, result: ParsedEmail) -> None:
    text, html_joined = extract_bodies_from_msg(msg)
    result.text_body = text
    result.html_body = html_joined
    result.attachment_meta = attachment_meta_from_msg(msg, html_joined)
    result.has_attachments = len(result.attachment_meta) > 0


def extract_attachment_from_eml(raw: bytes, index: int, *, html: str | None = None) -> ExtractedAttachment:
    """Return attachment bytes at ``index`` (0-based) from a raw .eml blob."""
    if index < 0:
        raise IndexError("attachment index must be non-negative")
    try:
        msg: EmailMessage = email.message_from_bytes(raw, policy=email.policy.default)  # type: ignore[assignment]
    except Exception as e:
        raise ValueError("Failed to parse .eml") from e

    attachments = iter_downloadable_attachments(msg, html)
    if index >= len(attachments):
        raise IndexError(f"attachment index {index} out of range (count={len(attachments)})")
    return attachments[index]
