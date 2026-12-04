"""Tests for rule_attachment_reader."""

from __future__ import annotations

from unittest.mock import patch

from hysp_mail.config.settings import Settings
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.protocol.mime_walk import ExtractedAttachment
from hysp_mail.rules.capabilities.image_routing import ImageReadRoute
from hysp_mail.rules.capabilities.read_attachment import classify_attachment, read_attachment_for_rule
from hysp_mail.rules.context.manifest import ReadableAsset, ReadableAssetManifest
from hysp_mail.rules.defaults import (
    DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
    DEFAULT_RULE_OCR_MODEL,
    DEFAULT_RULE_VISION_MODEL,
)
from hysp_mail.utils.snowflake import generate_snowflake_id


def _read_kwargs(settings: Settings | None = None, *, rule_prompt: str = "") -> dict:
    return {
        "ocr_model": DEFAULT_RULE_OCR_MODEL,
        "vision_model": DEFAULT_RULE_VISION_MODEL,
        "image_classify_model": DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
        "rule_prompt": rule_prompt,
        "settings": settings or Settings(),
    }


def _file_manifest() -> ReadableAssetManifest:
    return ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="file",
                filename="note.txt",
                content_type="text/plain",
                size=16,
                file_attachment_index=0,
            )
        ]
    )


def _inbound(*, meta: list[dict] | None = None) -> MailMessage:
    return MailMessage(
        id=generate_snowflake_id(),
        direction="inbound",
        has_attachments=bool(meta),
        attachment_meta=meta,
        r2_bucket="b",
        r2_object_key="k",
    )


def test_classify_attachment():
    assert classify_attachment("text/plain", "notes.txt") == "text"
    assert classify_attachment("application/octet-stream", "data.csv") == "text"
    assert classify_attachment("application/pdf", "invoice.pdf") == "ocr"
    assert classify_attachment("image/png", "scan.png") == "ocr"
    assert classify_attachment("application/zip", "archive.zip") == "unsupported"


@patch("hysp_mail.rules.capabilities.read_attachment.fetch_message_attachment")
def test_read_text_attachment(mock_fetch):
    mock_fetch.return_value = ExtractedAttachment(
        filename="note.txt",
        content_type="text/plain",
        content=b"hello attachment",
    )
    inbound = _inbound(meta=[{"filename": "note.txt", "content_type": "text/plain", "size": 16}])

    out = read_attachment_for_rule(
        inbound,
        0,
        manifest=_file_manifest(),
        **_read_kwargs(),
    )

    assert out["kind"] == "text"
    assert out["content"] == "hello attachment"
    assert out["asset_kind"] == "file"


@patch("hysp_mail.rules.capabilities.read_attachment.call_ocr")
@patch("hysp_mail.rules.capabilities.read_attachment.classify_image_route")
@patch("hysp_mail.rules.capabilities.read_attachment.fetch_message_inline_image")
def test_read_inline_via_ocr(mock_inline, mock_classify, mock_ocr):
    manifest = ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="inline",
                filename="shot.png",
                content_type="image/png",
                size=4,
                content_id="img@x",
            )
        ]
    )
    mock_inline.return_value = ExtractedAttachment(
        filename="shot.png",
        content_type="image/png",
        content=b"\x89PNG",
    )
    mock_classify.return_value = (
        ImageReadRoute(image_kind="document", reasoning="scan"),
        False,
        5,
    )
    mock_ocr.return_value = "screenshot text"
    inbound = _inbound()

    out = read_attachment_for_rule(
        inbound,
        0,
        manifest=manifest,
        **_read_kwargs(),
    )

    assert out["kind"] == "ocr_text"
    assert out["asset_kind"] == "inline"
    assert out["image_kind"] == "document"
    mock_inline.assert_called_once()
    mock_classify.assert_called_once()
    mock_ocr.assert_called_once()


@patch("hysp_mail.rules.capabilities.read_attachment.describe_image")
@patch("hysp_mail.rules.capabilities.read_attachment.classify_image_route")
@patch("hysp_mail.rules.capabilities.read_attachment.fetch_message_inline_image")
def test_read_inline_via_vision(mock_inline, mock_classify, mock_describe):
    manifest = ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="inline",
                filename="photo.jpg",
                content_type="image/jpeg",
                size=4,
                content_id="img@y",
            )
        ]
    )
    mock_inline.return_value = ExtractedAttachment(
        filename="photo.jpg",
        content_type="image/jpeg",
        content=b"\xff\xd8",
    )
    mock_classify.return_value = (
        ImageReadRoute(image_kind="non_document", reasoning="scene photo"),
        False,
        8,
    )
    mock_describe.return_value = ("Office whiteboard photo", 42)
    inbound = _inbound()

    out = read_attachment_for_rule(
        inbound,
        0,
        manifest=manifest,
        **_read_kwargs(rule_prompt="Describe product photos in the email"),
    )

    assert out["kind"] == "image_description"
    assert out["content"] == "Office whiteboard photo"
    assert out["vision_elapsed_ms"] == 42
    mock_describe.assert_called_once()
    assert mock_describe.call_args.kwargs["rule_prompt"] == "Describe product photos in the email"


@patch("hysp_mail.rules.capabilities.read_attachment.ocr_pdf_batched")
@patch("hysp_mail.rules.capabilities.read_attachment.fetch_message_attachment")
def test_read_pdf_via_batched_ocr(mock_fetch, mock_batched):
    from hysp_mail.rules.capabilities.pdf_ocr import PdfOcrResult

    manifest = ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="file",
                filename="doc.pdf",
                content_type="application/pdf",
                size=100,
                file_attachment_index=0,
            )
        ]
    )
    mock_fetch.return_value = ExtractedAttachment(
        filename="doc.pdf",
        content_type="application/pdf",
        content=b"%PDF-1.4",
    )
    mock_batched.return_value = PdfOcrResult(
        text="pdf content",
        pages_processed=45,
        pages_total=45,
        batches=2,
        truncated=False,
        elapsed_ms=100,
    )
    inbound = _inbound(meta=[{"filename": "doc.pdf", "content_type": "application/pdf", "size": 100}])

    out = read_attachment_for_rule(
        inbound,
        0,
        manifest=manifest,
        **_read_kwargs(),
    )

    assert out["kind"] == "ocr_text"
    assert out["content"] == "pdf content"
    assert out["ocr_pages"] == 45
    assert out["ocr_pages_total"] == 45
    assert out["ocr_batches"] == 2
    mock_batched.assert_called_once()


@patch("hysp_mail.rules.capabilities.read_attachment.fetch_message_attachment")
def test_read_unsupported_type(mock_fetch):
    manifest = ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="file",
                filename="data.zip",
                content_type="application/zip",
                size=2,
                file_attachment_index=0,
            )
        ]
    )
    mock_fetch.return_value = ExtractedAttachment(
        filename="data.zip",
        content_type="application/zip",
        content=b"PK",
    )
    inbound = _inbound(meta=[{"filename": "data.zip", "content_type": "application/zip", "size": 2}])

    out = read_attachment_for_rule(
        inbound,
        0,
        manifest=manifest,
        **_read_kwargs(),
    )

    assert out["kind"] == "unsupported"


def test_read_invalid_index():
    inbound = _inbound(meta=[{"filename": "a.txt", "content_type": "text/plain", "size": 1}])

    out = read_attachment_for_rule(
        inbound,
        5,
        manifest=_file_manifest(),
        **_read_kwargs(),
    )

    assert out["kind"] == "error"
    assert "invalid readable asset index" in out["error"]
