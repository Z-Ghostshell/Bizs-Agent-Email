"""Tests for R2 backfill key → envelope_to parsing."""

from __future__ import annotations

from datetime import UTC, datetime

from hysp_mail.features.maintenance.jobs.r2_keys import (
    envelope_to_from_r2_key,
    key_matches_time_range,
    r2_list_prefixes_for_mailbox,
    stored_at_ms_from_r2_key,
)
from hysp_mail.protocol.addressing import mailbox_local_part_and_domain

SUPPORTED = {"bizs.dev", "hysp.org", "moe-team.com"}


def test_domain_prefixed_key() -> None:
    key = "bizs.dev/support/2026-03-22/sender/123/test.eml"
    assert envelope_to_from_r2_key(key, supported_domains=SUPPORTED) == "support@bizs.dev"


def test_handle_first_key_rejected() -> None:
    assert envelope_to_from_r2_key("support/2026-03-22/sender/123/test.eml", supported_domains=SUPPORTED) is None


def test_non_eml_returns_none() -> None:
    assert envelope_to_from_r2_key("bizs.dev/support/foo.txt", supported_domains=SUPPORTED) is None


def test_mailbox_local_part_and_domain() -> None:
    assert mailbox_local_part_and_domain("Hiram@bizs.dev") == ("hiram", "bizs.dev")


def test_r2_list_prefixes_for_mailbox() -> None:
    prefixes = r2_list_prefixes_for_mailbox("hiram", "bizs.dev")
    assert prefixes == ["bizs.dev/hiram/"]


def test_r2_list_prefixes_extra_domain() -> None:
    prefixes = r2_list_prefixes_for_mailbox("alice", "hysp.org")
    assert prefixes == ["hysp.org/alice/"]


def test_stored_at_ms_from_r2_key() -> None:
    key = "bizs.dev/support/2026-03-22/sender/1774180800000/test.eml"
    assert stored_at_ms_from_r2_key(key, supported_domains=SUPPORTED) == 1774180800000


def test_key_matches_time_range_by_ms() -> None:
    key = "bizs.dev/support/2026-03-22/sender/1774180800000/test.eml"
    since = datetime(2026, 3, 22, 0, 0, tzinfo=UTC)
    until = datetime(2026, 3, 23, 0, 0, tzinfo=UTC)
    assert key_matches_time_range(
        key,
        since=since,
        until=until,
        supported_domains=SUPPORTED,
    )
    assert not key_matches_time_range(
        key,
        since=datetime(2026, 4, 1, tzinfo=UTC),
        until=None,
        supported_domains=SUPPORTED,
    )
