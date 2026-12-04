"""Backend-agnostic subscribe loop."""

from __future__ import annotations

import logging
import threading

from hysp_mail.processor.mq import azure, gcp
from hysp_mail.processor.mq.channels import is_subscribe_configured, mq_backend
from hysp_mail.processor.mq.types import MessageHandler, SubscribeConfig

logger = logging.getLogger(__name__)


def subscriber_poll_required(config: SubscribeConfig) -> bool:
    """Azure long-poll subscribers need receive-loop heartbeats; GCP streaming does not."""
    return mq_backend() == "azure_servicebus" and is_subscribe_configured(config)


def run_subscriber(
    config: SubscribeConfig,
    handler: MessageHandler,
    shutdown_event: threading.Event,
    *,
    subscriber_name: str,
    idle_warning: str = "MQ subscriber not configured; idle",
) -> None:
    """Run subscriber until shutdown_event is set."""
    if not is_subscribe_configured(config):
        logger.warning(idle_warning)
        shutdown_event.wait()
        return

    if mq_backend() == "azure_servicebus":
        azure.run_subscriber_azure(
            topic_name=config.azure_topic,
            subscription_name=config.azure_subscription,
            message_type=config.message_type,
            handler=handler,
            shutdown_event=shutdown_event,
            lock_renewal_seconds=config.lock_renewal_seconds,
            subscriber_name=subscriber_name,
        )
        return

    gcp.run_subscriber_gcp(
        project=config.pubsub_project,
        subscription=config.pubsub_subscription,
        message_type=config.message_type,
        handler=handler,
        shutdown_event=shutdown_event,
    )
