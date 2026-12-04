"""Tests for message attachment download routes."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import GROUP_ROLE_MEMBER, MailGroup, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.threads.serializers import message_to_out
from hysp_mail.routers.groups import download_group_message_attachment
from hysp_mail.routers.mail import download_personal_message_attachment
from hysp_mail.utils.snowflake import generate_snowflake_id

EML_WITH_ATTACHMENT = b"""From: planner@hotel.com
To: user@bizs.dev
Subject: RFP
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="bnd"

--bnd
Content-Type: text/plain; charset=utf-8

Please see attached.
--bnd
Content-Disposition: attachment; filename="doc.pdf"
Content-Type: application/pdf

%PDF-demo
--bnd--
"""


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _user(sess, email: str) -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _inbound_with_eml(sess, user: User, *, group_id=None) -> tuple[EmailThread, MailMessage]:
    mb = None
    if group_id is None:
        mb = get_or_create_mailbox_for_user(sess, user.email, user.id)
    tid = generate_snowflake_id()
    thread = EmailThread(
        id=tid,
        user_id=user.id if group_id is None else None,
        group_id=group_id,
        mailbox_id=mb.id if mb else None,
        subject="RFP",
        participants=[],
        message_count=1,
    )
    sess.add(thread)
    sess.flush()
    mid = generate_snowflake_id()
    msg = MailMessage(
        id=mid,
        thread_id=tid,
        user_id=user.id if group_id is None else None,
        group_id=group_id,
        mailbox_id=mb.id if mb else None,
        direction="inbound",
        from_address="planner@hotel.com",
        to_address=user.email,
        subject="RFP",
        text_body="Please see attached.",
        has_attachments=True,
        attachment_meta=[{"filename": "doc.pdf", "content_type": "application/pdf", "size": 8}],
        r2_bucket="inbound-mail",
        r2_object_key="demo/doc.eml",
        occurred_at=datetime.now(UTC),
    )
    sess.add(msg)
    sess.commit()
    return thread, msg


def test_message_to_out_includes_attachment_meta(db_session):
    user = _user(db_session, "u@bizs.dev")
    _, msg = _inbound_with_eml(db_session, user)
    out = message_to_out(msg)
    assert out.has_attachments is True
    assert out.attachment_meta is not None
    assert out.attachment_meta[0].filename == "doc.pdf"


def test_download_personal_message_attachment(db_session):
    user = _user(db_session, "u@bizs.dev")
    thread, msg = _inbound_with_eml(db_session, user)
    with patch("hysp_mail.features.threads.attachments.fetch_eml", return_value=EML_WITH_ATTACHMENT):
        resp = download_personal_message_attachment(
            thread_id=str(thread.id),
            message_id=str(msg.id),
            attachment_index=0,
            db=db_session,
            user=user,
        )
    assert resp.status_code == 200
    assert b"%PDF-demo" in resp.body
    assert "doc.pdf" in resp.headers.get("content-disposition", "")


def test_download_personal_attachment_forbidden_other_user(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    other = _user(db_session, "other@bizs.dev")
    thread, msg = _inbound_with_eml(db_session, owner)
    with pytest.raises(HTTPException) as exc:
        download_personal_message_attachment(
            thread_id=str(thread.id),
            message_id=str(msg.id),
            attachment_index=0,
            db=db_session,
            user=other,
        )
    assert exc.value.status_code == 404


def test_download_group_message_attachment(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="team@bizs.dev",
        name="Team",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    db_session.add(g)
    db_session.flush()
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=owner.id,
            role=GROUP_ROLE_MEMBER,
        ),
    )
    db_session.commit()
    thread, msg = _inbound_with_eml(db_session, owner, group_id=g.id)
    msg.to_address = g.email
    db_session.commit()

    with patch("hysp_mail.features.threads.attachments.fetch_eml", return_value=EML_WITH_ATTACHMENT):
        resp = download_group_message_attachment(
            group_id=str(g.id),
            thread_id=str(thread.id),
            message_id=str(msg.id),
            attachment_index=0,
            db=db_session,
            user=owner,
        )
    assert resp.status_code == 200
    assert b"%PDF-demo" in resp.body
