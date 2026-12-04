"""Pub/Sub subscriber for smart-rule evaluation jobs."""

from __future__ import annotations

from hysp_mail.processor.mq.channels import rule_eval_subscribe_config
from hysp_mail.processor.mq.rule_eval import handle_rule_eval_body
from hysp_mail.processor.mq.subscribe import run_subscriber


def start_rule_eval_subscriber(shutdown_event) -> None:
    run_subscriber(
        rule_eval_subscribe_config(),
        handle_rule_eval_body,
        shutdown_event,
        subscriber_name="rule-eval",
        idle_warning="Rule-eval MQ not configured; subscriber idle",
    )
