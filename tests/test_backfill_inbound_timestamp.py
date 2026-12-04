"""Inbound EML backfill uses storedAtMs from the R2 object key."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.maintenance.jobs.inbound_backfill import execute_backfill_keys
from hysp_mail.protocol.parse import ParsedEmail
from hysp_mail.utils.snowflake import generate_snowflake_id

INBOUND_KEY = "bizs.dev/hiram/2026-07-04/sender_at_example.com/1783181788280/receive-say-hello.eml"
KEY_MS = 1783181788280
EXPECTED_AT = datetime.fromtimestamp(KEY_MS / 1000.0, tz=UTC)


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    sess = Session()
    yield sess
    sess.close()


def _user(sess) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="hiram@bizs.dev",
        name="Hiram",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    return u


@patch("hysp_mail.processor.ingestion._try_forward")
@patch("hysp_mail.processor.ingestion.fetch_eml")
@patch("hysp_mail.processor.ingestion.parse_eml")
def test_inbound_backfill_occurred_at_from_r2_key_ms(
    mock_parse,
    mock_fetch,
    mock_try_forward,
    db_session,
):
    _user(db_session)
    mock_fetch.return_value = b"raw"
    mock_parse.return_value = ParsedEmail(
        text_body="summary",
        is_auto_forwarded=True,
        message_id_header="<backfill-inbound@test>",
    )

    result = execute_backfill_keys(db_session, [INBOUND_KEY], "bucket", overwrite=False)
    assert result["inbound_ingested"] == 1

    msg = db_session.query(MailMessage).one()
    assert msg.direction == "inbound"
    occurred = msg.occurred_at.replace(tzinfo=UTC) if msg.occurred_at.tzinfo is None else msg.occurred_at
    assert occurred == EXPECTED_AT
    assert msg.r2_object_key == INBOUND_KEY

    thread = db_session.query(EmailThread).filter(EmailThread.id == msg.thread_id).one()
    last_at = thread.last_activity_at.replace(tzinfo=UTC) if thread.last_activity_at.tzinfo is None else thread.last_activity_at
    assert last_at == EXPECTED_AT
