"""Tests for batched PDF OCR."""

from __future__ import annotations

import io
from unittest.mock import patch

from pypdf import PdfWriter

from hysp_mail.config.limits import OCR_MAX_PAGES_PER_REQUEST
from hysp_mail.rules.capabilities.pdf_ocr import (
    extract_pdf_page_range,
    ocr_pdf_batched,
    pdf_page_count,
    renumber_page_markers,
)


def _make_pdf(num_pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=72, height=72)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_pdf_page_count_and_extract_range():
    data = _make_pdf(5)
    assert pdf_page_count(data) == 5
    sub = extract_pdf_page_range(data, 1, 4)
    assert pdf_page_count(sub) == 3


def test_renumber_page_markers():
    text = "--- Page 1 ---\nhello\n\n--- Page 2 ---\nworld"
    out = renumber_page_markers(text, page_offset=30)
    assert "--- Page 31 ---" in out
    assert "--- Page 32 ---" in out
    assert "--- Page 1 ---" not in out


@patch("hysp_mail.rules.capabilities.pdf_ocr.call_ocr")
def test_ocr_pdf_batched_single_batch(mock_ocr):
    mock_ocr.return_value = "--- Page 1 ---\ntext"
    data = _make_pdf(10)
    result = ocr_pdf_batched(
        data,
        ocr_model="mistral-ocr-4-0",
        max_chars=10_000,
        timeout_s=60,
    )
    assert mock_ocr.call_count == 1
    assert result.pages_total == 10
    assert result.pages_processed == 10
    assert result.batches == 1
    assert result.truncated is False


@patch("hysp_mail.rules.capabilities.pdf_ocr.call_ocr")
def test_ocr_pdf_batched_multiple_batches(mock_ocr):
    mock_ocr.side_effect = lambda *a, **k: "--- Page 1 ---\nchunk"
    data = _make_pdf(45)
    result = ocr_pdf_batched(
        data,
        ocr_model="mistral-ocr-4-0",
        max_chars=10_000,
        timeout_s=60,
    )
    assert mock_ocr.call_count == 2
    assert result.pages_total == 45
    assert result.pages_processed == 45
    assert result.batches == 2


@patch("hysp_mail.rules.capabilities.pdf_ocr.call_ocr")
def test_ocr_pdf_batched_stops_at_max_chars(mock_ocr):
    long_text = "x" * 100
    mock_ocr.return_value = f"--- Page 1 ---\n{long_text}"
    data = _make_pdf(45)
    result = ocr_pdf_batched(
        data,
        ocr_model="mistral-ocr-4-0",
        max_chars=50,
        timeout_s=60,
        max_pages_per_request=OCR_MAX_PAGES_PER_REQUEST,
    )
    assert mock_ocr.call_count == 1
    assert result.pages_processed == OCR_MAX_PAGES_PER_REQUEST
    assert result.truncated is True
    assert len(result.text) <= 50 + len("\n[content truncated]")
