"""Tests for rule_readable_assets manifest builder."""

from __future__ import annotations

from unittest.mock import patch

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.rules.context.manifest import ReadableAssetManifest, build_readable_assets
from hysp_mail.utils.snowflake import generate_snowflake_id

INLINE_EML = b"""From: a@x.com
To: u@bizs.dev
Subject: Inline
MIME-Version: 1.0
Content-Type: multipart/related; boundary="b"

--b
Content-Type: text/html; charset=utf-8

<html><body><img src="cid:logo@x"></body></html>
--b
Content-Type: image/png
Content-Disposition: inline
Content-ID: <logo@x>

PNGDATA
--b--
"""


def _inbound(**kwargs) -> MailMessage:
    defaults = {
        "id": generate_snowflake_id(),
        "direction": "inbound",
        "r2_bucket": "b",
        "r2_object_key": "k",
    }
    defaults.update(kwargs)
    return MailMessage(**defaults)


def test_build_empty_manifest():
    m = build_readable_assets(_inbound())
    assert m.assets == []


def test_build_file_assets_only():
    inbound = _inbound(
        has_attachments=True,
        attachment_meta=[{"filename": "a.pdf", "content_type": "application/pdf", "size": 10}],
    )
    m = build_readable_assets(inbound)
    assert len(m.assets) == 1
    assert m.assets[0].kind == "file"
    assert m.assets[0].file_attachment_index == 0


@patch("hysp_mail.rules.context.manifest.fetch_eml")
def test_build_includes_inline_cid(mock_fetch):
    mock_fetch.return_value = INLINE_EML
    inbound = _inbound(
        html_body='<html><body><img src="cid:logo@x"></body></html>',
    )
    m = build_readable_assets(inbound)
    assert len(m.assets) == 1
    assert m.assets[0].kind == "inline"
    assert m.assets[0].content_id == "logo@x"
    assert m.assets[0].size == len(b"PNGDATA")


@patch("hysp_mail.rules.context.manifest.fetch_eml")
def test_build_mixed_file_and_inline(mock_fetch):
    mock_fetch.return_value = INLINE_EML
    inbound = _inbound(
        has_attachments=True,
        attachment_meta=[{"filename": "doc.pdf", "content_type": "application/pdf", "size": 5}],
        html_body='<html><body><img src="cid:logo@x"></body></html>',
    )
    m = build_readable_assets(inbound)
    assert len(m.assets) == 2
    assert m.assets[0].kind == "file"
    assert m.assets[1].kind == "inline"


@patch("hysp_mail.rules.context.manifest.fetch_eml")
def test_build_dedupes_cid(mock_fetch):
    mock_fetch.return_value = INLINE_EML
    html = '<img src="cid:logo@x"><img src="cid:logo@x">'
    inbound = _inbound(html_body=html)
    m = build_readable_assets(inbound)
    assert len(m.assets) == 1


@patch("hysp_mail.rules.context.manifest.fetch_eml")
def test_build_skips_inline_when_html_has_only_data_urls(mock_fetch):
    """Sender-native data: URLs are not expanded into readable inline assets."""
    mock_fetch.return_value = INLINE_EML
    import base64

    b64 = base64.b64encode(b"PNGDATA").decode("ascii")
    html = f'<html><body><img src="data:image/png;base64,{b64}"></body></html>'
    inbound = _inbound(html_body=html)
    m = build_readable_assets(inbound)
    assert m.assets == []


@patch("hysp_mail.rules.context.manifest.fetch_eml")
def test_build_only_cids_referenced_in_html(mock_fetch):
    multi_eml = b"""From: a@x.com
To: u@bizs.dev
Subject: Multi
MIME-Version: 1.0
Content-Type: multipart/related; boundary="b"

--b
Content-Type: text/html; charset=utf-8

<html><body><img src="cid:big@x"></body></html>
--b
Content-Type: image/png
Content-Disposition: inline
Content-ID: <small@x>

SMALL
--b
Content-Type: image/png
Content-Disposition: inline
Content-ID: <big@x>

BIGIMAGE
--b--
"""
    mock_fetch.return_value = multi_eml
    inbound = _inbound(html_body='<html><body><img src="cid:big@x"></body></html>')
    m = build_readable_assets(inbound)
    assert len(m.assets) == 1
    assert m.assets[0].content_id == "big@x"


def test_manifest_caches_eml():
    m = ReadableAssetManifest(assets=[], _eml_raw=b"raw")
    inbound = _inbound()
    assert m.get_eml_raw(inbound) == b"raw"
