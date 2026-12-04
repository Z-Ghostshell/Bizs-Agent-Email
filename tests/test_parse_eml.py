from hysp_mail.protocol.parse import extract_attachment_from_eml, parse_eml


def test_parse_eml_minimal():
    raw = b"""From: a@example.com
To: b@example.com
Subject: Hello
Message-ID: <mid@test>
Content-Type: text/plain; charset=utf-8

Body line
"""
    p = parse_eml(raw)
    assert "Body line" in p.text_body
    assert p.in_reply_to is None
    assert not p.has_attachments
    assert p.subject == "Hello"
    assert p.header_from == "a@example.com"
    assert p.message_id_header == "<mid@test>"


def test_parse_eml_header_from_preserves_display_name():
    raw = b"""From: Example <support@moe-team.com>
To: user@moe-team.com
Subject: Token
Content-Type: text/plain; charset=utf-8

body
"""
    p = parse_eml(raw)
    assert p.header_from == "Example <support@moe-team.com>"


def test_parse_eml_threading_headers():
    raw = b"""Message-ID: <root@x>
In-Reply-To: <prev@x>
References: <a@x> <b@x>
Content-Type: text/plain

Hi
"""
    p = parse_eml(raw)
    assert p.in_reply_to == "<prev@x>"
    assert p.references == "<a@x> <b@x>"


def test_parse_eml_multipart_alternative_html():
    raw = b"""From: a@example.com
To: b@example.com
Subject: Both
MIME-Version: 1.0
Content-Type: multipart/alternative; boundary="bnd"

--bnd
Content-Type: text/plain; charset=utf-8

Plain line
--bnd
Content-Type: text/html; charset=utf-8

<p>HTML paragraph</p>
--bnd--
"""
    p = parse_eml(raw)
    assert "Plain line" in p.text_body
    assert p.html_body is not None
    assert "<p>HTML paragraph</p>" in p.html_body


def test_extract_attachment_from_eml():
    raw = b"""From: a@example.com
To: b@example.com
Subject: RFP
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="bnd"

--bnd
Content-Type: text/plain; charset=utf-8

See attached
--bnd
Content-Disposition: attachment; filename="rfp.pdf"
Content-Type: application/pdf

%PDF-fake-content
--bnd--
"""
    att = extract_attachment_from_eml(raw, 0)
    assert att.filename == "rfp.pdf"
    assert att.content_type == "application/pdf"
    assert b"%PDF-fake-content" in att.content


def test_parse_eml_inline_pdf_attachment():
    raw = b"""From: a@example.com
To: b@example.com
Subject: Inline PDF
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="bnd"

--bnd
Content-Type: text/plain; charset=utf-8

See doc
--bnd
Content-Disposition: inline; filename="doc.pdf"
Content-Type: application/pdf

%PDF-inline
--bnd--
"""
    p = parse_eml(raw)
    assert p.has_attachments
    assert len(p.attachment_meta) == 1
    assert p.attachment_meta[0]["filename"] == "doc.pdf"


def test_parse_eml_inline_cid_image_preserves_cid():
    raw = b"""From: a@example.com
To: b@example.com
Subject: Newsletter
MIME-Version: 1.0
Content-Type: multipart/related; boundary="bnd"

--bnd
Content-Type: text/html; charset=utf-8

<html><body><img src="cid:logo@x"></body></html>
--bnd
Content-Type: image/png
Content-Disposition: inline
Content-ID: <logo@x>

\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82
--bnd--
"""
    p = parse_eml(raw)
    assert not p.has_attachments
    assert p.html_body is not None
    assert "cid:logo@x" in p.html_body
    assert "data:image/png;base64," not in p.html_body


def test_parse_eml_multiple_inline_images_keep_cid():
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
        b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00"
        b"\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    raw = (
        b"""From: a@example.com
To: b@example.com
Subject: Multi inline
MIME-Version: 1.0
Content-Type: multipart/related; boundary="bnd"

--bnd
Content-Type: text/html; charset=utf-8

<html>
<img src="cid:img1@x">
<img src="cid:img2@x">
<img src="cid:img3@x">
</html>
--bnd
Content-Type: image/png
Content-Disposition: inline
Content-ID: <img1@x>

"""
        + png
        + b"""
--bnd
Content-Type: image/png
Content-Disposition: inline
Content-ID: <img2@x>

"""
        + png
        + b"""
--bnd
Content-Type: image/png
Content-Disposition: inline
Content-ID: <img3@x>

"""
        + png
        + b"""
--bnd--
"""
    )
    p = parse_eml(raw)
    assert p.html_body is not None
    assert p.html_body.count("cid:img") == 3
    assert "data:image/png;base64," not in p.html_body


def test_parse_eml_large_inline_keeps_cid():
    big = b"x" * (81 * 1024)
    raw = (
        b"""From: a@example.com
To: b@example.com
Subject: Big inline
MIME-Version: 1.0
Content-Type: multipart/related; boundary="bnd"

--bnd
Content-Type: text/html; charset=utf-8

<img src="cid:big@x">
--bnd
Content-Type: image/png
Content-Disposition: inline
Content-ID: <big@x>

"""
        + big
        + b"""
--bnd--
"""
    )
    p = parse_eml(raw)
    assert p.html_body is not None
    assert "cid:big@x" in p.html_body
    assert "data:image/png;base64," not in p.html_body


def test_extract_attachment_index_matches_meta():
    raw = b"""From: a@example.com
To: b@example.com
Subject: Two files
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="bnd"

--bnd
Content-Type: text/plain; charset=utf-8

Hi
--bnd
Content-Disposition: attachment; filename="a.txt"
Content-Type: text/plain

file-a
--bnd
Content-Disposition: inline; filename="b.pdf"
Content-Type: application/pdf

%PDF-b
--bnd--
"""
    p = parse_eml(raw)
    assert len(p.attachment_meta) == 2
    a0 = extract_attachment_from_eml(raw, 0)
    a1 = extract_attachment_from_eml(raw, 1)
    assert a0.filename == "a.txt"
    assert a1.filename == "b.pdf"


def test_parse_eml_attachment_disposition_cid_in_html_not_in_meta():
    """Image referenced as cid in HTML is inline, not a downloadable attachment."""
    raw = b"""From: a@example.com
To: b@example.com
Subject: Attached logo
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="bnd"

--bnd
Content-Type: text/html; charset=utf-8

<html><img src="cid:logo@x"></html>
--bnd
Content-Disposition: attachment; filename="logo.png"
Content-Type: image/png
Content-ID: <logo@x>

PNGDATA
--bnd--
"""
    p = parse_eml(raw)
    assert not p.has_attachments
    assert p.attachment_meta == []
