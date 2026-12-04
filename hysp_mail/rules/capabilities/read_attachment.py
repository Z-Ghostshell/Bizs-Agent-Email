"""read_mail_attachment capability: R2/OCR fetch and OpenAI tool dispatch."""

from __future__ import annotations

import json
import time
from typing import Any, Literal

from hysp_llm_router_client import call_ocr
from hysp_mail.config.settings import Settings
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.threads.attachments import fetch_message_attachment, fetch_message_inline_image
from hysp_mail.rules.capabilities.image_routing import classify_image_route, describe_image
from hysp_mail.rules.capabilities.pdf_ocr import ocr_pdf_batched
from hysp_mail.rules.context.manifest import ReadableAssetManifest

_TEXT_EXTENSIONS = frozenset({".txt", ".csv", ".md", ".json", ".xml", ".log", ".yaml", ".yml"})

AttachmentKind = Literal["text", "ocr_text", "image_description", "unsupported", "error"]


def _ext_lower(filename: str) -> str:
    dot = filename.rfind(".")
    if dot < 0:
        return ""
    return filename[dot:].lower()


def classify_attachment(content_type: str, filename: str) -> Literal["text", "ocr", "unsupported"]:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime.startswith("text/"):
        return "text"
    ext = _ext_lower(filename)
    if ext in _TEXT_EXTENSIONS:
        return "text"
    if mime == "application/pdf" or ext == ".pdf":
        return "ocr"
    if mime.startswith("image/"):
        return "ocr"
    return "unsupported"


def _truncate_content(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars] + "\n[content truncated]", True


def _is_pdf(content_type: str, filename: str) -> bool:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    return mime == "application/pdf" or _ext_lower(filename) == ".pdf"


def _is_image(content_type: str, filename: str) -> bool:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime.startswith("image/"):
        return True
    ext = _ext_lower(filename)
    return ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff"}


def _ocr_image_pages(ocr_text: str) -> int:
    return ocr_text.count("--- Page ") or 1


