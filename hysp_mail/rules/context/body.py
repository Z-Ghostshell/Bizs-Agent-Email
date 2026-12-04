"""Build email body text and notes for smart rule LLM context."""

from __future__ import annotations

import re

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.protocol.inline_cid import extract_cid_refs_from_html, html_has_embedded_data_images
from hysp_mail.protocol.sanitize import sanitize_email_html
from hysp_mail.rules.context.manifest import ReadableAssetManifest

_DATA_IMAGE_RE = re.compile(r"data:image/[^;]+;base64,[A-Za-z0-9+/=\s]+", re.IGNORECASE)


def _strip_data_image_urls(html: str) -> str:
    return _DATA_IMAGE_RE.sub("[embedded image removed]", html)


def _inline_image_note(manifest: ReadableAssetManifest) -> str | None:
    n_inline = sum(1 for a in manifest.assets if a.kind == "inline")
    if not n_inline:
        return None
    return f"Note: email HTML contains {n_inline} embedded image(s). See readable assets list; use read_mail_attachment(index) for image content."


def build_rule_body_context(inbound: MailMessage, manifest: ReadableAssetManifest) -> tuple[str, str | None]:
    """Return (body for LLM, optional html_inline_note)."""
    text = (inbound.text_body or "").strip()
    html = inbound.html_body or ""

    cid_in_html = bool(html and extract_cid_refs_from_html(html))
    data_in_html = bool(html and html_has_embedded_data_images(html))
    inline_note = _inline_image_note(manifest)

    if text:
        body = text
        if html and (inline_note or cid_in_html or data_in_html):
            html_note = inline_note or (
                "Note: email HTML references inline image(s). See readable assets list; use read_mail_attachment(index) for image content."
            )
            return body, html_note
        return body, None

    if html:
        cleaned = _strip_data_image_urls(sanitize_email_html(html.strip()))
        return cleaned, inline_note

    return "", None
