"""Backend-agnostic publish."""

from __future__ import annotations

from hysp_mail.processor.mq import azure, gcp
from hysp_mail.processor.mq.channels import is_publish_configured, mq_backend
from hysp_mail.processor.mq.types import PublishConfig


def publish_bytes(config: PublishConfig, payload: bytes) -> None:
    """Publish raw bytes to the configured topic."""
    if not is_publish_configured(config):
        return
    if mq_backend() == "azure_servicebus":
        azure.publish_bytes_azure(config.azure_topic, payload, message_type=config.message_type)
        return
    gcp.publish_bytes_gcp(
        config.pubsub_project,
        config.pubsub_topic,
        payload,
        message_type=config.message_type,
    )