def _run_ocr(
    content_bytes: bytes,
    content_type: str,
    filename: str,
    *,
    ocr_model: str,
    max_chars: int,
    timeout_s: int,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    if _is_pdf(content_type, filename):
        try:
            result = ocr_pdf_batched(
                content_bytes,
                ocr_model=ocr_model,
                max_chars=max_chars,
                timeout_s=timeout_s,
            )
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        return {
            "content": result.text,
            "truncated": result.truncated,
            "ocr_pages": result.pages_processed,
            "ocr_pages_total": result.pages_total,
            "ocr_batches": result.batches,
            "ocr_elapsed_ms": result.elapsed_ms,
        }

    ocr_text = call_ocr(
        ocr_model,
        content=content_bytes,
        content_type=content_type,
        timeout_s=timeout_s,
    )
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    content, truncated = _truncate_content(ocr_text, max_chars)
    return {
        "content": content,
        "truncated": truncated,
        "ocr_pages": _ocr_image_pages(ocr_text),
        "ocr_pages_total": None,
        "ocr_batches": 1,
        "ocr_elapsed_ms": elapsed_ms,
    }


def _fetch_asset_bytes(
    inbound: MailMessage,
    manifest: ReadableAssetManifest,
    asset_index: int,
) -> tuple[str, str, bytes] | None:
    if asset_index < 0 or asset_index >= len(manifest.assets):
        return None
    asset = manifest.assets[asset_index]
    try:
        if asset.kind == "file":
            file_idx = asset.file_attachment_index
            if file_idx is None:
                return None
            att = fetch_message_attachment(inbound, file_idx)
            return att.filename or asset.filename, att.content_type or asset.content_type, att.content
        if asset.kind == "inline" and asset.content_id:
            att = fetch_message_inline_image(inbound, asset.content_id)
            return att.filename or asset.filename, att.content_type or asset.content_type, att.content
    except Exception:
        return None
    return None


def _image_route_metadata(
    route,
    *,
    classify_fallback: bool,
    classify_elapsed_ms: int,
) -> dict[str, Any]:
    return {
        "image_kind": route.image_kind,
        "image_route_reasoning": route.reasoning,
        "image_classify_fallback": classify_fallback,
        "classify_elapsed_ms": classify_elapsed_ms,
    }


def read_attachment_for_rule(
    inbound: MailMessage,
    index: int,
    *,
    manifest: ReadableAssetManifest,
    ocr_model: str,
    vision_model: str,
    image_classify_model: str,
    rule_prompt: str,
    settings: Settings,
) -> dict[str, Any]:
    """Load readable asset bytes and return extracted content for tool results."""
    if index < 0 or index >= len(manifest.assets):
        return {
            "index": index,
            "kind": "error",
            "error": f"invalid readable asset index {index}",
            "content": "",
            "truncated": False,
            "asset_kind": None,
        }

    asset = manifest.assets[index]
    filename = asset.filename
    content_type = asset.content_type
    size = asset.size
    asset_kind = asset.kind

    if size > settings.RULES_ATTACHMENT_MAX_BYTES:
        return {
            "index": index,
            "filename": filename,
            "content_type": content_type,
            "kind": "error",
            "error": f"asset exceeds max size ({size} bytes)",
            "content": "",
            "truncated": False,
            "asset_kind": asset_kind,
        }

    fetched = _fetch_asset_bytes(inbound, manifest, index)
    if fetched is None:
        return {
            "index": index,
            "filename": filename,
            "content_type": content_type,
            "kind": "error",
            "error": "failed to load asset bytes",
            "content": "",
            "truncated": False,
            "asset_kind": asset_kind,
        }

    filename, content_type, content_bytes = fetched

    if len(content_bytes) > settings.RULES_ATTACHMENT_MAX_BYTES:
        return {
            "index": index,
            "filename": filename,
            "content_type": content_type,
            "kind": "error",
            "error": "asset exceeds max size after fetch",
            "content": "",
            "truncated": False,
            "asset_kind": asset_kind,
        }

    kind = classify_attachment(content_type, filename)
    max_chars = settings.RULES_ATTACHMENT_TEXT_MAX_CHARS

    if kind == "unsupported":
        return {
            "index": index,
            "filename": filename,
            "content_type": content_type,
            "kind": "unsupported",
            "error": f"unsupported type {content_type}",
            "content": "",
            "truncated": False,
            "asset_kind": asset_kind,
        }

    if kind == "text":
        text = content_bytes.decode("utf-8", errors="replace")
        content, truncated = _truncate_content(text, max_chars)
        return {
            "index": index,
            "filename": filename,
            "content_type": content_type,
            "kind": "text",
            "content": content,
            "truncated": truncated,
            "ocr_pages": None,
            "asset_kind": asset_kind,
        }

    try:
        if _is_pdf(content_type, filename):
            ocr_result = _run_ocr(
                content_bytes,
                content_type,
                filename,
                ocr_model=ocr_model,
                max_chars=max_chars,
                timeout_s=settings.RULES_OCR_TIMEOUT_S,
            )
            return {
                "index": index,
                "filename": filename,
                "content_type": content_type,
                "kind": "ocr_text",
                "content": ocr_result["content"],
                "truncated": ocr_result["truncated"],
                "ocr_pages": ocr_result["ocr_pages"],
                "ocr_pages_total": ocr_result.get("ocr_pages_total"),
                "ocr_batches": ocr_result.get("ocr_batches"),
                "ocr_elapsed_ms": ocr_result["ocr_elapsed_ms"],
                "asset_kind": asset_kind,
            }

        if _is_image(content_type, filename):
            route, classify_fallback, classify_elapsed_ms = classify_image_route(
                content_bytes,
                content_type,
                model_id=image_classify_model,
                timeout_s=settings.RULES_IMAGE_CLASSIFY_TIMEOUT_S,
            )
            route_meta = _image_route_metadata(
                route,
                classify_fallback=classify_fallback,
                classify_elapsed_ms=classify_elapsed_ms,
            )

            if route.image_kind == "non_document":
                description, vision_elapsed_ms = describe_image(
                    content_bytes,
                    content_type,
                    model_id=vision_model,
                    timeout_s=settings.RULES_VISION_TIMEOUT_S,
                    max_chars=max_chars,
                    rule_prompt=rule_prompt,
                )
                truncated = len(description) >= max_chars and description.endswith("[content truncated]")
                return {
                    "index": index,
                    "filename": filename,
                    "content_type": content_type,
                    "kind": "image_description",
                    "content": description,
                    "truncated": truncated,
                    "asset_kind": asset_kind,
                    "vision_elapsed_ms": vision_elapsed_ms,
                    **route_meta,
                }

            ocr_result = _run_ocr(
                content_bytes,
                content_type,
                filename,
                ocr_model=ocr_model,
                max_chars=max_chars,
                timeout_s=settings.RULES_OCR_TIMEOUT_S,
            )
            return {
                "index": index,
                "filename": filename,
                "content_type": content_type,
                "kind": "ocr_text",
                "content": ocr_result["content"],
                "truncated": ocr_result["truncated"],
                "ocr_pages": ocr_result["ocr_pages"],
                "ocr_pages_total": ocr_result.get("ocr_pages_total"),
                "ocr_batches": ocr_result.get("ocr_batches"),
                "ocr_elapsed_ms": ocr_result["ocr_elapsed_ms"],
                "asset_kind": asset_kind,
                **route_meta,
            }

        ocr_result = _run_ocr(
            content_bytes,
            content_type,
            filename,
            ocr_model=ocr_model,
            max_chars=max_chars,
            timeout_s=settings.RULES_OCR_TIMEOUT_S,
        )
        return {
            "index": index,
            "filename": filename,
            "content_type": content_type,
            "kind": "ocr_text",
            "content": ocr_result["content"],
            "truncated": ocr_result["truncated"],
            "ocr_pages": ocr_result["ocr_pages"],
            "ocr_pages_total": ocr_result.get("ocr_pages_total"),
            "ocr_batches": ocr_result.get("ocr_batches"),
            "ocr_elapsed_ms": ocr_result["ocr_elapsed_ms"],
            "asset_kind": asset_kind,
        }
    except Exception as exc:
        return {
            "index": index,
            "filename": filename,
            "content_type": content_type,
            "kind": "error",
            "error": str(exc)[:500],
            "content": "",
            "truncated": False,
            "asset_kind": asset_kind,
        }


# --- tool dispatch ---

READ_MAIL_ATTACHMENT_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "read_mail_attachment",
        "description": (
            "Read extracted text for a readable asset index from the email context list. "
            "Includes downloadable files and inline images. "
            "Plain text files return raw content; PDFs return OCR text. "
            "Images are auto-classified then OCR (document) or vision-described (non-document)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "index": {
                    "type": "integer",
                    "minimum": 0,
                    "description": "0-based readable asset index from the email context",
                },
            },
            "required": ["index"],
        },
    },
}


