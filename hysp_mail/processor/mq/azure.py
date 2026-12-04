"""Azure Service Bus publish/subscribe."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from hysp_mail.config.settings import get_settings
from hysp_mail.processor.health import processor_health

logger = logging.getLogger(__name__)

_RECONNECT_BACKOFF_INITIAL_S = 1.0
_RECONNECT_BACKOFF_MAX_S = 60.0


def _connection_string() -> str:
    conn = (get_settings().AZURE_SERVICEBUS_CONNECTION_STRING or "").strip()
    if not conn:
        raise RuntimeError("AZURE_SERVICEBUS_CONNECTION_STRING is not configured")
    return conn


def _reconnect_errors() -> tuple[type[BaseException], ...]:
    from azure.servicebus.exceptions import ServiceBusConnectionError

    errors: list[type[BaseException]] = [ServiceBusConnectionError, ConnectionError, OSError]
    try:
        from azure.servicebus._pyamqp.error import AMQPConnectionError, AMQPLinkError

        errors.extend([AMQPConnectionError, AMQPLinkError])
    except ImportError:
        pass
    return tuple(errors)


def _message_body_bytes(body: object) -> bytes:
    """Normalize ServiceBusReceivedMessage.body to bytes (SDK may return a chunk generator)."""
    if isinstance(body, bytes):
        return body
    if isinstance(body, bytearray):
        return bytes(body)
    if isinstance(body, str):
        return body.encode("utf-8")
    return b"".join(body)  # type: ignore[arg-type]


def _message_type(props: dict[Any, Any] | None, expected: str) -> str:
    if not props:
        return ""
    raw = props.get("type") or props.get(b"type")
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw)


def publish_bytes_azure(topic_name: str, payload: bytes, *, message_type: str) -> None:
    from azure.servicebus import ServiceBusClient, ServiceBusMessage

    props: dict[str, str] = {"type": message_type}

    with ServiceBusClient.from_connection_string(_connection_string()) as client:
        sender = client.get_topic_sender(topic_name=topic_name)
        with sender:
            sender.send_messages(ServiceBusMessage(payload, application_properties=props))


def _run_subscriber_azure_session(
    *,
    topic_name: str,
    subscription_name: str,
    message_type: str,
    handler: Callable[[bytes], bool],
    shutdown_event: threading.Event,
    lock_renewal_seconds: int | None,
    subscriber_name: str,
) -> None:
    from azure.servicebus import AutoLockRenewer, ServiceBusClient

    with ServiceBusClient.from_connection_string(_connection_string()) as client:
        receiver = client.get_subscription_receiver(
            topic_name=topic_name,
            subscription_name=subscription_name,
            max_wait_time=5,
        )
        renewer = AutoLockRenewer() if lock_renewal_seconds else None
        try:
            with receiver:
                while not shutdown_event.is_set():
                    processor_health.touch_poll(subscriber_name)
                    messages = receiver.receive_messages(max_message_count=1, max_wait_time=5)
                    if not messages:
                        continue
                    for msg in messages:
                        if shutdown_event.is_set():
                            receiver.abandon_message(msg)
                            break
                        props = msg.application_properties
                        if _message_type(props, message_type) != message_type:
                            receiver.complete_message(msg)
                            continue
                        if renewer and lock_renewal_seconds:
                            renewer.register(receiver, msg, max_lock_renewal_duration=lock_renewal_seconds)
                        try:
                            ok = handler(_message_body_bytes(msg.body))
                        except Exception:
                            logger.exception("Handler failed for Service Bus message")
                            receiver.abandon_message(msg)
                            continue
                        if ok:
                            receiver.complete_message(msg)
                        else:
                            receiver.abandon_message(msg)
        finally:
            if renewer:
                renewer.close()


def run_subscriber_azure(
    *,
    topic_name: str,
    subscription_name: str,
    message_type: str,
    handler: Callable[[bytes], bool],
    shutdown_event: threading.Event,
    lock_renewal_seconds: int | None = None,
    subscriber_name: str = "azure",
) -> None:
    """Receive messages until shutdown. Handler returns True to complete, False to abandon."""
    path = f"{topic_name}/{subscription_name}"
    logger.info("Azure Service Bus subscriber listening on %s", path)

    reconnect_errors = _reconnect_errors()
    backoff = _RECONNECT_BACKOFF_INITIAL_S

    while not shutdown_event.is_set():
        try:
            _run_subscriber_azure_session(
                topic_name=topic_name,
                subscription_name=subscription_name,
                message_type=message_type,
                handler=handler,
                shutdown_event=shutdown_event,
                lock_renewal_seconds=lock_renewal_seconds,
                subscriber_name=subscriber_name,
            )
            break
        except reconnect_errors as exc:
            if shutdown_event.is_set():
                break
            logger.warning(
                "Service Bus disconnected on %s (%s); reconnecting in %.0fs",
                path,
                exc,
                backoff,
            )
            shutdown_event.wait(backoff)
            backoff = min(backoff * 2, _RECONNECT_BACKOFF_MAX_S)

    logger.info("Azure Service Bus subscriber stopped for %s", path)
