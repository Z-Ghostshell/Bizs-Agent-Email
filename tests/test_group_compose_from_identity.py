"""Tests for group compose/reply with from_identity (primary or group alias)."""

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
from hysp_mail.database.models.mail_group import GROUP_ROLE_MEMBER, MailGroup, MailGroupAlias, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.mailing.identity import resolve_group_from_header, resolve_group_outbound_from
from hysp_mail.routers.groups import compose_group_thread, reply_to_group_thread
from hysp_mail.schemas.mail import GroupComposeRequest, GroupReplyRequest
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


def test_compose_uses_from_identity_alias(db_session):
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
        MailGroupAlias(
            id=generate_snowflake_id(),
            group_id=g.id,
            email="sales@bizs.dev",
        ),
    )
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
        text="Body",
        from_identity="sales@bizs.dev",
    )
    fake_result = MagicMock()
    fake_result.resend_id = "re_1"
    fake_result.message_id = "<msg@test>"

    with patch("hysp_mail.routers.groups.deliver_and_archive") as da:
        da.return_value = MagicMock(send=fake_result, storage=None, occurred_at=__import__("datetime").datetime.now(__import__("datetime").UTC))
        out = compose_group_thread(
            group_id=str(g.id),
            body=body,
            db=db_session,
            user=owner,
        )

    assert "sales@bizs.dev" in out.message.from_address.lower()


def test_resolve_group_outbound_from_uses_alias_inbound(db_session):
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
        MailGroupAlias(
            id=generate_snowflake_id(),
            group_id=g.id,
            email="sales@bizs.dev",
        ),
    )
    db_session.commit()

    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        subject="S",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.commit()

    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=t.id,
        user_id=None,
        group_id=g.id,
        direction="inbound",
        from_address="bob@example.com",
        to_address="sales@bizs.dev",
        subject="Hi",
        text_body="x",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(inbound)
    db_session.commit()

    prior_desc = [inbound]
    hdr, hint, dhint = resolve_group_outbound_from(db_session, g, prior_desc)
    assert hint == "sales@bizs.dev"
    assert dhint is None
    assert hdr == "sales@bizs.dev"


def test_resolve_group_outbound_from_alias_uses_display_name(db_session):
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
        MailGroupAlias(
            id=generate_snowflake_id(),
            group_id=g.id,
            email="sales@bizs.dev",
            display_name="Sales",
        ),
    )
    db_session.commit()

    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        subject="S",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.commit()

    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=t.id,
        user_id=None,
        group_id=g.id,
        direction="inbound",
        from_address="bob@example.com",
        to_address="sales@bizs.dev",
        subject="Hi",
        text_body="x",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(inbound)
    db_session.commit()

    prior_desc = [inbound]
    hdr, hint, dhint = resolve_group_outbound_from(db_session, g, prior_desc)
    assert hint == "sales@bizs.dev"
    assert dhint == "Sales"
    assert hdr == "Sales <sales@bizs.dev>"


def test_resolve_group_from_header_primary_uses_group_name(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="team@bizs.dev",
        name="Team Co",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    db_session.add(g)
    db_session.commit()
    h = resolve_group_from_header(db_session, g, "team@bizs.dev")
    assert h == "Team Co <team@bizs.dev>"


def test_reply_with_explicit_from_identity(db_session):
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
        MailGroupAlias(
            id=generate_snowflake_id(),
            group_id=g.id,
            email="sales@bizs.dev",
        ),
    )
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=owner.id,
            role=GROUP_ROLE_MEMBER,
        ),
    )
    db_session.commit()

    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        subject="Subj",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=t.id,
        user_id=None,
        group_id=g.id,
        direction="inbound",
        from_address="bob@example.com",
        to_address="team@bizs.dev",
        subject="Hi",
        text_body="x",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(inbound)
    db_session.commit()

    fake_result = MagicMock()
    fake_result.resend_id = "re_2"
    fake_result.message_id = "<r@test>"
    body = GroupReplyRequest(text="Reply text", from_identity="sales@bizs.dev")

    with patch("hysp_mail.routers.groups.deliver_and_archive") as da:
        da.return_value = MagicMock(send=fake_result, storage=None, occurred_at=__import__("datetime").datetime.now(__import__("datetime").UTC))
        out = reply_to_group_thread(
            group_id=str(g.id),
            thread_id=str(t.id),
            body=body,
            db=db_session,
            user=owner,
        )

    assert "sales@bizs.dev" in out.from_address.lower()
