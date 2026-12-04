"""Publish rule-evaluation jobs after inbound ingestion."""

from __future__ import annotations

import logging
from typing import Literal

from hysp_mail.processor.mq.channels import is_publish_configured, rule_eval_publish_config
from hysp_mail.processor.mq.publish import publish_bytes
from hysp_mail.processor.mq.rule_eval import build_rule_eval_payload

logger = logging.getLogger(__name__)


def publish_rule_eval(
    *,
    mail_message_id: int,
    kind: Literal["personal", "group"],
    user_id: int | None,
    group_id: int | None,
) -> None:
    """Best-effort publish; logs errors without raising."""
    config = rule_eval_publish_config()
    if not is_publish_configured(config):
        logger.debug("Rule-eval MQ not configured; skip publish for message %s", mail_message_id)
        return

    payload = build_rule_eval_payload(
        mail_message_id=mail_message_id,
        kind=kind,
        user_id=user_id,
        group_id=group_id,
    )
    try:
        publish_bytes(config, payload)
        logger.info("Published rule-eval for mail_message_id=%s", mail_message_id)
    except Exception:
        logger.exception("Failed to publish rule-eval for mail_message_id=%s", mail_message_id)
