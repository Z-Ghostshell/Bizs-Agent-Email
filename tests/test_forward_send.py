"""Tests for inbound forward → Resend payload (text + html)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.database.connection import Base
from hysp_mail.database.models.system_outbound_operation_log import (
    OPERATION_AUTO_FORWARD,
    TRIGGER_INBOUND_PERSONAL,
)
from hysp_mail.features.maintenance.system_log import SystemOutboundContext
from hysp_mail.processor.ingestion import _send_forward

EML_WITH_INLINE = b"""MIME-Version: 1.0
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
def forward_settings() -> MagicMock:
    s = MagicMock()
    s.RESEND_API_KEY = "test-key"
    s.MAIL_GROUP_DOMAIN = "bizs.dev"
    return s


def _ctx() -> SystemOutboundContext:
    return SystemOutboundContext(
        operation=OPERATION_AUTO_FORWARD,
        trigger=TRIGGER_INBOUND_PERSONAL,
        user_id=1,
        user_email="u@bizs.dev",
        destination_email="f@ext.com",
        inbound_message_id=99,
        subject="Subj",
    )


def test_send_forward_passes_text_and_html(db_session, forward_settings: MagicMock) -> None:
    mock_result = MagicMock(message_id="<fwd@test>", resend_id="r1")
    with patch(
        "hysp_mail.processor.ingestion.deliver_system_outbound",
        return_value=MagicMock(send=mock_result),
    ) as ds:
        _send_forward(
            db_session,
            settings=forward_settings,
            from_addr="User <u@inbox.com>",
            to_addr="f@ext.com",
            original_from="s@sender.com",
            subject="Subj",
            text_body="plain line",
            html_body="<p>html bit</p>",
            ctx=_ctx(),
        )
        ds.assert_called_once()
        email = ds.call_args.args[1]
        assert email.text == "plain line"
        assert email.html == "<p>html bit</p>"
        assert email.reply_to == "s@sender.com"
        assert email.headers["X-Hysp-User-Forward"] == "hysp-mail"
        assert ds.call_args.kwargs["archive_kind"] == "auto-forward"


def test_send_forward_html_only_no_fallback_text(db_session, forward_settings: MagicMock) -> None:
    with patch("hysp_mail.processor.ingestion.deliver_system_outbound", return_value=MagicMock()) as ds:
        _send_forward(
            db_session,
            settings=forward_settings,
            from_addr="a@a.com",
            to_addr="b@b.com",
            original_from="c@c.com",
            subject="S",
            text_body="",
            html_body="<div>only html</div>",
            ctx=_ctx(),
        )
        email = ds.call_args.args[1]
        assert email.text is None
        assert email.html == "<div>only html</div>"


def test_send_forward_empty_both_uses_placeholder(db_session, forward_settings: MagicMock) -> None:
    with patch("hysp_mail.processor.ingestion.deliver_system_outbound", return_value=MagicMock()) as ds:
        _send_forward(
            db_session,
            settings=forward_settings,
            from_addr="a@a.com",
            to_addr="b@b.com",
            original_from="c@c.com",
            subject="S",
            text_body="   ",
            html_body=None,
            ctx=_ctx(),
        )
        email = ds.call_args.args[1]
        assert email.text == "(no body)"
        assert email.html is None


def test_send_forward_embeds_cid_via_mime_attachments(db_session, forward_settings: MagicMock) -> None:
    with (
        patch("hysp_mail.processor.ingestion.deliver_system_outbound", return_value=MagicMock()) as ds,
        patch("hysp_mail.features.mailing.forward_bodies.fetch_eml", return_value=EML_WITH_INLINE),
    ):
        _send_forward(
            db_session,
            settings=forward_settings,
            from_addr="a@a.com",
            to_addr="b@b.com",
            original_from="c@c.com",
            subject="S",
            text_body="",
            html_body='<html><img src="cid:logo@x"></html>',
            ctx=_ctx(),
            source_bucket="bucket",
            source_object_key="key",
        )
    email = ds.call_args.args[1]
    assert email.html is not None
    assert "cid:logo@x" in email.html
    assert email.attachments is not None
    assert len(email.attachments) == 1
    assert email.attachments[0].content_id == "logo@x"
