"""Tests for outbound RFC822 builder."""

from __future__ import annotations

from datetime import UTC, datetime

from hysp_mail.features.mailing.eml import build_outbound_eml
from hysp_mail.protocol.parse import parse_eml


def test_build_outbound_eml_text_round_trip():
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    raw = build_outbound_eml(
        from_addr="User <u@bizs.dev>",
        to="recipient@example.com",
        subject="Hello",
        text="plain body",
        message_id="<out@test>",
        occurred_at=when,
        headers={"X-Hysp-Rule-Sendto": "hysp-mail"},
    )
    parsed = parse_eml(raw)
    assert parsed.text_body == "plain body"
    assert parsed.subject == "Hello"
    assert parsed.message_id_header == "<out@test>"


def test_build_outbound_eml_fallback_message_id_unique():
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    raw_a = build_outbound_eml(
        from_addr="u@bizs.dev",
        to="a@example.com",
        subject="A",
        text="a",
        occurred_at=when,
    )
    raw_b = build_outbound_eml(
        from_addr="u@bizs.dev",
        to="b@example.com",
        subject="B",
        text="b",
        occurred_at=when,
    )
    mid_a = parse_eml(raw_a).message_id_header
    mid_b = parse_eml(raw_b).message_id_header
    assert mid_a
    assert mid_b
    assert mid_a != mid_b
    assert mid_a.startswith("<outbound.")
    assert mid_a.endswith("@bizs.dev>")


def test_build_outbound_eml_multipart_alternative():
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    raw = build_outbound_eml(
        from_addr="u@bizs.dev",
        to="r@example.com",
        subject="Both",
        text="text part",
        html="<p>html part</p>",
        message_id="<both@test>",
        occurred_at=when,
    )
    parsed = parse_eml(raw)
    assert "text part" in (parsed.text_body or "")
    assert parsed.html_body is not None
    assert "html part" in parsed.html_body


def test_build_outbound_eml_inline_cid_extractable():
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
        b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00"
        b"\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    from hysp_mail.features.mailing.attachments import OutboundAttachment
    from hysp_mail.protocol.inline_extract import extract_inline_by_content_id

    raw = build_outbound_eml(
        from_addr="u@bizs.dev",
        to="fwd@ext.com",
        subject="Fwd",
        html='<img src="cid:logo@x">',
        message_id="<fwd@test>",
        occurred_at=when,
        attachments=(
            OutboundAttachment(
                filename="inline-logo@x.png",
                content_type="image/png",
                content=png,
                content_id="logo@x",
            ),
        ),
    )
    att = extract_inline_by_content_id(raw, "logo@x")
    assert att.content_type == "image/png"
    assert att.content == png
