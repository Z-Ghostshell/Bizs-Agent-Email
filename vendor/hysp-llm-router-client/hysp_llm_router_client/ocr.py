"""Hysp LLM router OCR API (POST /v1/ocr — Mistral Document AI)."""

from __future__ import annotations

import base64
import json
import logging
import os
import urllib.error
import urllib.request

logger = logging.getLogger(__name__)


def _router_auth() -> tuple[str, str]:
    """Return (origin, api_key). Origin is HYSP_LLM_ROUTER_BASE_URL as configured."""
    base = (os.getenv("HYSP_LLM_ROUTER_BASE_URL") or "").strip().rstrip("/")
    key = (os.getenv("HYSP_LLM_ROUTER_API_KEY") or "").strip()
    if not base:
        raise ValueError("HYSP_LLM_ROUTER_BASE_URL is not set")
    if not key:
        raise ValueError("HYSP_LLM_ROUTER_API_KEY is not set")
    return base, key


def _document_field(content: bytes, content_type: str) -> dict[str, str]:
    mime = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    b64 = base64.b64encode(content).decode("ascii")
    data_url = f"data:{mime};base64,{b64}"
    if mime == "application/pdf":
        return {"type": "document_url", "document_url": data_url}
    if mime.startswith("image/"):
        return {"type": "image_url", "image_url": data_url}
    raise ValueError(f"OCR does not support content type {mime!r}")


def pages_markdown_to_text(pages: list[dict]) -> str:
    """Join OCR page markdown blocks into a single string."""
    parts: list[str] = []
    for i, page in enumerate(pages):
        md = (page.get("markdown") or "").strip()
        if md:
            parts.append(f"--- Page {i + 1} ---\n{md}")
    return "\n\n".join(parts)


def call_ocr(
    model_id: str,
    *,
    content: bytes,
    content_type: str,
    timeout_s: int = 120,
) -> str:
    """Run document/image OCR via POST /v1/ocr. Returns combined page markdown text."""
    base, key = _router_auth()
    document = _document_field(content, content_type)
    payload = json.dumps({"model": model_id, "document": document}).encode("utf-8")
    url = f"{base}/v1/ocr"
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        logger.error("Hysp OCR HTTP %s: %s", e.code, detail[:500])
        raise ValueError(f"OCR request failed: HTTP {e.code}") from e
    except urllib.error.URLError as e:
        logger.error("Hysp OCR network error: %s", e)
        raise ValueError(f"OCR request failed: {e}") from e

    pages = body.get("pages")
    if not isinstance(pages, list):
        raise ValueError("OCR response missing pages array")
    text = pages_markdown_to_text(pages)
    if not text.strip():
        raise ValueError("OCR returned no extractable text")
    return text
