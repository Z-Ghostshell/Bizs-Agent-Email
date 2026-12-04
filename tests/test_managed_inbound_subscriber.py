"""Terminal managed notification failures are acknowledged without content-bearing logs."""

from __future__ import annotations

import json
import threading
from unittest.mock import MagicMock, patch

import pytest

from hysp_mail.features.managed_mail.ingest import ManagedInboundUnverifiable
from hysp_mail.processor import ingestion
from hysp_mail.processor.mq import azure, gcp


def _handler() -> object:
    with patch("hysp_mail.processor.mq.subscribe.run_subscriber") as run:
        ingestion.start_email_subscriber(threading.Event())
    return run.call_args.args[1]


@pytest.mark.parametrize("body", [b"not-json", b"\xff", b"null", b"[]", b'"string"'])
def test_malformed_notification_is_terminal(body, caplog):
    handler = _handler()
    with patch.object(ingestion, "_process_inbound_message") as ingest:
        assert handler(body) is True
    ingest.assert_not_called()
    assert "not-json" not in caplog.text and "string" not in caplog.text


def test_permanent_managed_boundary_failure_is_terminal_and_redacted(caplog):
    handler = _handler()
    notification = {
        "envelopeTo": "private@bizs.app",
        "objectKey": "managed/1/2/inbound/3.eml",
        "receipt_id": "3",
        "signed_claim": "sensitive-claim",
    }
    with patch.object(ingestion, "_process_inbound_message", side_effect=ManagedInboundUnverifiable("secret-object-key")):
        assert handler(json.dumps(notification).encode()) is True
    assert "verification; discarded" in caplog.text
    for private in ("private@bizs.app", "secret-object-key", "sensitive-claim", "managed/1/2"):
        assert private not in caplog.text


def test_transient_managed_failure_remains_retryable_and_redacted(caplog):
    handler = _handler()
    notification = {"envelopeTo": "private@bizs.app", "objectKey": "managed/1/2/inbound/3.eml", "receipt_id": "3"}
    with patch.object(ingestion, "_process_inbound_message", side_effect=OSError("secret-storage-account")):
        assert handler(json.dumps(notification).encode()) is False
    assert "receipt remains available" in caplog.text
    assert "secret-storage-account" not in caplog.text
    assert "private@bizs.app" not in caplog.text


@pytest.mark.parametrize("terminal", [True, False])
def test_gcp_settles_managed_notification_according_to_verification_result(monkeypatch, terminal):
    event = threading.Event()
    message = MagicMock()
    message.attributes = {"type": "bizs_inbound_mail"}
    message.data = b"notification"
    subscribe = MagicMock()

    def callback(_path, callback):
        callback(message)
        event.set()
        return MagicMock()

    subscribe.side_effect = callback
    client = MagicMock()
    client.subscribe = subscribe
    monkeypatch.setattr("google.cloud.pubsub_v1.SubscriberClient", lambda: client)
    gcp.run_subscriber_gcp(
        project="test",
        subscription="inbound",
        message_type="bizs_inbound_mail",
        handler=lambda _body: terminal,
        shutdown_event=event,
    )
    if terminal:
        message.ack.assert_called_once_with()
        message.nack.assert_not_called()
    else:
        message.nack.assert_called_once_with()
        message.ack.assert_not_called()


@pytest.mark.parametrize("terminal", [True, False])
def test_azure_settles_managed_notification_according_to_verification_result(monkeypatch, terminal):
    event = threading.Event()
    message = MagicMock()
    message.application_properties = {"type": "bizs_inbound_mail"}
    message.body = b"notification"
    receiver = MagicMock()
    receiver.receive_messages.return_value = [message]
    receiver.__enter__.return_value = receiver
    receiver.complete_message.side_effect = lambda _message: event.set()
    receiver.abandon_message.side_effect = lambda _message: event.set()
    client = MagicMock()
    client.__enter__.return_value = client
    client.get_subscription_receiver.return_value = receiver
    monkeypatch.setattr("azure.servicebus.ServiceBusClient.from_connection_string", lambda _conn: client)
    monkeypatch.setattr(azure, "_connection_string", lambda: "Endpoint=sb://local/")
    azure.run_subscriber_azure(
        topic_name="inbound",
        subscription_name="mail",
        message_type="bizs_inbound_mail",
        handler=lambda _body: terminal,
        shutdown_event=event,
        lock_renewal_seconds=None,
        subscriber_name="inbound",
    )
    if terminal:
        receiver.complete_message.assert_called_once_with(message)
        receiver.abandon_message.assert_not_called()
    else:
        receiver.abandon_message.assert_called_once_with(message)
        receiver.complete_message.assert_not_called()
