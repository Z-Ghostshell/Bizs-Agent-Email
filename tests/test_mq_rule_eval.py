"""Tests for rule-eval MQ helpers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.processor.mq.rule_eval import (
    build_rule_eval_payload,
    handle_rule_eval_body,
    maybe_publish_rule_eval_after_ingest,
)
from hysp_mail.utils.snowflake import generate_snowflake_id


def test_build_rule_eval_payload_shape():
    raw = build_rule_eval_payload(
        mail_message_id=42,
        kind="personal",
        user_id=7,
        group_id=None,
    )
    data = json.loads(raw)
    assert data["mailMessageId"] == "42"
    assert data["kind"] == "personal"
    assert data["userId"] == "7"
    assert data["groupId"] is None


@patch("hysp_mail.processor.mq.rule_eval.evaluate_rules_for_message")
def test_handle_rule_eval_body_success(mock_eval):
    body = build_rule_eval_payload(mail_message_id=99, kind="group", user_id=None, group_id=3)
    assert handle_rule_eval_body(body) is True
    mock_eval.assert_called_once()
    assert mock_eval.call_args[0][1] == 99


def test_handle_rule_eval_body_invalid_json():
    assert handle_rule_eval_body(b"not-json") is True


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


@patch("hysp_mail.processor.mq.rule_eval.get_db_session")
@patch("hysp_mail.processor.rule_eval_publish.publish_rule_eval")
def test_maybe_publish_after_ingest_personal(mock_publish, mock_get_db, db_session):
    user = User(
        id=generate_snowflake_id(),
        email="u@bizs.dev",
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
    )
    db_session.add(user)
    db_session.flush()
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        subject="Hi",
        participants=["a@b.com", "u@bizs.dev"],
        message_count=0,
    )
    db_session.add(thread)
    db_session.flush()
    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        direction="inbound",
        from_address="a@b.com",
        to_address="u@bizs.dev",
        subject="Hi",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(msg)
    db_session.commit()

    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=db_session)
    cm.__exit__ = MagicMock(return_value=False)
    mock_get_db.return_value = cm

    maybe_publish_rule_eval_after_ingest(msg.id)
    mock_publish.assert_called_once_with(
        mail_message_id=msg.id,
        kind="personal",
        user_id=user.id,
        group_id=None,
    )
