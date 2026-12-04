"""Tests for rule_engine (mocked LLM)."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import OUTBOUND_SOURCE_SMART_RULE, MailMessage
from hysp_mail.database.models.rule_execution_log import RuleExecutionLog
from hysp_mail.database.models.user import User
from hysp_mail.rules.models import RuleMatchResult
from hysp_mail.rules.workflow.engine import (
    _truncate_body_for_rule,
    evaluate_rules_for_message,
)
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def test_truncate_body_for_rule_under_limit():
    body = "hello world"
    assert _truncate_body_for_rule(body, 100) == body


def test_truncate_body_for_rule_over_limit():
    body = "x" * 100
    result = _truncate_body_for_rule(body, 50)
    assert result == "x" * 50 + "\n[body truncated]"


def _setup_personal_inbound(
    sess,
    *,
    action: str = "nop",
    text_body: str = "Please pay invoice",
    body_context_chars: int = 50_000,
) -> tuple[User, MailMessage]:
    user = User(
        id=generate_snowflake_id(),
        email="u@bizs.dev",
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
    )
    sess.add(user)
    sess.flush()
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        subject="Hello",
        participants=["a@x.com", "u@bizs.dev"],
        message_count=0,
    )
    sess.add(thread)
    sess.flush()
    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        group_id=None,
        direction="inbound",
        from_address="sender@ext.com",
        to_address="u@bizs.dev",
        subject="Hello",
        text_body=text_body,
        occurred_at=datetime.now(UTC),
    )
    sess.add(inbound)
    sess.flush()
    rule = EmailRule(
        id=generate_snowflake_id(),
        user_id=user.id,
        name="Pay",
        prompt="invoice",
        action=action,
        forward_to="fwd@ext.com" if action in ("forward", "sendto") else None,
        body_context_chars=body_context_chars,
        position=0,
        is_enabled=True,
    )
    sess.add(rule)
    sess.commit()
    return user, inbound


@patch("hysp_mail.rules.agent.loop.call_llm")
def test_evaluate_nop_match(mock_llm, db_session):
    user, inbound = _setup_personal_inbound(db_session)
    mock_llm.return_value = RuleMatchResult(matches=True, reasoning="invoice mention", reply_text=None)

    evaluate_rules_for_message(db_session, inbound.id)

    logs = db_session.query(RuleExecutionLog).filter(RuleExecutionLog.mail_message_id == inbound.id).all()
    assert len(logs) == 1
    assert logs[0].matched is True
    assert logs[0].action_executed == "nop"
    assert logs[0].action_success is True
    assert logs[0].match_trace is not None
    assert logs[0].match_trace.get("attachments_enabled") is False


@patch("hysp_mail.rules.agent.loop.call_llm")
def test_skip_after_successful_action(mock_llm, db_session):
    user, inbound = _setup_personal_inbound(db_session)
    mock_llm.return_value = RuleMatchResult(matches=True, reasoning="ok", reply_text=None)

    evaluate_rules_for_message(db_session, inbound.id)
    evaluate_rules_for_message(db_session, inbound.id)

    assert mock_llm.call_count == 1


@patch("hysp_mail.features.mailing.send.make_resend_client_for")
@patch("hysp_mail.rules.agent.loop.call_llm")
def test_evaluate_forward_match_persists_outbound(mock_llm, mock_resend_factory, db_session):
    user, inbound = _setup_personal_inbound(db_session, action="forward")
    mock_llm.return_value = RuleMatchResult(matches=True, reasoning="forward it", reply_text=None)
    mock_client = MagicMock()
    mock_client.send_email.return_value = MagicMock(message_id="<fwd@test>", resend_id="r1")
    mock_resend_factory.return_value = mock_client

    evaluate_rules_for_message(db_session, inbound.id)

    logs = db_session.query(RuleExecutionLog).filter(RuleExecutionLog.mail_message_id == inbound.id).all()
    assert len(logs) == 1
    assert logs[0].action_executed == "forward"
    assert logs[0].action_success is True
    assert "outbound_message_id=" in (logs[0].action_detail or "")

    outbound = db_session.query(MailMessage).filter(MailMessage.thread_id == inbound.thread_id, MailMessage.direction == "outbound").all()
    assert len(outbound) == 1
    assert outbound[0].to_address == "fwd@ext.com"
    assert outbound[0].outbound_source == OUTBOUND_SOURCE_SMART_RULE
    assert outbound[0].outbound_source_label == "Pay"


@patch("hysp_mail.features.mailing.send.make_resend_client_for")
@patch("hysp_mail.rules.agent.loop.call_llm")
def test_evaluate_sendto_match_persists_outbound(mock_llm, mock_resend_factory, db_session):
    user, inbound = _setup_personal_inbound(db_session, action="sendto")
    mock_llm.return_value = RuleMatchResult(
        matches=True,
        reasoning="notify",
        reply_text=None,
        sendto_text="Receive: Hello",
        sendto_subject="Alert: Hello",
    )
    mock_client = MagicMock()
    mock_client.send_email.return_value = MagicMock(message_id="<sendto@test>", resend_id="r2")
    mock_resend_factory.return_value = mock_client

    evaluate_rules_for_message(db_session, inbound.id)

    logs = db_session.query(RuleExecutionLog).filter(RuleExecutionLog.mail_message_id == inbound.id).all()
    assert len(logs) == 1
    assert logs[0].action_executed == "sendto"
    assert logs[0].action_success is True

    outbound = (
        db_session.query(MailMessage)
        .filter(
            MailMessage.thread_id == inbound.thread_id,
            MailMessage.direction == "outbound",
        )
        .all()
    )
    assert len(outbound) == 1
    assert outbound[0].to_address == "fwd@ext.com"
    assert outbound[0].text_body == "Receive: Hello"
    assert outbound[0].subject == "Alert: Hello"
    assert outbound[0].outbound_source == OUTBOUND_SOURCE_SMART_RULE
    assert outbound[0].outbound_source_label == "Pay"


@patch("hysp_mail.rules.agent.loop.call_llm")
def test_evaluate_truncates_body_per_rule_limit(mock_llm, db_session):
    long_body = "A" * 200
    user, inbound = _setup_personal_inbound(
        db_session,
        text_body=long_body,
        body_context_chars=50,
    )
    mock_llm.return_value = RuleMatchResult(matches=False, reasoning="no", reply_text=None)

    evaluate_rules_for_message(db_session, inbound.id)

    assert mock_llm.call_count == 1
    user_msg = mock_llm.call_args.kwargs["messages"][1]["content"]
    assert "From: sender@ext.com" in user_msg
    assert "To: u@bizs.dev" in user_msg
    assert "Subject: Hello" in user_msg
    assert "A" * 50 in user_msg
    assert "[body truncated]" in user_msg
    assert "A" * 51 not in user_msg
