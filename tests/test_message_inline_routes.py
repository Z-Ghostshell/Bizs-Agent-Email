"""Tests for inline CID image download routes."""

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
from hysp_mail.database.models.mail_message import OUTBOUND_SOURCE_SMART_RULE, MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.routers.groups import download_group_message_inline_image
from hysp_mail.routers.mail import download_personal_message_inline_image
from hysp_mail.utils.snowflake import generate_snowflake_id

EML_WITH_INLINE = b"""From: planner@hotel.com
To: user@bizs.dev
Subject: Newsletter
MIME-Version: 1.0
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
        subject="Newsletter",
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
        subject="Newsletter",
        text_body="",
        html_body='<img src="cid:logo@x">',
        r2_bucket="inbound-mail",
        r2_object_key="demo/inline.eml",
        occurred_at=datetime.now(UTC),
    )
    sess.add(msg)
    sess.commit()
    return thread, msg


def test_download_personal_message_inline_image(db_session):
    user = _user(db_session, "u@bizs.dev")
    thread, msg = _inbound_with_eml(db_session, user)
    with patch("hysp_mail.features.threads.attachments.fetch_eml", return_value=EML_WITH_INLINE):
        resp = download_personal_message_inline_image(
            thread_id=str(thread.id),
            message_id=str(msg.id),
            content_id="logo@x",
            db=db_session,
            user=user,
        )
    assert resp.status_code == 200
    assert resp.body.startswith(b"\x89PNG")
    assert "inline" in resp.headers.get("content-disposition", "")


def test_download_personal_outbound_rule_forward_inline_image(db_session):
    user = _user(db_session, "u@bizs.dev")
    thread, _inbound = _inbound_with_eml(db_session, user)
    out_id = generate_snowflake_id()
    outbound = MailMessage(
        id=out_id,
        thread_id=thread.id,
        user_id=user.id,
        mailbox_id=thread.mailbox_id,
        direction="outbound",
        from_address=user.email,
        to_address="fwd@ext.com",
        subject="Newsletter",
        text_body="",
        html_body='<img src="cid:logo@x">',
        r2_bucket="inbound-mail",
        r2_object_key="outbound/demo/forward.eml",
        outbound_source=OUTBOUND_SOURCE_SMART_RULE,
        outbound_source_label="Forward rule",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(outbound)
    db_session.commit()

    with patch("hysp_mail.features.threads.attachments.fetch_eml", return_value=EML_WITH_INLINE):
        resp = download_personal_message_inline_image(
            thread_id=str(thread.id),
            message_id=str(out_id),
            content_id="logo@x",
            db=db_session,
            user=user,
        )
    assert resp.status_code == 200
    assert resp.body.startswith(b"\x89PNG")


def test_download_personal_inline_forbidden_other_user(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    other = _user(db_session, "other@bizs.dev")
    thread, msg = _inbound_with_eml(db_session, owner)
    with pytest.raises(HTTPException) as exc:
        download_personal_message_inline_image(
            thread_id=str(thread.id),
            message_id=str(msg.id),
            content_id="logo@x",
            db=db_session,
            user=other,
        )
    assert exc.value.status_code == 404


def test_download_group_message_inline_image(db_session):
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

    with patch("hysp_mail.features.threads.attachments.fetch_eml", return_value=EML_WITH_INLINE):
        resp = download_group_message_inline_image(
            group_id=str(g.id),
            thread_id=str(thread.id),
            message_id=str(msg.id),
            content_id="logo@x",
            db=db_session,
            user=owner,
        )
    assert resp.status_code == 200
    assert resp.body.startswith(b"\x89PNG")
