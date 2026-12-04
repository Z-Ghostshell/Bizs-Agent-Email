"""Classify MIME parts for body text, inline CID assets, and downloadable attachments."""

from __future__ import annotations

from dataclasses import dataclass
from email.message import EmailMessage
from typing import Literal

from hysp_mail.protocol.inline_cid import extract_cid_refs_from_html, normalize_content_id

PartKind = Literal["text", "html", "attachment", "cid", "skip"]


@dataclass
class ExtractedAttachment:
    filename: str
    content_type: str
    content: bytes


def _disposition_lower(part: EmailMessage) -> str:
    return str(part.get("Content-Disposition", "")).lower()


def _is_image_type(content_type: str) -> bool:
    return content_type.startswith("image/")


def _part_payload(part: EmailMessage) -> bytes:
    payload = part.get_payload(decode=True)
    return payload if payload is not None else b""


def _part_content_id(part: EmailMessage) -> str | None:
    cid = normalize_content_id(part.get("Content-ID"))
    if cid is not None:
        return cid
    return normalize_content_id(part.get("X-Attachment-Id"))


def classify_mime_part(part: EmailMessage) -> PartKind:
    """Classify a single MIME part (not a multipart container)."""
    content_type = part.get_content_type()
    if content_type.startswith("multipart/"):
        return "skip"

    disposition = _disposition_lower(part)
    content_id = _part_content_id(part)
    filename = part.get_filename()

    if "attachment" in disposition:
        return "attachment"

    if content_type == "text/plain":
        return "text"
    if content_type == "text/html":
        return "html"

    if "inline" in disposition:
        if filename and not _is_image_type(content_type):
            return "attachment"
        if content_id is not None:
            return "cid"
        if filename:
            return "attachment"
        return "skip"

    if filename and content_type not in ("text/plain", "text/html"):
        return "attachment"
    if content_id is not None and _is_image_type(content_type):
        return "cid"

    return "skip"


def iter_leaf_parts(msg: EmailMessage):
    """Yield non-multipart MIME parts in walk order."""
    for part in msg.walk():
        if part.get_content_type().startswith("multipart/"):
            continue
        yield part


def iter_downloadable_attachments(msg: EmailMessage, html: str | None = None) -> list[ExtractedAttachment]:
    """Return downloadable attachments in stable walk order (matches attachment_meta indices).

    Parts whose Content-ID is referenced from HTML ``cid:`` src are treated as inline
    images and excluded (not listed as downloadable attachments).
    """
    html_cids = set(extract_cid_refs_from_html(html)) if html else set()
    out: list[ExtractedAttachment] = []
    for part in iter_leaf_parts(msg):
        if classify_mime_part(part) != "attachment":
            continue
        cid = _part_content_id(part)
        if cid is not None and cid in html_cids:
            continue
        payload = _part_payload(part)
        out.append(
            ExtractedAttachment(
                filename=part.get_filename() or "unnamed",
                content_type=part.get_content_type(),
                content=payload,
            )
        )
    return out


def build_cid_map(msg: EmailMessage) -> dict[str, tuple[str, bytes]]:
    """Map normalized Content-ID -> (content_type, bytes) for inline parts."""
    cid_map: dict[str, tuple[str, bytes]] = {}
    for part in iter_leaf_parts(msg):
        cid = _part_content_id(part)
        if cid is None or not _is_image_type(part.get_content_type()):
            continue
        kind = classify_mime_part(part)
        if kind not in ("cid", "attachment"):
            continue
        cid_map[cid] = (part.get_content_type(), _part_payload(part))
    return cid_map


def attachment_meta_from_msg(msg: EmailMessage, html: str | None = None) -> list[dict[str, str | int]]:
    """Build attachment_meta list matching iter_downloadable_attachments indices."""
    meta: list[dict[str, str | int]] = []
    for att in iter_downloadable_attachments(msg, html):
        meta.append(
            {
                "filename": att.filename,
                "content_type": att.content_type,
                "size": len(att.content),
            }
        )
    return meta
