"""Resolve MQ channel configs from settings."""

from __future__ import annotations

from hysp_mail.config.settings import Settings, get_settings
from hysp_mail.processor.mq.types import PublishConfig, SubscribeConfig


def mq_backend(settings: Settings | None = None) -> str:
    s = settings or get_settings()
    return s.HYSP_MAIL_MQ_BACKEND.strip().lower()


def is_publish_configured(config: PublishConfig, settings: Settings | None = None) -> bool:
    if not config.message_type:
        return False
    if mq_backend(settings) == "azure_servicebus":
        return bool(config.azure_topic)
    return bool(config.pubsub_project and config.pubsub_topic)


def is_subscribe_configured(config: SubscribeConfig, settings: Settings | None = None) -> bool:
    if not config.message_type:
        return False
    if mq_backend(settings) == "azure_servicebus":
        return bool(config.azure_topic and config.azure_subscription)
    return bool(config.pubsub_project and config.pubsub_subscription)


def inbound_subscribe_config(settings: Settings | None = None) -> SubscribeConfig:
    s = settings or get_settings()
    return SubscribeConfig(
        message_type=(s.HYSP_MAIL_PUBSUB_MESSAGE_TYPE or "").strip(),
        pubsub_project=(s.HYSP_MAIL_PUBSUB_PROJECT or "").strip(),
        pubsub_subscription=(s.HYSP_MAIL_PUBSUB_SUBSCRIPTION or "").strip(),
        azure_topic=(s.AZURE_SB_INBOUND_TOPIC or "").strip(),
        azure_subscription=(s.AZURE_SB_INBOUND_SUBSCRIPTION or "").strip(),
    )


def rule_eval_publish_config(settings: Settings | None = None) -> PublishConfig:
    s = settings or get_settings()
    return PublishConfig(
        message_type=(s.HYSP_MAIL_RULE_EVAL_MESSAGE_TYPE or "").strip(),
        pubsub_project=(s.HYSP_MAIL_PUBSUB_PROJECT or "").strip(),
        pubsub_topic=(s.HYSP_MAIL_RULE_EVAL_TOPIC or "").strip(),
        azure_topic=(s.AZURE_SB_RULE_EVAL_TOPIC or "").strip(),
    )


def rule_eval_subscribe_config(settings: Settings | None = None) -> SubscribeConfig:
    s = settings or get_settings()
    return SubscribeConfig(
        message_type=(s.HYSP_MAIL_RULE_EVAL_MESSAGE_TYPE or "").strip(),
        pubsub_project=(s.HYSP_MAIL_PUBSUB_PROJECT or "").strip(),
        pubsub_subscription=(s.HYSP_MAIL_RULE_EVAL_SUBSCRIPTION or "").strip(),
        azure_topic=(s.AZURE_SB_RULE_EVAL_TOPIC or "").strip(),
        azure_subscription=(s.AZURE_SB_RULE_EVAL_SUBSCRIPTION or "").strip(),
        lock_renewal_seconds=600,
    )
