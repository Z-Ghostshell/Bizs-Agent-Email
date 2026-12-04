"""Tests for MQ publish backend dispatch."""

from __future__ import annotations

from unittest.mock import patch

from hysp_mail.processor.mq.publish import publish_bytes
from hysp_mail.processor.mq.types import PublishConfig


@patch("hysp_mail.processor.mq.publish.gcp.publish_bytes_gcp")
@patch("hysp_mail.processor.mq.publish.mq_backend", return_value="gcp_pubsub")
def test_publish_bytes_dispatches_gcp(mock_backend, mock_gcp):
    cfg = PublishConfig(
        message_type="hysp_mail_rule_eval",
        pubsub_project="proj",
        pubsub_topic="topic",
    )
    publish_bytes(cfg, b"{}")
    mock_gcp.assert_called_once_with("proj", "topic", b"{}", message_type="hysp_mail_rule_eval")


@patch("hysp_mail.processor.mq.publish.azure.publish_bytes_azure")
@patch("hysp_mail.processor.mq.publish.is_publish_configured", return_value=True)
@patch("hysp_mail.processor.mq.publish.mq_backend", return_value="azure_servicebus")
def test_publish_bytes_dispatches_azure(mock_backend, mock_configured, mock_azure):
    cfg = PublishConfig(
        message_type="hysp_mail_rule_eval",
        azure_topic="rule-eval",
    )
    publish_bytes(cfg, b"{}")
    mock_azure.assert_called_once_with("rule-eval", b"{}", message_type="hysp_mail_rule_eval")


@patch("hysp_mail.processor.mq.publish.gcp.publish_bytes_gcp")
@patch("hysp_mail.processor.mq.publish.mq_backend", return_value="gcp_pubsub")
def test_publish_bytes_skips_unconfigured(mock_backend, mock_gcp):
    cfg = PublishConfig(message_type="hysp_mail_rule_eval")
    publish_bytes(cfg, b"{}")
    mock_gcp.assert_not_called()
