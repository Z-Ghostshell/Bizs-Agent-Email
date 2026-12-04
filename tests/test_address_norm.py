"""Tests for email address normalization."""

from __future__ import annotations

import pytest

from hysp_mail.features.mailing.resend_keys import _domain_from_from_address
from hysp_mail.protocol.addressing import (
    InvalidAddressError,
    canonicalize_address,
    canonicalize_domain,
    canonicalize_or_legacy_address,
    normalize_mail_address,
    normalize_recipient_header,
)


def test_normalize_strips_trailing_angle_bracket() -> None:
    assert normalize_mail_address("support@moe-team.com>") == "support@moe-team.com"


def test_normalize_angle_bracket_header() -> None:
    assert normalize_mail_address("Support <support@moe-team.com>") == "support@moe-team.com"


def test_canonicalize_rejects_display_name_and_multiple_addresses() -> None:
    with pytest.raises(InvalidAddressError):
        canonicalize_address("Support <support@moe-team.com>")
    with pytest.raises(InvalidAddressError):
        canonicalize_address("Support <support@moe-team.com>, victim@moe-team.com")


def test_canonicalize_requires_ascii_local_part_and_uses_ascii_domain() -> None:
    with pytest.raises(InvalidAddressError):
        canonicalize_address("tést@bizs.dev")
    assert canonicalize_address("USER@ｅｘａｍｐｌｅ.com") == "user@example.com"
    assert canonicalize_address("USER@bücher.de") == "user@xn--bcher-kva.de"
    assert canonicalize_address("USER@xn--bcher-kva.de") == "user@xn--bcher-kva.de"


def test_canonicalize_domain_uses_account_address_contract() -> None:
    assert canonicalize_domain(" BÜCHER.de ") == "xn--bcher-kva.de"
    assert canonicalize_domain("ｅｘａｍｐｌｅ.com") == "example.com"
    with pytest.raises(InvalidAddressError):
        canonicalize_domain("invalid_domain")


def test_account_lookup_canonicalizes_valid_idna_and_preserves_legacy_ascii() -> None:
    assert canonicalize_or_legacy_address("USER@bücher.de") == "user@xn--bcher-kva.de"
    assert canonicalize_or_legacy_address(" Legacy@LOCALHOST ") == "legacy@localhost"


def test_lenient_mail_normalization_preserves_nfc_fallback() -> None:
    assert normalize_mail_address("tést@example.com") == "tést@example.com"
    assert normalize_mail_address("tést@example.com") == "tést@example.com"


def test_domain_from_address_with_stray_bracket() -> None:
    assert _domain_from_from_address("support@moe-team.com>") == "moe-team.com"
    assert _domain_from_from_address("Team <support@moe-team.com>>") == "moe-team.com"


def test_normalize_recipient_header_preserves_display_name() -> None:
    assert normalize_recipient_header("Customer <cust@example.com>") == "Customer <cust@example.com>"