def attachment_tools_enabled(manifest: ReadableAssetManifest) -> bool:
    return bool(manifest.assets)


def execute_read_mail_attachment(
    arguments_json: str,
    *,
    inbound: MailMessage,
    manifest: ReadableAssetManifest,
    ocr_model: str,
    vision_model: str,
    image_classify_model: str,
    rule_prompt: str,
    settings: Settings,
) -> tuple[dict[str, Any], str]:
    """Parse tool args, read asset, return (summary dict for trace, JSON for LLM)."""
    try:
        args = json.loads(arguments_json or "{}")
        index = int(args["index"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        err = {"error": f"invalid arguments: {exc}", "content": ""}
        return {"kind": "error", "error": err["error"]}, json.dumps(err)

    result = read_attachment_for_rule(
        inbound,
        index,
        manifest=manifest,
        ocr_model=ocr_model,
        vision_model=vision_model,
        image_classify_model=image_classify_model,
        rule_prompt=rule_prompt,
        settings=settings,
    )
    llm_payload = {
        "index": result.get("index"),
        "filename": result.get("filename"),
        "kind": result.get("kind"),
        "content": result.get("content") or "",
        "truncated": result.get("truncated", False),
        "error": result.get("error"),
        "asset_kind": result.get("asset_kind"),
    }
    content = str(result.get("content") or "")
    elapsed_ms = result.get("ocr_elapsed_ms") or result.get("vision_elapsed_ms")
    trace_summary = {
        "index": result.get("index"),
        "filename": result.get("filename"),
        "content_type": result.get("content_type"),
        "result_kind": result.get("kind"),
        "asset_kind": result.get("asset_kind"),
        "content_chars": len(content),
        "content_preview": content[:500] if content else None,
        "truncated": result.get("truncated"),
        "ocr_pages": result.get("ocr_pages"),
        "ocr_pages_total": result.get("ocr_pages_total"),
        "ocr_batches": result.get("ocr_batches"),
        "elapsed_ms": elapsed_ms,
        "error": result.get("error"),
        "image_kind": result.get("image_kind"),
        "image_route_reasoning": result.get("image_route_reasoning"),
        "image_classify_fallback": result.get("image_classify_fallback"),
        "classify_elapsed_ms": result.get("classify_elapsed_ms"),
        "vision_elapsed_ms": result.get("vision_elapsed_ms"),
        "ocr_elapsed_ms": result.get("ocr_elapsed_ms"),
    }
    return trace_summary, json.dumps(llm_payload)
