"""Tests for hysp proprietary email headers."""

from __future__ import annotations

import email
import email.policy

from hysp_mail.protocol.hysp_headers import (
    HEADER_USER_FORWARD,
    HYSP_MAIL_MARKER,
    LEGACY_HEADER_USER_FORWARD,
    eml_has_hysp_user_forward,
    eml_is_hysp_loop_guard,
)


def test_eml_has_hysp_user_forward_new_header() -> None:
    msg = email.message_from_string(
        f"From: a@b.com\n{HEADER_USER_FORWARD}: {HYSP_MAIL_MARKER}\n\n",
        policy=email.policy.default,
    )
    assert eml_has_hysp_user_forward(msg) is True


def test_eml_has_hysp_user_forward_legacy_header() -> None:
    msg = email.message_from_string(
        f"From: a@b.com\n{LEGACY_HEADER_USER_FORWARD}: {HYSP_MAIL_MARKER}\n\n",
        policy=email.policy.default,
    )
    assert eml_has_hysp_user_forward(msg) is True


def test_eml_is_hysp_loop_guard_rule_reply() -> None:
    msg = email.message_from_string(
        "From: a@b.com\nX-Hysp-Rule-Reply: hysp-mail\n\n",
        policy=email.policy.default,
    )
    assert eml_is_hysp_loop_guard(msg) is True
