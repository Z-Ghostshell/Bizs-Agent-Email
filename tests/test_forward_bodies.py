"""Tests for MIME-forward body preparation."""

from __future__ import annotations

from unittest.mock import patch

from hysp_mail.features.mailing.forward_bodies import prepare_mime_forward

EML_WITH_INLINE = b"""From: planner@hotel.com
To: user@bizs.dev
Subject: Newsletter
MIME-Version: 1.0
Content-Type: multipart/related; boundary="bnd"

--bnd
Content-Type: text/html; charset=utf-8

<html><img src="cid:logo@x"></html>
--bnd
Content-Type: image/png
Content-Disposition: inline
Content-ID: <logo@x>

\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82
--bnd--
"""


def test_prepare_mime_forward_preserves_cid_and_builds_inline_attachments() -> None:
    with patch("hysp_mail.features.mailing.forward_bodies.fetch_eml", return_value=EML_WITH_INLINE):
        payload = prepare_mime_forward(
            source_bucket="b",
            source_object_key="k",
            fallback_html="<p>db html ignored when eml loads</p>",
        )
    assert payload.html is not None
    assert 'src="cid:logo@x"' in payload.html
    assert "data:image" not in payload.html
    assert len(payload.attachments) == 1
    assert payload.attachments[0].content_id == "logo@x"
    assert payload.attachments[0].content_type == "image/png"


def test_prepare_mime_forward_without_source_uses_db_fallback() -> None:
    with patch("hysp_mail.features.mailing.forward_bodies.fetch_eml") as fetch:
        payload = prepare_mime_forward(fallback_text="plain", fallback_html="<p>no inline</p>")
    fetch.assert_not_called()
    assert payload.text == "plain"
    assert payload.html == "<p>no inline</p>"
    assert payload.attachments == ()


def test_prepare_mime_forward_empty_fallback_uses_placeholder() -> None:
    payload = prepare_mime_forward()
    assert payload.text == "(no body)"
    assert payload.html is None
    assert payload.attachments == ()
