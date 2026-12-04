"""Tests for inline CID extraction from .eml blobs."""

from __future__ import annotations

import base64

import pytest

from hysp_mail.protocol.inline_extract import extract_inline_by_content_id

PNG_1X1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

EML_WITH_INLINE = b"""From: a@example.com
To: b@example.com
Subject: Inline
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

EML_X_ATTACHMENT_ID = b"""From: a@example.com
To: b@example.com
Subject: Gmail style
MIME-Version: 1.0
Content-Type: multipart/related; boundary="bnd"

--bnd
Content-Type: text/html; charset=utf-8

<html><img src="cid:ii_abc123"></html>
--bnd
Content-Type: image/png
Content-Disposition: inline
X-Attachment-Id: ii_abc123

\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82
--bnd--
"""


def test_extract_inline_by_content_id():
    att = extract_inline_by_content_id(EML_WITH_INLINE, "logo@x")
    assert att.content_type == "image/png"
    assert att.content.startswith(b"\x89PNG")


def test_extract_inline_by_content_id_bracket_form():
    att = extract_inline_by_content_id(EML_WITH_INLINE, "<logo@x>")
    assert att.content_type == "image/png"


def test_extract_inline_by_x_attachment_id():
    att = extract_inline_by_content_id(EML_X_ATTACHMENT_ID, "ii_abc123")
    assert att.content_type == "image/png"
    assert len(att.content) > 0


def test_extract_inline_not_found():
    with pytest.raises(IndexError):
        extract_inline_by_content_id(EML_WITH_INLINE, "missing@x")


EML_GMAIL_ATTACHMENT_DISPOSITION = b"""From: a@example.com
To: b@example.com
Subject: Gmail forward
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="bnd"

--bnd
Content-Type: text/html; charset=utf-8

<html><img src="cid:ii_mr5nih5k0"></html>
--bnd
Content-Type: image/png
Content-Disposition: attachment; filename="image.png"
Content-ID: <ii_mr5nih5k0>

\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82
--bnd--
"""


def test_extract_inline_gmail_attachment_disposition():
    att = extract_inline_by_content_id(EML_GMAIL_ATTACHMENT_DISPOSITION, "ii_mr5nih5k0")
    assert att.content_type == "image/png"
    assert len(att.content) > 0
