"""Tests for Azure Service Bus subscriber reconnect behavior."""

from __future__ import annotations

import threading
from unittest.mock import MagicMock, patch

import pytest
from azure.servicebus.exceptions import ServiceBusConnectionError

from hysp_mail.processor.mq import azure


def _connection_error(message: str) -> ServiceBusConnectionError:
    return ServiceBusConnectionError(message=message)


@pytest.fixture
def shutdown_event():
    return threading.Event()


@patch("hysp_mail.processor.mq.azure.processor_health")
@patch("hysp_mail.processor.mq.azure._connection_string", return_value="Endpoint=sb://test/")
@patch("azure.servicebus.ServiceBusClient")
def test_reconnects_after_connection_error(mock_client_cls, _mock_conn, mock_health, shutdown_event):
    receive_calls = {"count": 0}

    mock_receiver = MagicMock()

    def receive_messages(**_kwargs):
        receive_calls["count"] += 1
        if receive_calls["count"] == 1:
            raise _connection_error("Link detached unexpectedly.")
        shutdown_event.set()
        return []

    mock_receiver.receive_messages.side_effect = receive_messages
    mock_receiver.__enter__ = MagicMock(return_value=mock_receiver)
    mock_receiver.__exit__ = MagicMock(return_value=False)

    mock_client = MagicMock()
    mock_client.get_subscription_receiver.return_value = mock_receiver
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client_cls.from_connection_string.return_value = mock_client

    handler = MagicMock(return_value=True)

    with patch.object(shutdown_event, "wait", return_value=False) as mock_wait:
        azure.run_subscriber_azure(
            topic_name="inbound-events",
            subscription_name="inbound-events-sub",
            message_type="bizs_inbound_mail",
            handler=handler,
            shutdown_event=shutdown_event,
            subscriber_name="inbound",
        )

    assert receive_calls["count"] == 2
    assert mock_client_cls.from_connection_string.call_count == 2
    mock_wait.assert_called_once_with(azure._RECONNECT_BACKOFF_INITIAL_S)


@patch("hysp_mail.processor.mq.azure.processor_health")
@patch("hysp_mail.processor.mq.azure._connection_string", return_value="Endpoint=sb://test/")
@patch("azure.servicebus.ServiceBusClient")
def test_shutdown_during_backoff_exits_without_extra_reconnect(mock_client_cls, _mock_conn, mock_health, shutdown_event):
    mock_receiver = MagicMock()
    mock_receiver.receive_messages.side_effect = _connection_error("Connection was already closed.")
    mock_receiver.__enter__ = MagicMock(return_value=mock_receiver)
    mock_receiver.__exit__ = MagicMock(return_value=False)

    mock_client = MagicMock()
    mock_client.get_subscription_receiver.return_value = mock_receiver
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client_cls.from_connection_string.return_value = mock_client

    def wait_and_shutdown(timeout: float | None = None) -> bool:
        shutdown_event.set()
        return True

    with patch.object(shutdown_event, "wait", side_effect=wait_and_shutdown):
        azure.run_subscriber_azure(
            topic_name="inbound-events",
            subscription_name="inbound-events-sub",
            message_type="bizs_inbound_mail",
            handler=MagicMock(return_value=True),
            shutdown_event=shutdown_event,
            subscriber_name="inbound",
        )

    assert mock_client_cls.from_connection_string.call_count == 1


@patch("hysp_mail.processor.mq.azure.processor_health")
@patch("hysp_mail.processor.mq.azure._connection_string", return_value="Endpoint=sb://test/")
@patch("azure.servicebus.ServiceBusClient")
def test_touch_poll_on_each_receive_iteration(mock_client_cls, _mock_conn, mock_health, shutdown_event):
    poll_count = {"n": 0}

    def touch(name: str) -> None:
        poll_count["n"] += 1
        if poll_count["n"] >= 2:
            shutdown_event.set()

    mock_health.touch_poll.side_effect = touch

    mock_receiver = MagicMock()
    mock_receiver.receive_messages.return_value = []
    mock_receiver.__enter__ = MagicMock(return_value=mock_receiver)
    mock_receiver.__exit__ = MagicMock(return_value=False)

    mock_client = MagicMock()
    mock_client.get_subscription_receiver.return_value = mock_receiver
    mock_client.__enter__ = MagicMock(return_value=mock_client)
    mock_client.__exit__ = MagicMock(return_value=False)
    mock_client_cls.from_connection_string.return_value = mock_client

    azure.run_subscriber_azure(
        topic_name="inbound-events",
        subscription_name="inbound-events-sub",
        message_type="bizs_inbound_mail",
        handler=MagicMock(return_value=True),
        shutdown_event=shutdown_event,
        subscriber_name="inbound",
    )

    assert poll_count["n"] >= 2
    mock_health.touch_poll.assert_any_call("inbound")
