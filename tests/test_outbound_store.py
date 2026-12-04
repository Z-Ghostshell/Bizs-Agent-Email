"""Tests for outbound object key layout and store."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

from hysp_mail.features.mailing.archive import (
    OUTBOUND_PREFIX,
    build_mailbox_outbound_object_key,
    build_system_outbound_object_key,
    is_inbound_eml_key,
    store_outbound_eml_best_effort,
)


def test_is_inbound_eml_key():
    assert is_inbound_eml_key("bizs.dev/hiram/2026-03-22/a/1/x.eml")
    assert not is_inbound_eml_key("outbound/bizs.dev/hiram/2026-03-22/a/1/x.eml")


def test_mailbox_outbound_key_format():
    when = datetime(2026, 7, 4, 15, 30, 0, tzinfo=UTC)
    with patch("hysp_mail.features.mailing.archive.random_suffix", return_value="a1b2c3d4"):
        key = build_mailbox_outbound_object_key(
            from_addr="hiram@bizs.dev",
            to="recipient@example.com",
            subject="Re: Project",
            occurred_at=when,
        )
    assert key.startswith(f"{OUTBOUND_PREFIX}bizs.dev/hiram/2026-07-04/")
    assert key.endswith("re-project-a1b2c3d4.eml")
    assert "recipient_at_example.com" in key


def test_system_verification_key_format():
    when = datetime(2026, 7, 4, 15, 30, 0, tzinfo=UTC)
    with patch("hysp_mail.features.mailing.archive.random_suffix", return_value="deadbeef"):
        key = build_system_outbound_object_key(
            kind="verification",
            domain="bizs.dev",
            to="f@ext.com",
            subject="Verify your mail forwarding [123456]",
            occurred_at=when,
        )
    assert key.startswith("outbound/_system/verification/bizs.dev/2026-07-04/")
    assert key.endswith(".eml")


def test_store_best_effort_returns_none_on_failure():
    with patch("hysp_mail.features.mailing.archive.store_outbound_eml", side_effect=RuntimeError("boom")):
        out = store_outbound_eml_best_effort(
            kind="mailbox",
            from_addr="u@bizs.dev",
            to="r@example.com",
            subject="S",
            text="t",
            html=None,
            cc=None,
            bcc=None,
            reply_to=None,
            headers=None,
            message_id="<x>",
            in_reply_to=None,
            references=None,
            occurred_at=datetime.now(UTC),
        )
    assert out is None


def test_store_best_effort_disabled():
    with patch("hysp_mail.config.settings.get_settings") as gs:
        gs.return_value.OUTBOUND_STORAGE_ENABLED = False
        out = store_outbound_eml_best_effort(
            kind="mailbox",
            from_addr="u@bizs.dev",
            to="r@example.com",
            subject="S",
            text="t",
            html=None,
            cc=None,
            bcc=None,
            reply_to=None,
            headers=None,
            message_id="<x>",
            in_reply_to=None,
            references=None,
            occurred_at=datetime.now(UTC),
        )
    assert out is None
