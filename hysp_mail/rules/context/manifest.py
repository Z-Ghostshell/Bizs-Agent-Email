"""Build unified readable asset manifest for smart rule matching (eval-time only)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.threads.attachments import AttachmentStorageError
from hysp_mail.protocol.inline_cid import extract_cid_refs_from_html
from hysp_mail.protocol.inline_extract import extract_inline_by_content_id
from hysp_mail.protocol.mime_walk import build_cid_map
from hysp_mail.storage.object_store import fetch_eml

logger = logging.getLogger(__name__)

AssetKind = Literal["file", "inline"]


@dataclass(frozen=True)
class ReadableAsset:
    index: int
    kind: AssetKind
    filename: str
    content_type: str
    size: int
    content_id: str | None = None
    file_attachment_index: int | None = None  # kind=file only


@dataclass
class ReadableAssetManifest:
    assets: list[ReadableAsset]
    _eml_raw: bytes | None = None

    def get_eml_raw(self, inbound: MailMessage) -> bytes | None:
        if self._eml_raw is not None:
            return self._eml_raw
        if inbound.direction != "inbound" or not inbound.r2_bucket or not inbound.r2_object_key:
            return None
        try:
            self._eml_raw = fetch_eml(inbound.r2_bucket, inbound.r2_object_key)
        except Exception:
            logger.debug("Failed to fetch eml for readable assets", exc_info=True)
            return None
        return self._eml_raw


def _inline_cids_to_include(html: str, cid_map: dict[str, tuple[str, bytes]]) -> list[str]:
    """CIDs referenced in HTML that exist as inline image parts in the .eml."""
    if not html or not cid_map:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for cid in extract_cid_refs_from_html(html):
        if cid in cid_map and cid not in seen:
            seen.add(cid)
            out.append(cid)
    return out


def build_readable_assets(inbound: MailMessage) -> ReadableAssetManifest:
    """Unified file + inline image assets for one rule evaluation."""
    assets: list[ReadableAsset] = []
    meta_list = inbound.attachment_meta or []

    for i, item in enumerate(meta_list):
        assets.append(
            ReadableAsset(
                index=len(assets),
                kind="file",
                filename=str(item.get("filename") or "unnamed"),
                content_type=str(item.get("content_type") or "application/octet-stream"),
                size=int(item.get("size") or 0),
                file_attachment_index=i,
            )
        )

    html = inbound.html_body or ""
    if not html or not extract_cid_refs_from_html(html):
        return ReadableAssetManifest(assets=assets)

    if inbound.direction != "inbound" or not inbound.r2_bucket or not inbound.r2_object_key:
        return ReadableAssetManifest(assets=assets)

    try:
        raw = fetch_eml(inbound.r2_bucket, inbound.r2_object_key)
    except Exception:
        logger.debug("Cannot load eml for inline readable assets", exc_info=True)
        return ReadableAssetManifest(assets=assets)

    try:
        import email
        import email.policy

        msg = email.message_from_bytes(raw, policy=email.policy.default)
        cid_map = build_cid_map(msg)
    except Exception:
        logger.debug("Failed to parse eml for inline assets", exc_info=True)
        return ReadableAssetManifest(assets=assets, _eml_raw=raw)

    for cid in _inline_cids_to_include(html, cid_map):
        try:
            att = extract_inline_by_content_id(raw, cid)
        except (IndexError, ValueError, AttachmentStorageError):
            logger.debug("Skip inline cid %s: not found in eml", cid)
            continue
        assets.append(
            ReadableAsset(
                index=len(assets),
                kind="inline",
                filename=att.filename or f"inline-{cid}",
                content_type=att.content_type or "image/png",
                size=len(att.content),
                content_id=cid,
            )
        )

    return ReadableAssetManifest(assets=assets, _eml_raw=raw)
