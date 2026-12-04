"""PDF page splitting and batched OCR for smart-rule attachments."""

from __future__ import annotations

import io
import re
import time
from dataclasses import dataclass

from pypdf import PdfReader, PdfWriter

from hysp_llm_router_client import call_ocr
from hysp_mail.config.limits import OCR_MAX_PAGES_PER_REQUEST

_PAGE_MARKER_RE = re.compile(r"^--- Page (\d+) ---$", re.MULTILINE)


def pdf_page_count(data: bytes) -> int:
    """Return page count; raise ValueError for corrupt or empty PDFs."""
    try:
        reader = PdfReader(io.BytesIO(data))
        count = len(reader.pages)
    except Exception as exc:
        raise ValueError(f"invalid PDF: {exc}") from exc
    if count < 1:
        raise ValueError("PDF has no pages")
    return count


def extract_pdf_page_range(data: bytes, start: int, end: int) -> bytes:
    """Return sub-PDF bytes for pages [start, end) (0-based, end exclusive)."""
    reader = PdfReader(io.BytesIO(data))
    writer = PdfWriter()
    for i in range(start, end):
        writer.add_page(reader.pages[i])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def renumber_page_markers(text: str, *, page_offset: int) -> str:
    """Shift --- Page N --- markers by page_offset (batch-local → global)."""

    def _repl(match: re.Match[str]) -> str:
        local_page = int(match.group(1))
        return f"--- Page {page_offset + local_page} ---"

    return _PAGE_MARKER_RE.sub(_repl, text)


def truncate_ocr_text(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars] + "\n[content truncated]", True


@dataclass(frozen=True)
class PdfOcrResult:
    text: str
    pages_processed: int
    pages_total: int
    batches: int
    truncated: bool
    elapsed_ms: int


def ocr_pdf_batched(
    content_bytes: bytes,
    *,
    ocr_model: str,
    max_chars: int,
    timeout_s: int,
    max_pages_per_request: int = OCR_MAX_PAGES_PER_REQUEST,
) -> PdfOcrResult:
    """OCR a PDF in page batches; stop early when max_chars is reached."""
    pages_total = pdf_page_count(content_bytes)
    parts: list[str] = []
    pages_processed = 0
    batches = 0
    elapsed_ms = 0

    for batch_start in range(0, pages_total, max_pages_per_request):
        combined = "\n\n".join(parts)
        if combined and len(combined) >= max_chars:
            break

        batch_end = min(batch_start + max_pages_per_request, pages_total)
        chunk_pdf = extract_pdf_page_range(content_bytes, batch_start, batch_end)

        t0 = time.perf_counter()
        batch_text = call_ocr(
            ocr_model,
            content=chunk_pdf,
            content_type="application/pdf",
            timeout_s=timeout_s,
        )
        elapsed_ms += int((time.perf_counter() - t0) * 1000)
        batches += 1

        batch_text = renumber_page_markers(batch_text, page_offset=batch_start)
        parts.append(batch_text)
        pages_processed += batch_end - batch_start

        if len("\n\n".join(parts)) >= max_chars:
            break

    content, truncated = truncate_ocr_text("\n\n".join(parts), max_chars)
    return PdfOcrResult(
        text=content,
        pages_processed=pages_processed,
        pages_total=pages_total,
        batches=batches,
        truncated=truncated,
        elapsed_ms=elapsed_ms,
    )
