"""Tests for outbound_reply helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import OUTBOUND_SOURCE_SMART_RULE, MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.mailing.archive import StoredOutboundEml
from hysp_mail.features.mailing.reply import (
    send_personal_rule_forward,
    send_personal_rule_sendto,
    send_personal_thread_reply,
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


def _personal_thread_with_inbound(sess):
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
        direction="inbound",
        from_address="s@ext.com",
        to_address="u@bizs.dev",
        subject="Hello",
        text_body="Please pay invoice",
        html_body="<p>Please pay</p>",
        message_id="<in@test>",
        occurred_at=datetime.now(UTC),
    )
    sess.add(inbound)
    sess.commit()
    return user, thread, inbound


def test_send_personal_rule_forward_persists_outbound(db_session):
    user, thread, inbound = _personal_thread_with_inbound(db_session)
    inbound.html_body = '<html><img src="cid:logo@x"></html>'
    inbound.r2_bucket = "test-bucket"
    inbound.r2_object_key = "inbound/key.eml"
    db_session.commit()
    mock_result = MagicMock(message_id="<fwd@test>", resend_id="r-fwd")
    mock_client = MagicMock()
    mock_client.send_email.return_value = mock_result

    mock_storage = StoredOutboundEml(
        bucket="test-bucket",
        object_key="outbound/bizs.dev/u/2026-07-04/fwd_at_ext.com/1/fwd-a1b2c3d4.eml",
        raw_size=128,
    )

    eml = b"""MIME-Version: 1.0
Content-Type: multipart/related; boundary="bnd"

--bnd
Content-Type: text/html; charset=utf-8

<html><img src="cid:logo@x"></html>
--bnd
Content-Type: image/png
Content-Disposition: inline
Content-ID: <logo@x>

\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xdb\x00\x00\x00\x00IEND\xaeB`\x82
--bnd--
"""

    with (
        patch("hysp_mail.features.mailing.send.make_resend_client_for", return_value=mock_client),
        patch("hysp_mail.features.mailing.send.store_outbound_eml_best_effort", return_value=mock_storage),
        patch("hysp_mail.features.mailing.forward_bodies.fetch_eml", return_value=eml),
    ):
        out = send_personal_rule_forward(
            db_session,
            user=user,
            thread=thread,
            prior_desc=[inbound],
            inbound=inbound,
            forward_to="fwd@ext.com",
            rule_name="Forward invoices",
        )

    assert out.direction == "outbound"
    assert out.to_address == "fwd@ext.com"
    assert out.outbound_source == OUTBOUND_SOURCE_SMART_RULE
    assert out.outbound_source_label == "Forward invoices"
    assert out.text_body == "Please pay invoice"
    assert out.html_body is not None
    assert "cid:logo@x" in out.html_body
    assert out.r2_object_key is not None
    assert out.r2_object_key.startswith("outbound/")
    assert db_session.query(MailMessage).filter(MailMessage.direction == "outbound").count() == 1

    kw = mock_client.send_email.call_args.kwargs
    assert kw["headers"]["X-Hysp-Rule-Forward"] == "hysp-mail"
    assert kw["reply_to"] == "s@ext.com"
    assert kw["html"] is not None
    assert "cid:logo@x" in kw["html"]
    assert kw["attachments"]
    assert kw["attachments"][0]["content_id"] == "logo@x"
    assert "X-Hysp-User-Forward" not in kw["headers"]
    assert "X-Auto-Forward" not in kw["headers"]


def test_send_personal_rule_sendto_persists_outbound(db_session):
    user, thread, inbound = _personal_thread_with_inbound(db_session)
    mock_result = MagicMock(message_id="<sendto@test>", resend_id="r-sendto")
    mock_client = MagicMock()
    mock_client.send_email.return_value = mock_result

    mock_storage = StoredOutboundEml(
        bucket="test-bucket",
        object_key="outbound/bizs.dev/u/2026-07-04/fwd_at_ext.com/1/fwd-a1b2c3d4.eml",
        raw_size=128,
    )

    with (
        patch("hysp_mail.features.mailing.send.make_resend_client_for", return_value=mock_client),
        patch("hysp_mail.features.mailing.send.store_outbound_eml_best_effort", return_value=mock_storage),
    ):
        out = send_personal_rule_sendto(
            db_session,
            user=user,
            thread=thread,
            prior_desc=[inbound],
            inbound=inbound,
            sendto_to="notify@ext.com",
            text="Receive: Hello",
            subject="Alert: Hello",
            rule_name="Notify rule",
        )

    assert out.direction == "outbound"
    assert out.to_address == "notify@ext.com"
    assert out.outbound_source == OUTBOUND_SOURCE_SMART_RULE
    assert out.outbound_source_label == "Notify rule"
    assert out.text_body == "Receive: Hello"
    assert out.subject == "Alert: Hello"
    assert out.html_body is None

    kw = mock_client.send_email.call_args.kwargs
    assert kw["headers"]["X-Hysp-Rule-Sendto"] == "hysp-mail"
    assert kw["reply_to"] == "s@ext.com"
    assert kw["subject"] == "Alert: Hello"
    assert kw["text"] == "Receive: Hello"


def test_send_personal_reply_creates_outbound(db_session):
    user, thread, inbound = _personal_thread_with_inbound(db_session)
    mock_result = MagicMock(message_id="<out@test>", resend_id="r1")
    mock_client = MagicMock()
    mock_client.send_email.return_value = mock_result
    mock_storage = StoredOutboundEml(
        bucket="test-bucket",
        object_key="outbound/bizs.dev/u/2026-07-04/fwd_at_ext.com/1/fwd-a1b2c3d4.eml",
        raw_size=128,
    )

    with (
        patch("hysp_mail.features.mailing.send.make_resend_client_for", return_value=mock_client),
        patch("hysp_mail.features.mailing.send.store_outbound_eml_best_effort", return_value=mock_storage),
    ):
        out = send_personal_thread_reply(
            db_session,
            user=user,
            thread=thread,
            prior_desc=[inbound],
            text="Thanks",
        )
    assert out.direction == "outbound"
    assert out.text_body == "Thanks"
    assert out.outbound_source is None
    assert out.outbound_source_label is None
    assert db_session.query(MailMessage).filter(MailMessage.direction == "outbound").count() == 1
    kw = mock_client.send_email.call_args.kwargs
    assert "X-Hysp-Rule-Reply" not in (kw.get("headers") or {})


def test_send_personal_rule_reply_sets_header_and_source(db_session):
    user, thread, inbound = _personal_thread_with_inbound(db_session)
    mock_result = MagicMock(message_id="<rule-reply@test>", resend_id="r-rule")
    mock_client = MagicMock()
    mock_client.send_email.return_value = mock_result
    mock_storage = StoredOutboundEml(
        bucket="test-bucket",
        object_key="outbound/bizs.dev/u/2026-07-04/fwd_at_ext.com/1/fwd-a1b2c3d4.eml",
        raw_size=128,
    )

    with (
        patch("hysp_mail.features.mailing.send.make_resend_client_for", return_value=mock_client),
        patch("hysp_mail.features.mailing.send.store_outbound_eml_best_effort", return_value=mock_storage),
    ):
        out = send_personal_thread_reply(
            db_session,
            user=user,
            thread=thread,
            prior_desc=[inbound],
            text="Auto reply",
            rule_name="Auto responder",
        )

    assert out.outbound_source == OUTBOUND_SOURCE_SMART_RULE
    assert out.outbound_source_label == "Auto responder"
    kw = mock_client.send_email.call_args.kwargs
    assert kw["headers"]["X-Hysp-Rule-Reply"] == "hysp-mail"
