"""Outbox delivery never acknowledges uncertain or unauthenticated responses."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.config.settings import Settings
from hysp_mail.database.connection import Base
from hysp_mail.database.models.managed_operations import ManagedMailOutbox
from hysp_mail.features.managed_mail.outbox import record_fact
from hysp_mail.features.managed_mail.publish_events import _SIGNING_DOMAIN, publish_once

KEY = "a-dedicated-mail-event-delivery-key-for-tests"


@pytest.fixture
def publication(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr("hysp_mail.features.managed_mail.publish_events.get_db_session", lambda: maker())
    with maker() as db:
        record_fact(db, kind="resource.epoch_opened", resource_id=123, epoch_id=456, operation_id="op1", details={"resource_revision": 1})
        db.commit()
    settings = Settings(
        MANAGED_MAIL_EVENT_MARKETPLACE_ORIGIN="https://marketplace.example.test",
        MANAGED_MAIL_EVENT_HMAC_KEY=KEY,
        ENVIRONMENT="test",
    )
    try:
        yield settings, maker
    finally:
        engine.dispose()


def _response(request, status=200, body=b'{"status":"received"}'):
    expected = hmac.new(KEY.encode(), _SIGNING_DOMAIN + request.content, hashlib.sha256).hexdigest()
    assert request.headers["X-Mail-Event-Signature"] == expected
    assert request.url == "https://marketplace.example.test/internal/managed-mail/events"
    payload = json.loads(request.content)
    assert payload["event_type"] == "resource.epoch_opened" and payload["operation_id"] == "op1"
    return httpx.Response(status, content=body)


def test_publishes_after_claim_commit_and_deduplicates_receiver_reply(publication):
    settings, maker = publication

    def handle(request):
        with maker() as db:
            row = db.scalar(select(ManagedMailOutbox))
            assert row.attempt == 1 and row.claim_token is not None and row.published_at is None
        return _response(request, body=b'{"status":"already_received"}')

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = publish_once(settings, client=client)
        assert (result.claimed, result.published, result.pending) == (1, 1, 0)
        assert publish_once(settings, client=client).claimed == 0
    with maker() as db:
        row = db.scalar(select(ManagedMailOutbox))
        assert row.published_at is not None and row.claim_token is None


@pytest.mark.parametrize("status,body", [(409, b"{}"), (500, b"{}"), (200, b"not-json"), (200, b'{"status":"unexpected"}')])
def test_non_acknowledged_delivery_remains_pending(publication, status, body):
    settings, maker = publication
    with httpx.Client(transport=httpx.MockTransport(lambda request: _response(request, status, body))) as client:
        result = publish_once(settings, client=client)
    assert (result.claimed, result.published, result.pending) == (1, 0, 1)
    with maker() as db:
        row = db.scalar(select(ManagedMailOutbox))
        assert row.published_at is None and row.claim_token is not None
        row.claim_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    with httpx.Client(transport=httpx.MockTransport(_response)) as client:
        assert publish_once(settings, client=client).published == 1
    with maker() as db:
        assert db.scalar(select(ManagedMailOutbox)).attempt == 2


def test_publisher_rejects_missing_or_insecure_destination_before_claim(publication):
    settings, maker = publication
    for origin in ("http://example.test", "https://example.test/other", "https://user@example.test", ""):
        with pytest.raises(ValueError):
            publish_once(settings.model_copy(update={"MANAGED_MAIL_EVENT_MARKETPLACE_ORIGIN": origin}))
    with pytest.raises(ValueError):
        publish_once(settings.model_copy(update={"MANAGED_MAIL_EVENT_HMAC_KEY": ""}))
    with maker() as db:
        assert db.scalar(select(ManagedMailOutbox)).attempt == 0
