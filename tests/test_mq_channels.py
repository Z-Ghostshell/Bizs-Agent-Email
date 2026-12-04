"""Tests for processor/mq channel config resolution."""

from __future__ import annotations

from hysp_mail.config.settings import Settings
from hysp_mail.processor.mq.channels import (
    inbound_subscribe_config,
    is_publish_configured,
    is_subscribe_configured,
    mq_backend,
    rule_eval_publish_config,
    rule_eval_subscribe_config,
)


def _gcp_settings() -> Settings:
    return Settings(
        HYSP_MAIL_MQ_BACKEND="gcp_pubsub",
        HYSP_MAIL_PUBSUB_PROJECT="proj",
        HYSP_MAIL_PUBSUB_SUBSCRIPTION="in-sub",
        HYSP_MAIL_PUBSUB_MESSAGE_TYPE="bizs_inbound_mail",
        HYSP_MAIL_RULE_EVAL_TOPIC="rule-topic",
        HYSP_MAIL_RULE_EVAL_SUBSCRIPTION="rule-sub",
        HYSP_MAIL_RULE_EVAL_MESSAGE_TYPE="hysp_mail_rule_eval",
    )


def _azure_settings() -> Settings:
    return Settings(
        HYSP_MAIL_MQ_BACKEND="azure_servicebus",
        HYSP_MAIL_PUBSUB_MESSAGE_TYPE="bizs_inbound_mail",
        HYSP_MAIL_RULE_EVAL_MESSAGE_TYPE="hysp_mail_rule_eval",
        AZURE_SB_INBOUND_TOPIC="inbound-events",
        AZURE_SB_INBOUND_SUBSCRIPTION="inbound-events-sub",
        AZURE_SB_RULE_EVAL_TOPIC="rule-eval",
        AZURE_SB_RULE_EVAL_SUBSCRIPTION="rule-eval-sub",
    )


def test_mq_backend_gcp():
    assert mq_backend(_gcp_settings()) == "gcp_pubsub"


def test_mq_backend_azure():
    assert mq_backend(_azure_settings()) == "azure_servicebus"


def test_inbound_subscribe_config_gcp():
    cfg = inbound_subscribe_config(_gcp_settings())
    assert cfg.message_type == "bizs_inbound_mail"
    assert cfg.pubsub_project == "proj"
    assert cfg.pubsub_subscription == "in-sub"
    assert is_subscribe_configured(cfg, _gcp_settings())


def test_inbound_subscribe_config_azure():
    cfg = inbound_subscribe_config(_azure_settings())
    assert cfg.azure_topic == "inbound-events"
    assert cfg.azure_subscription == "inbound-events-sub"
    assert is_subscribe_configured(cfg, _azure_settings())


def test_rule_eval_publish_config_gcp():
    cfg = rule_eval_publish_config(_gcp_settings())
    assert cfg.pubsub_topic == "rule-topic"
    assert cfg.message_type == "hysp_mail_rule_eval"
    assert is_publish_configured(cfg, _gcp_settings())


def test_rule_eval_publish_config_azure():
    cfg = rule_eval_publish_config(_azure_settings())
    assert cfg.azure_topic == "rule-eval"
    assert is_publish_configured(cfg, _azure_settings())


def test_rule_eval_subscribe_config_lock_renewal():
    cfg = rule_eval_subscribe_config(_gcp_settings())
    assert cfg.lock_renewal_seconds == 600
    assert is_subscribe_configured(cfg, _gcp_settings())


def test_unconfigured_publish_gcp():
    s = Settings(HYSP_MAIL_MQ_BACKEND="gcp_pubsub")
    cfg = rule_eval_publish_config(s)
    assert not is_publish_configured(cfg, s)
