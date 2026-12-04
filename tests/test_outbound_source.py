"""Tests for outbound_source / outbound_source_label on mail_messages."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.jwt_utils import create_access_token
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import (
    OUTBOUND_SOURCE_AGENT,
    OUTBOUND_SOURCE_SMART_RULE,
    MailMessage,
)
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.ext_inbox.service import send_new_email
from hysp_mail.features.mailing.archive import StoredOutboundEml
from hysp_mail.features.threads.serializers import message_to_out
from hysp_mail.utils.snowflake import generate_snowflake_id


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


@pytest.fixture
def client(db_session):
    app = create_app()

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _user(sess, email: str = "u@bizs.dev") -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _auth(user: User) -> dict[str, str]:
    token = create_access_token({"sub": str(user.id)})
    return {"Authorization": f"Bearer {token}"}


def _thread_with_inbound(sess, user: User) -> tuple[EmailThread, MailMessage]:
    mb = get_or_create_mailbox_for_user(sess, user.email, user.id)
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        mailbox_id=mb.id,
        subject="Hello",
        participants=[],
        message_count=1,
    )
    sess.add(thread)
    sess.flush()
    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        mailbox_id=mb.id,
        direction="inbound",
        from_address="s@ext.com",
        to_address=user.email,
        subject="Hello",
        text_body="Hi",
        message_id="<in@test>",
        occurred_at=datetime.now(UTC),
    )
    sess.add(inbound)
    sess.commit()
    return thread, inbound


def test_ext_send_new_email_sets_agent_source(db_session):
    user = _user(db_session)
    mock_result = MagicMock(message_id="<agent@test>", resend_id="r-agent")
    mock_client = MagicMock()
    mock_client.send_email.return_value = mock_result
    mock_storage = StoredOutboundEml(
        bucket="test-bucket",
        object_key="outbound/bizs.dev/u/2026-07-04/recipient_at_example.com/1/x.eml",
        raw_size=64,
    )

    with (
        patch("hysp_mail.features.mailing.send.make_resend_client_for", return_value=mock_client),
        patch("hysp_mail.features.mailing.send.store_outbound_eml_best_effort", return_value=mock_storage),
    ):
        out = send_new_email(
            db_session,
            user,
            to="dest@ext.com",
            subject="Hello",
            text_body="From agent",
            html_body=None,
            sent_by="agent:my-ref",
        )

    assert out.outbound_source == OUTBOUND_SOURCE_AGENT
    assert out.outbound_source_label == "agent:my-ref"


def test_message_to_out_includes_outbound_source_for_tagged_outbound(db_session):
    user = _user(db_session)
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        subject="Hi",
        participants=[],
        message_count=1,
    )
    db_session.add(thread)
    db_session.flush()
    outbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        direction="outbound",
        from_address=user.email,
        to_address="x@ext.com",
        subject="Hi",
        text_body="body",
        occurred_at=datetime.now(UTC),
        outbound_source=OUTBOUND_SOURCE_SMART_RULE,
        outbound_source_label="My rule",
    )
    db_session.add(outbound)
    db_session.commit()

    out = message_to_out(outbound)
    assert out.outbound_source == "smart_rule"
    assert out.outbound_source_label == "My rule"


def test_message_to_out_omits_source_when_null(db_session):
    user = _user(db_session)
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        subject="Hi",
        participants=[],
        message_count=1,
    )
    db_session.add(thread)
    db_session.flush()
    outbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        direction="outbound",
        from_address=user.email,
        to_address="x@ext.com",
        subject="Hi",
        text_body="body",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(outbound)
    db_session.commit()

    out = message_to_out(outbound)
    assert out.outbound_source is None
    assert out.outbound_source_label is None


@patch("hysp_mail.routers.mail.deliver_and_archive")
def test_personal_reply_api_leaves_outbound_source_null(mock_deliver, client, db_session):
    user = _user(db_session)
    thread, _inbound = _thread_with_inbound(db_session, user)

    mock_send = MagicMock(message_id="<ui-reply@test>", resend_id="r-ui")
    mock_deliver.return_value = MagicMock(
        send=mock_send,
        occurred_at=datetime.now(UTC),
        storage=StoredOutboundEml(bucket="b", object_key="outbound/k.eml", raw_size=10),
    )

    resp = client.post(
        f"/api/v1/threads/{thread.id}/reply",
        headers=_auth(user),
        json={"text": "Manual reply"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["outbound_source"] is None
    assert data["outbound_source_label"] is None


@patch("hysp_mail.routers.mail.deliver_and_archive")
def test_list_thread_messages_includes_outbound_source(mock_deliver, client, db_session):
    user = _user(db_session)
    thread, _inbound = _thread_with_inbound(db_session, user)

    tagged = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        mailbox_id=thread.mailbox_id,
        direction="outbound",
        from_address=user.email,
        to_address="s@ext.com",
        subject="Re: Hello",
        text_body="Rule reply",
        occurred_at=datetime.now(UTC),
        outbound_source=OUTBOUND_SOURCE_SMART_RULE,
        outbound_source_label="Pay rule",
    )
    db_session.add(tagged)
    db_session.commit()

    resp = client.get(
        f"/api/v1/threads/{thread.id}/messages",
        headers=_auth(user),
    )
    assert resp.status_code == 200
    messages = resp.json()["messages"]
    outbound_rows = [m for m in messages if m["direction"] == "outbound"]
    assert len(outbound_rows) == 1
    assert outbound_rows[0]["outbound_source"] == "smart_rule"
    assert outbound_rows[0]["outbound_source_label"] == "Pay rule"
