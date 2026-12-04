"""Tests for POST /api/v1/groups/{group_id}/compose."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_MEMBER,
    MailGroup,
    MailGroupMember,
)
from hysp_mail.database.models.user import User
from hysp_mail.routers.groups import compose_group_thread
from hysp_mail.schemas.mail import GroupComposeRequest, OutboundAttachmentIn
from hysp_mail.utils.snowflake import generate_snowflake_id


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


def test_compose_group_thread_creates_thread_and_message(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="team@bizs.dev",
        name="Team A",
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

    body = GroupComposeRequest(
        to="ext@example.com",
        subject="Hello",
        text="Body text",
    )
    fake_result = MagicMock()
    fake_result.resend_id = "re_1"
    fake_result.message_id = "<msg@test>"

    with (
        patch("hysp_mail.routers.groups.deliver_and_archive") as da,
    ):
        da.return_value = MagicMock(
            send=fake_result,
            storage=MagicMock(
                bucket="bucket",
                object_key="outbound/bizs.dev/team/2026-07-04/ext_at_example.com/1/hello-deadbeef.eml",
                raw_size=9,
            ),
            occurred_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
        )
        out = compose_group_thread(
            group_id=str(g.id),
            body=body,
            db=db_session,
            user=owner,
        )

    assert out.thread_id
    assert out.message.thread_id == out.thread_id
    assert out.message.direction == "outbound"
    assert "team@bizs.dev" in out.message.from_address.lower() or "Team A" in out.message.from_address
    da.assert_called_once()
    call_email = da.call_args.args[0]
    assert call_email.to == ["ext@example.com"]
    assert call_email.subject == "Hello"


def test_compose_group_thread_with_attachments(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="team@bizs.dev",
        name="Team A",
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

    import base64

    body = GroupComposeRequest(
        to="ext@example.com",
        subject="Files",
        text="See attached",
        attachments=[
            OutboundAttachmentIn(
                filename="a.txt",
                content_type="text/plain",
                content_base64=base64.b64encode(b"data").decode("ascii"),
            )
        ],
    )
    fake_result = MagicMock()
    fake_result.resend_id = "re_att"
    fake_result.message_id = "<msg-att@test>"

    with patch("hysp_mail.routers.groups.deliver_and_archive") as da:
        da.return_value = MagicMock(
            send=fake_result,
            storage=MagicMock(bucket="bucket", object_key="outbound/k.eml", raw_size=99),
            occurred_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
        )
        out = compose_group_thread(
            group_id=str(g.id),
            body=body,
            db=db_session,
            user=owner,
        )

    assert out.message.has_attachments is True
    assert out.message.attachment_meta is not None
    assert out.message.attachment_meta[0].filename == "a.txt"
    call_email = da.call_args.args[0]
    assert call_email.attachments is not None
    assert call_email.attachments[0].filename == "a.txt"
