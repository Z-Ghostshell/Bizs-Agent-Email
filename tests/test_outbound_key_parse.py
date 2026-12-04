"""Tests for mailbox outbound object key parsing."""

from __future__ import annotations

from datetime import UTC, datetime

from hysp_mail.features.mailing.archive import (
    is_mailbox_outbound_eml_key,
    mailbox_from_outbound_key,
    outbound_key_matches_time_range,
    outbound_list_prefixes_for_mailbox,
)

OUTBOUND_KEY = "outbound/bizs.dev/hiram/2026-07-04/recipient_at_example.com/1783713600000/re-project-a1b2c3d4.eml"
SUPPORTED = {"bizs.dev"}


def test_is_mailbox_outbound_eml_key():
    assert is_mailbox_outbound_eml_key(OUTBOUND_KEY)
    assert not is_mailbox_outbound_eml_key("bizs.dev/hiram/x.eml")
    assert not is_mailbox_outbound_eml_key("outbound/_system/verification/bizs.dev/x.eml")


def test_outbound_list_prefixes_for_mailbox():
    assert outbound_list_prefixes_for_mailbox("hiram", "bizs.dev") == [
        "outbound/bizs.dev/hiram/",
    ]


def test_mailbox_from_outbound_key():
    assert mailbox_from_outbound_key(OUTBOUND_KEY, supported_domains=SUPPORTED) == "hiram@bizs.dev"
    assert mailbox_from_outbound_key("outbound/_system/x.eml", supported_domains=SUPPORTED) is None


def test_outbound_key_matches_time_range():
    since = datetime(2026, 7, 1, tzinfo=UTC)
    until = datetime(2026, 7, 31, 23, 59, 59, tzinfo=UTC)
    assert outbound_key_matches_time_range(
        OUTBOUND_KEY,
        since=since,
        until=until,
        supported_domains=SUPPORTED,
    )
    assert not outbound_key_matches_time_range(
        OUTBOUND_KEY,
        since=datetime(2026, 8, 1, tzinfo=UTC),
        until=None,
        supported_domains=SUPPORTED,
    )
