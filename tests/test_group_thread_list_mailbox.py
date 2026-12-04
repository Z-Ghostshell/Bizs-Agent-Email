"""Tests for GET /api/v1/groups/{group_id}/threads mailbox_address (alias badge)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_MEMBER,
    MailGroup,
    MailGroupAlias,
    MailGroupMember,
)
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.routers.groups import list_group_threads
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


def test_list_group_threads_sets_mailbox_address_for_alias_inbound_only(db_session):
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
    alias = MailGroupAlias(
        id=generate_snowflake_id(),
        group_id=g.id,
        email="alias@bizs.dev",
    )
    db_session.add(alias)
    db_session.commit()

    t_primary = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="S1",
        participants=["a@x.dev", "team@bizs.dev"],
        message_count=1,
        last_activity_at=datetime.now(UTC),
    )
    t_alias = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="S2",
        participants=["a@x.dev", "alias@bizs.dev"],
        message_count=1,
        last_activity_at=datetime.now(UTC),
    )
    db_session.add_all([t_primary, t_alias])
    db_session.flush()

    now = datetime.now(UTC)
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=t_primary.id,
            user_id=None,
            group_id=g.id,
            direction="inbound",
            from_address="ext@example.com",
            to_address="team@bizs.dev",
            subject="S1",
            text_body="",
            occurred_at=now,
        ),
    )
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=t_alias.id,
            user_id=None,
            group_id=g.id,
            direction="inbound",
            from_address="ext@example.com",
            to_address="alias@bizs.dev",
            subject="S2",
            text_body="preview line for alias thread",
            occurred_at=now,
        ),
    )
    db_session.commit()

    out = list_group_threads(group_id=str(g.id), db=db_session, user=owner)
    by_subject = {x.subject: x for x in out}
    assert by_subject["S1"].mailbox_address is None
    assert by_subject["S2"].mailbox_address == "alias@bizs.dev"
    assert by_subject["S1"].preview is None
    assert by_subject["S2"].preview == "preview line for alias thread"
