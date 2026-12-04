"""Tests for provision-key system send."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base, get_db
from hysp_mail.features.mailing.send import DeliverAndArchiveResult


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("EXT_PROVISION_API_KEY", "test-provision-key")
    monkeypatch.setenv("MAIL_FROM", "Bizs Agent Email <noreply@example.com>")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    def override_get_db():
        try:
            yield session
        finally:
            pass

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    session.close()
    get_settings.cache_clear()


def test_system_send_requires_provision_key(client: TestClient):
    resp = client.post(
        "/api/v1/ext/system/send",
        json={"to": "user@example.com", "subject": "Hi", "text_body": "body"},
    )
    assert resp.status_code == 401


@patch("hysp_mail.routers.ext_system.deliver_and_archive")
def test_system_send_ok(mock_deliver, client: TestClient):
    mock_deliver.return_value = DeliverAndArchiveResult(
        send=MagicMock(resend_id="re_1", message_id="<m@test>"),
        storage=None,
        occurred_at=MagicMock(),
    )
    resp = client.post(
        "/api/v1/ext/system/send",
        headers={"X-Api-Key": "test-provision-key"},
        json={
            "to": "jane.doe@example.com",
            "subject": "Sample RFP",
            "text_body": "Arrival 2027-01-01 Departure 2027-01-03 Peak rooms 40",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["ok"] is True
    assert data["from_addr"] == "Bizs Agent Email <noreply@example.com>"
    assert data["resend_id"] == "re_1"
    email = mock_deliver.call_args.args[0]
    assert email.to == "jane.doe@example.com"
    assert email.from_addr == "Bizs Agent Email <noreply@example.com>"
    assert mock_deliver.call_args.kwargs["archive_kind"] == "demo"
