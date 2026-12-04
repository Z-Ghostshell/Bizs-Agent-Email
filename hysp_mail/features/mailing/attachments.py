"""Validate and normalize outbound compose/reply attachments."""

from __future__ import annotations

import base64
import binascii
import mimetypes
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hysp_mail.config.limits import MAX_COMPOSE_ATTACHMENT_COUNT, MAX_COMPOSE_ATTACHMENTS_TOTAL_BYTES
from hysp_mail.protocol.path_sanitize import sanitize_path_segment

if TYPE_CHECKING:
    from hysp_mail.schemas.mail import OutboundAttachmentIn


@dataclass(frozen=True)
class OutboundAttachment:
    filename: str
    content_type: str
    content: bytes
    content_id: str | None = None


def _sanitize_filename(raw: str) -> str:
    base = os.path.basename(raw.strip())
    if not base or base in {".", ".."}:
        raise ValueError("attachment filename is required")
    safe = sanitize_path_segment(base, 200)
    if not safe or safe == "unknown":
        raise ValueError("attachment filename is invalid")
    return safe


def _content_type_for(filename: str, declared: str | None) -> str:
    declared_clean = (declared or "").strip()
    if declared_clean and declared_clean != "application/octet-stream":
        return declared_clean[:127]
    guessed, _ = mimetypes.guess_type(filename)
    return (guessed or "application/octet-stream")[:127]


def validate_and_decode(items: list[OutboundAttachmentIn] | None) -> tuple[OutboundAttachment, ...]:
    """Decode base64 attachments and enforce count + total size limits."""
    if not items:
        return ()
    if len(items) > MAX_COMPOSE_ATTACHMENT_COUNT:
        raise ValueError(f"At most {MAX_COMPOSE_ATTACHMENT_COUNT} attachments allowed")

    decoded: list[OutboundAttachment] = []
    total = 0
    for item in items:
        filename = _sanitize_filename(item.filename)
        try:
            content = base64.b64decode(item.content_base64, validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError(f"invalid base64 for attachment {filename!r}") from e
        if not content:
            raise ValueError(f"attachment {filename!r} is empty")
        total += len(content)
        if total > MAX_COMPOSE_ATTACHMENTS_TOTAL_BYTES:
            raise ValueError(f"Total attachment size exceeds {MAX_COMPOSE_ATTACHMENTS_TOTAL_BYTES // (1024 * 1024)}MB limit")
        decoded.append(
            OutboundAttachment(
                filename=filename,
                content_type=_content_type_for(filename, item.content_type),
                content=content,
            )
        )
    return tuple(decoded)


def attachment_meta_for(attachments: tuple[OutboundAttachment, ...] | list[OutboundAttachment]) -> list[dict[str, str | int]]:
    """Build attachment_meta list matching inbound shape."""
    return [
        {
            "filename": att.filename,
            "content_type": att.content_type,
            "size": len(att.content),
        }
        for att in attachments
    ]


def attachments_for_resend(attachments: tuple[OutboundAttachment, ...]) -> list[dict[str, str]]:
    """Resend API payload entries (base64 content)."""
    out: list[dict[str, str]] = []
    for att in attachments:
        entry: dict[str, str] = {
            "filename": att.filename,
            "content": base64.b64encode(att.content).decode("ascii"),
            "content_type": att.content_type,
        }
        if att.content_id:
            entry["content_id"] = att.content_id
        out.append(entry)
    return out
