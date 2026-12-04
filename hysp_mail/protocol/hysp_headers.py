"""Hysp-mail proprietary outbound/inbound marker headers (X-Hysp-*)."""

from __future__ import annotations

from email.message import Message

HYSP_MAIL_MARKER = "hysp-mail"

# User-configured inbound auto-forward (system outbound, not stored on thread).
HEADER_USER_FORWARD = "X-Hysp-User-Forward"
# Legacy name; still accepted on parse for EML already in object storage.
LEGACY_HEADER_USER_FORWARD = "X-Auto-Forward"

HEADER_RULE_REPLY = "X-Hysp-Rule-Reply"
HEADER_RULE_FORWARD = "X-Hysp-Rule-Forward"
HEADER_RULE_SENDTO = "X-Hysp-Rule-Sendto"


def eml_has_hysp_user_forward(msg: Message) -> bool:
    return bool(msg.get(HEADER_USER_FORWARD, "").strip() or msg.get(LEGACY_HEADER_USER_FORWARD, "").strip())


def eml_has_hysp_rule_outbound(msg: Message) -> bool:
    return bool(msg.get(HEADER_RULE_REPLY, "").strip() or msg.get(HEADER_RULE_FORWARD, "").strip() or msg.get(HEADER_RULE_SENDTO, "").strip())


def eml_is_hysp_loop_guard(msg: Message) -> bool:
    """True when message was already sent by hysp-mail (user forward or smart rule)."""
    return eml_has_hysp_user_forward(msg) or eml_has_hysp_rule_outbound(msg)
