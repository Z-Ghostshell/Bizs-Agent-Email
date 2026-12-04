"""Image classify → OCR vs vision describe for read_mail_attachment."""

from __future__ import annotations

import base64
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from typing import Literal

from pydantic import BaseModel

from hysp_llm_router_client import call_llm
from hysp_mail.prompts.loader import (
    render_image_classify_system,
    render_image_classify_user,
    render_image_describe,
)

logger = logging.getLogger(__name__)


class ImageReadRoute(BaseModel):
    image_kind: Literal["document", "non_document"]
    reasoning: str = ""


def _image_payload(content_bytes: bytes, content_type: str) -> list[dict[str, str]]:
    mime = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
    if not mime.startswith("image/"):
        mime = "image/png"
    b64 = base64.b64encode(content_bytes).decode("ascii")
    return [{"data": b64, "mime_type": mime}]


def _call_with_timeout(fn, timeout_s: int):
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(fn)
        return future.result(timeout=timeout_s)


def classify_image_route(
    content_bytes: bytes,
    content_type: str,
    *,
    model_id: str,
    timeout_s: int,
) -> tuple[ImageReadRoute, bool, int]:
    """Classify image route. Returns (route, fallback_used, elapsed_ms)."""

    def _classify() -> ImageReadRoute:
        result = call_llm(
            model_id,
            messages=[
                {"role": "system", "content": render_image_classify_system()},
                {"role": "user", "content": render_image_classify_user()},
            ],
            images=_image_payload(content_bytes, content_type),
            temperature=0.1,
            structured_output=ImageReadRoute,
        )
        if isinstance(result, ImageReadRoute):
            return result
        if isinstance(result, BaseModel):
            return ImageReadRoute.model_validate(result.model_dump())
        return ImageReadRoute.model_validate(result)

    t0 = time.perf_counter()
    try:
        route = _call_with_timeout(_classify, timeout_s)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return route, False, elapsed_ms
    except (FuturesTimeoutError, Exception) as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.warning("Image classify failed, falling back to document/OCR: %s", exc)
        return (
            ImageReadRoute(image_kind="document", reasoning=f"classify failed: {exc}"),
            True,
            elapsed_ms,
        )


def describe_image(
    content_bytes: bytes,
    content_type: str,
    *,
    model_id: str,
    timeout_s: int,
    max_chars: int,
    rule_prompt: str,
) -> tuple[str, int]:
    """Vision-describe a non-document image. Returns (text, elapsed_ms)."""
    prompt = render_image_describe(rule_prompt)

    def _describe() -> str:
        result = call_llm(
            model_id,
            messages=[{"role": "user", "content": prompt}],
            images=_image_payload(content_bytes, content_type),
            temperature=0.2,
        )
        if isinstance(result, str):
            return result
        return str(result)

    t0 = time.perf_counter()
    text = _call_with_timeout(_describe, timeout_s)
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[content truncated]"
    return text, elapsed_ms
