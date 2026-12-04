"""Tests for ingestion loop guard (skip user forward + rule-eval publish)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.user import User
from hysp_mail.processor.ingestion import _process_inbound_message
from hysp_mail.protocol.parse import ParsedEmail
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _user(sess) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="loop@bizs.dev",
        name="Loop",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
    )
    sess.add(u)
    sess.commit()
    return u


@patch("hysp_mail.processor.ingestion._try_forward")
@patch("hysp_mail.processor.ingestion.fetch_eml")
@patch("hysp_mail.processor.ingestion.parse_eml")
def test_auto_forwarded_skips_user_forward_and_rule_eval_flag(
    mock_parse,
    mock_fetch,
    mock_try_forward,
    db_session,
):
    _user(db_session)
    mock_fetch.return_value = b"raw"
    mock_parse.return_value = ParsedEmail(
        text_body="hi",
        is_auto_forwarded=True,
        message_id_header="<loop@test>",
    )

    result = _process_inbound_message(
        {
            "envelopeTo": "loop@bizs.dev",
            "envelopeFrom": "ext@example.com",
            "subject": "Re: hi",
            "objectKey": "k.eml",
            "r2Bucket": "b",
            "rawSize": 100,
        },
        db_session,
    )

    assert result.mail_message_id is not None
    assert result.publish_rule_eval is False
    mock_try_forward.assert_not_called()


@patch("hysp_mail.processor.ingestion._try_forward")
def test_normal_inbound_publishes_rule_eval(mock_try_forward, db_session):
    _user(db_session)
    mock_try_forward.return_value = None

    result = _process_inbound_message(
        {
            "envelopeTo": "loop@bizs.dev",
            "envelopeFrom": "ext@example.com",
            "subject": "Hi",
            "messageId": "<normal-ingest@test>",
        },
        db_session,
        skip_forward=True,
    )

    assert result.mail_message_id is not None
    assert result.publish_rule_eval is True
