from hysp_mail.protocol.header_decode import decode_mime_header
from hysp_mail.protocol.parse import parse_eml


def test_decode_mime_header_utf8_base64():
    encoded = "=?UTF-8?B?RndkOiDmtYvor5Xlj5HpgIHpgq7ku7Y=?="
    assert decode_mime_header(encoded) == "Fwd: 测试发送邮件"


def test_decode_mime_header_plain_unchanged():
    assert decode_mime_header("Hello world") == "Hello world"


def test_decode_mime_header_empty():
    assert decode_mime_header(None) is None
    assert decode_mime_header("   ") is None


def test_decode_mime_header_utf8_quoted_printable():
    encoded = "=?UTF-8?Q?=E6=B5=8B=E8=AF=95?="
    assert decode_mime_header(encoded) == "测试"


def test_parse_eml_encoded_subject():
    raw = b"""From: a@example.com
To: b@example.com
Subject: =?UTF-8?B?RndkOiDmtYvor5Xlj5HpgIHpgq7ku7Y=?=
Content-Type: text/plain; charset=utf-8

body
"""
    p = parse_eml(raw)
    assert p.subject == "Fwd: 测试发送邮件"


def test_parse_eml_encoded_from_display_name():
    raw = b"""From: =?UTF-8?B?5rWL6K+V?= <user@example.com>
To: b@example.com
Subject: Hi
Content-Type: text/plain; charset=utf-8

body
"""
    p = parse_eml(raw)
    assert p.header_from == "测试 <user@example.com>"
