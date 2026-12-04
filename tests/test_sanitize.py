"""Tests for hysp_mail.protocol.sanitize."""

from __future__ import annotations

import re

from hysp_mail.protocol.sanitize import sanitize_email_html


def test_strips_script_tags_and_content() -> None:
    out = sanitize_email_html("<script>alert(1)</script><p>ok</p>")
    assert "<script" not in out.lower()
    assert "alert" not in out
    assert "ok" in out


def test_preserves_style_block_and_inline_styles() -> None:
    html = '<style type="text/css">.x{color:red}</style><p class="x" style="margin:0">Hi</p>'
    out = sanitize_email_html(html)
    assert "<style" in out
    assert "color:red" in out.replace(" ", "")
    assert 'style="margin:0"' in out or "margin:0" in out
    assert "Hi" in out


def test_strips_on_event_handlers() -> None:
    out = sanitize_email_html('<img src="https://example.com/a.png" onerror="alert(1)">')
    assert "onerror" not in out.lower()
    assert "https://example.com/a.png" in out


def test_strips_javascript_href() -> None:
    out = sanitize_email_html('<a href="javascript:alert(1)">click</a>')
    assert "javascript" not in out.lower()
    assert "click" in out


def test_strips_iframe_form_meta_base() -> None:
    html = (
        "<iframe src='https://evil'></iframe>"
        '<form action="/x"><input type="text"></form>'
        "<meta http-equiv='refresh' content='0;url=//evil'>"
        "<base href='https://evil/'>"
        "<p>safe</p>"
    )
    out = sanitize_email_html(html)
    assert "iframe" not in out.lower()
    assert "form" not in out.lower()
    assert "meta" not in out.lower()
    assert "base" not in out.lower()
    assert "safe" in out


def test_preserves_https_data_cid_img_src() -> None:
    samples = [
        '<img src="https://cdn.example/logo.png" alt="l">',
        '<img src="data:image/png;base64,AAAA" alt="inline">',
        '<img src="cid:part123" alt="embed">',
    ]
    for h in samples:
        out = sanitize_email_html(h)
        m = re.search(r'src="([^"]+)"', out)
        assert m is not None
        src = m.group(1)
        assert src.startswith(("https://", "data:", "cid:"))


def test_preserves_table_layout() -> None:
    html = (
        "<table width='100%' cellpadding='2' cellspacing='0' border='0' bgcolor='#fff'>"
        "<tr><td colspan='2' rowspan='1' align='center'>Cell</td></tr></table>"
    )
    out = sanitize_email_html(html)
    assert "<table" in out
    assert "Cell" in out
    assert "colspan" in out
