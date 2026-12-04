"""Tests for inbound loop-guard header detection in parse_eml."""

from __future__ import annotations

from hysp_mail.protocol.parse import parse_eml


def test_parse_hysp_rule_reply_header_sets_auto_forwarded() -> None:
    raw = b"""From: user@bizs.dev
To: sender@ext.com
Subject: Re: Hello
X-Hysp-Rule-Reply: hysp-mail
Message-ID: <rule-reply@test>

Thanks
"""
    parsed = parse_eml(raw)
    assert parsed.is_auto_forwarded is True
    assert parsed.is_rule_outbound is True


def test_parse_hysp_rule_forward_header_sets_auto_forwarded() -> None:
    raw = b"""From: sender@ext.com
To: user@bizs.dev
Subject: Fwd: Hello
X-Hysp-Rule-Forward: hysp-mail
Message-ID: <rule-fwd@test>

Body text
"""
    parsed = parse_eml(raw)
    assert parsed.is_auto_forwarded is True
    assert parsed.is_rule_outbound is True


def test_parse_hysp_user_forward_header_sets_auto_forwarded() -> None:
    raw = b"""From: sender@ext.com
To: user@bizs.dev
Subject: Hello
X-Hysp-User-Forward: hysp-mail
Message-ID: <user-fwd@test>

Body
"""
    parsed = parse_eml(raw)
    assert parsed.is_auto_forwarded is True
    assert parsed.is_rule_outbound is False


def test_parse_legacy_auto_forward_header_still_works() -> None:
    raw = b"""From: sender@ext.com
To: user@bizs.dev
Subject: Hello
X-Auto-Forward: hysp-mail
Message-ID: <auto-fwd@test>

Body
"""
    parsed = parse_eml(raw)
    assert parsed.is_auto_forwarded is True
    assert parsed.is_rule_outbound is False


def test_parse_hysp_rule_sendto_header_sets_auto_forwarded() -> None:
    raw = b"""From: sender@ext.com
To: user@bizs.dev
Subject: Notify
X-Hysp-Rule-Sendto: hysp-mail
Message-ID: <rule-sendto@test>

Receive: Hello
"""
    parsed = parse_eml(raw)
    assert parsed.is_auto_forwarded is True
    assert parsed.is_rule_outbound is True


def test_parse_normal_mail_not_auto_forwarded() -> None:
    raw = b"""From: sender@ext.com
To: user@bizs.dev
Subject: Hello
Message-ID: <normal@test>

Body
"""
    parsed = parse_eml(raw)
    assert parsed.is_auto_forwarded is False
    assert parsed.is_rule_outbound is False
