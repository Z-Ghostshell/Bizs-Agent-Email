"""GCP Pub/Sub publish/subscribe."""

from __future__ import annotations

import logging
import threading

from hysp_mail.processor.mq.types import MessageHandler

logger = logging.getLogger(__name__)


def publish_bytes_gcp(project: str, topic: str, payload: bytes, *, message_type: str) -> None:
    from google.cloud import pubsub_v1

    publisher = pubsub_v1.PublisherClient()
    topic_path = publisher.topic_path(project, topic)
    future = publisher.publish(topic_path, payload, type=message_type)
    future.result(timeout=30)


def run_subscriber_gcp(
    *,
    project: str,
    subscription: str,
    message_type: str,
    handler: MessageHandler,
    shutdown_event: threading.Event,
) -> None:
    from google.cloud import pubsub_v1

    subscriber = pubsub_v1.SubscriberClient()
    sub_path = subscriber.subscription_path(project, subscription)
    logger.info("Pub/Sub subscriber listening on %s", sub_path)

    def _callback(message: pubsub_v1.subscriber.message.Message) -> None:
        msg_type = message.attributes.get("type", "")
        if msg_type != message_type:
            message.ack()
            return
        try:
            ok = handler(message.data)
        except Exception:
            logger.exception("Handler failed for Pub/Sub message %s", message.message_id)
            message.nack()
            return
        if ok:
            message.ack()
        else:
            message.nack()

    streaming = subscriber.subscribe(sub_path, callback=_callback)
    try:
        shutdown_event.wait()
    finally:
        streaming.cancel()
        streaming.result(timeout=30)
        subscriber.close()
