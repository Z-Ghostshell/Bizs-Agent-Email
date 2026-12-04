"""Tests for outbound attachment validation and EML round-trip."""

from __future__ import annotations

import base64
from datetime import UTC, datetime

import pytest

from hysp_mail.config.limits import MAX_COMPOSE_ATTACHMENTS_TOTAL_BYTES
from hysp_mail.features.mailing.attachments import (
    OutboundAttachment,
    attachment_meta_for,
    attachments_for_resend,
    validate_and_decode,
)
from hysp_mail.features.mailing.eml import build_outbound_eml
from hysp_mail.protocol.mime_walk import iter_downloadable_attachments
from hysp_mail.schemas.mail import OutboundAttachmentIn


def _item(filename: str, content: bytes, content_type: str = "application/octet-stream") -> OutboundAttachmentIn:
    return OutboundAttachmentIn(
        filename=filename,
        content_type=content_type,
        content_base64=base64.b64encode(content).decode("ascii"),
    )


def test_validate_and_decode_empty():
    assert validate_and_decode(None) == ()
    assert validate_and_decode([]) == ()


def test_validate_and_decode_single_attachment():
    raw = b"hello"
    out = validate_and_decode([_item("note.txt", raw, "text/plain")])
    assert len(out) == 1
    assert out[0].filename == "note.txt"
    assert out[0].content_type == "text/plain"
    assert out[0].content == raw


def test_validate_and_decode_strips_path_from_filename():
    out = validate_and_decode([_item("../../evil.pdf", b"x", "application/pdf")])
    assert out[0].filename == "evil.pdf"


def test_validate_and_decode_rejects_over_total_limit():
    chunk = b"x" * (MAX_COMPOSE_ATTACHMENTS_TOTAL_BYTES // 2 + 1)
    with pytest.raises(ValueError, match="20MB"):
        validate_and_decode([_item("a.bin", chunk), _item("b.bin", chunk)])


def test_validate_and_decode_rejects_invalid_base64():
    with pytest.raises(ValueError, match="invalid base64"):
        validate_and_decode(
            [
                OutboundAttachmentIn(
                    filename="bad.bin",
                    content_base64="not!!!base64",
                )
            ]
        )


def test_attachment_meta_for_and_resend_payload():
    att = OutboundAttachment(filename="a.pdf", content_type="application/pdf", content=b"%PDF")
    meta = attachment_meta_for((att,))
    assert meta == [{"filename": "a.pdf", "content_type": "application/pdf", "size": 4}]
    resend = attachments_for_resend((att,))
    assert resend[0]["filename"] == "a.pdf"
    assert base64.b64decode(resend[0]["content"]) == b"%PDF"


def test_build_outbound_eml_attachment_round_trip():
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    att = OutboundAttachment(filename="doc.txt", content_type="text/plain", content=b"attach me")
    raw = build_outbound_eml(
        from_addr="u@bizs.dev",
        to="r@example.com",
        subject="With file",
        text="body",
        occurred_at=when,
        attachments=(att,),
    )
    extracted = iter_downloadable_attachments(__import__("email").message_from_bytes(raw))
    assert len(extracted) == 1
    assert extracted[0].filename == "doc.txt"
    assert extracted[0].content == b"attach me"
