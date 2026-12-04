"""Inbound from_address vs envelope_from resolution in processor ingestion."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.processor.ingestion import _process_inbound_message
from hysp_mail.utils.snowflake import generate_snowflake_id

ENVELOPE = "0100019e648f1744-e85e5748-5902-4401-8c63-17c76b7dce3c-000000@send.moe-team.com"
EML = b"""From: Example <support@moe-team.com>
To: user@moe-team.com
Subject: Your Example access token
Message-ID: <test-ingest-from@example.com>
Content-Type: text/plain; charset=utf-8

Thanks for your purchase.
"""


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _add_user(sess, email: str) -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name="Test",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def test_mime_from_wins_over_pubsub_envelope(db_session):
    _add_user(db_session, "user@moe-team.com")
    data = {
        "envelopeTo": "user@moe-team.com",
        "envelopeFrom": ENVELOPE,
        "objectKey": "moe-team.com/user/test.eml",
        "r2Bucket": "test-bucket",
        "rawSize": len(EML),
        "subject": "Your Example access token",
        "messageId": "<test-ingest-from@example.com>",
    }
    settings = MagicMock()
    settings.R2_INBOUND_BUCKET = "test-bucket"

    with (
        patch("hysp_mail.processor.ingestion.get_settings", return_value=settings),
        patch("hysp_mail.processor.ingestion.fetch_eml", return_value=EML),
    ):
        assert _process_inbound_message(data, db_session, skip_forward=True).mail_message_id is not None

    msg = db_session.query(MailMessage).one()
    assert msg.envelope_from == ENVELOPE
    assert "support@moe-team.com" in msg.from_address
    assert ENVELOPE not in msg.from_address


def test_envelope_fallback_when_eml_not_fetched(db_session):
    _add_user(db_session, "alice@bizs.dev")
    data = {
        "envelopeTo": "alice@bizs.dev",
        "envelopeFrom": "sender@example.com",
        "objectKey": "",
        "rawSize": 0,
        "subject": "Hi",
        "messageId": "<fallback@example.com>",
    }
    settings = MagicMock()
    settings.R2_INBOUND_BUCKET = "test-bucket"

    with patch("hysp_mail.processor.ingestion.get_settings", return_value=settings):
        assert _process_inbound_message(data, db_session, skip_forward=True).mail_message_id is not None

    msg = db_session.query(MailMessage).one()
    assert msg.from_address == "sender@example.com"
    assert msg.envelope_from == "sender@example.com"
