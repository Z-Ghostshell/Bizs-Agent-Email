"""Extract inline CID image parts from stored .eml blobs."""

from __future__ import annotations

import email
import email.policy
from email.message import EmailMessage

from hysp_mail.protocol.inline_cid import normalize_content_id
from hysp_mail.protocol.mime_walk import ExtractedAttachment, _is_image_type, iter_leaf_parts


def _part_payload(part: EmailMessage) -> bytes:
    payload = part.get_payload(decode=True)
    return payload if payload is not None else b""


def _part_content_id(part: EmailMessage) -> str | None:
    cid = normalize_content_id(part.get("Content-ID"))
    if cid is not None:
        return cid
    cid = normalize_content_id(part.get("X-Attachment-Id"))
    if cid is not None:
        return cid
    return normalize_content_id(part.get("Content-Location"))


def extract_inline_by_content_id(raw: bytes, content_id: str) -> ExtractedAttachment:
    """Return inline image bytes for ``content_id`` from a raw .eml blob."""
    norm = normalize_content_id(content_id)
    if norm is None:
        raise IndexError("invalid content_id")

    try:
        msg: EmailMessage = email.message_from_bytes(raw, policy=email.policy.default)  # type: ignore[assignment]
    except Exception as e:
        raise ValueError("Failed to parse .eml") from e

    # Match any image part by Content-ID / X-Attachment-Id (Gmail often uses
    # Content-Disposition: attachment on forwarded inline images).
    for part in iter_leaf_parts(msg):
        if not _is_image_type(part.get_content_type()):
            continue
        part_cid = _part_content_id(part)
        if part_cid != norm:
            continue
        payload = _part_payload(part)
        filename = part.get_filename() or f"inline-{norm}"
        return ExtractedAttachment(
            filename=filename,
            content_type=part.get_content_type(),
            content=payload,
        )

    raise IndexError(f"inline content_id {content_id!r} not found")
