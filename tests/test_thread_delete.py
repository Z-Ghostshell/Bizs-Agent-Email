"""Tests for hard-deleting email threads (personal and group)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.deleted_mail_message import DELETION_SOURCE_USER_THREAD, DeletedMailMessage
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_MEMBER,
    GROUP_ROLE_OWNER,
    MailGroup,
    MailGroupMember,
)
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.threads.delete import delete_thread_messages_and_row
from hysp_mail.routers.groups import delete_group_thread
from hysp_mail.routers.mail import delete_personal_thread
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


def test_delete_thread_messages_and_row_clears_messages_and_thread(db_session):
    u = _user(db_session, "u@bizs.dev")
    mb = get_or_create_mailbox_for_user(db_session, u.email, u.id)
    db_session.commit()
    tid = generate_snowflake_id()
    t = EmailThread(
        id=tid,
        user_id=u.id,
        group_id=None,
        mailbox_id=mb.id,
        subject="Sub",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.commit()
    for _ in range(2):
        db_session.add(
            MailMessage(
                id=generate_snowflake_id(),
                thread_id=tid,
                user_id=u.id,
                mailbox_id=mb.id,
                direction="outbound",
                from_address=u.email,
                to_address="x@y.com",
                subject="S",
                text_body="t",
                occurred_at=datetime.now(UTC),
            ),
        )
    db_session.commit()

    delete_thread_messages_and_row(
        db_session,
        tid,
        source=DELETION_SOURCE_USER_THREAD,
        deleted_by_user_id=u.id,
    )
    db_session.commit()

    assert db_session.query(MailMessage).filter(MailMessage.thread_id == tid).count() == 0
    assert db_session.query(EmailThread).filter(EmailThread.id == tid).first() is None
    assert db_session.query(DeletedMailMessage).filter(DeletedMailMessage.thread_id == tid).count() == 2


def test_delete_personal_thread_route(db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb = get_or_create_mailbox_for_user(db_session, u.email, u.id)
    db_session.commit()
    tid = generate_snowflake_id()
    t = EmailThread(
        id=tid,
        user_id=u.id,
        group_id=None,
        mailbox_id=mb.id,
        subject="Sub",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=tid,
            user_id=u.id,
            mailbox_id=mb.id,
            direction="outbound",
            from_address=u.email,
            to_address="b@e.com",
            subject="S",
            text_body="x",
            occurred_at=datetime.now(UTC),
        ),
    )
    db_session.commit()

    delete_personal_thread(str(tid), db_session, u)

    assert db_session.query(MailMessage).filter(MailMessage.thread_id == tid).count() == 0
    assert db_session.query(EmailThread).filter(EmailThread.id == tid).first() is None


def test_delete_group_thread_403_for_member(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    member = _user(db_session, "member@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="grp@bizs.dev",
        name="G",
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
            role=GROUP_ROLE_OWNER,
        ),
    )
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=member.id,
            role=GROUP_ROLE_MEMBER,
        ),
    )
    tid = generate_snowflake_id()
    t = EmailThread(
        id=tid,
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="Sub",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=tid,
            user_id=None,
            group_id=g.id,
            direction="outbound",
            from_address="grp@bizs.dev",
            to_address="x@y.com",
            subject="S",
            text_body="b",
            occurred_at=datetime.now(UTC),
        ),
    )
    db_session.commit()

    with pytest.raises(HTTPException) as ei:
        delete_group_thread(str(g.id), str(tid), db_session, member)
    assert ei.value.status_code == 403


def test_delete_group_thread_ok_for_owner(db_session):
    owner = _user(db_session, "owner2@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="grp2@bizs.dev",
        name="G2",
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
            role=GROUP_ROLE_OWNER,
        ),
    )
    tid = generate_snowflake_id()
    t = EmailThread(
        id=tid,
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="Sub",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=tid,
            user_id=None,
            group_id=g.id,
            direction="outbound",
            from_address="g@x.com",
            to_address="y@z.com",
            subject="S",
            text_body="b",
            occurred_at=datetime.now(UTC),
        ),
    )
    db_session.commit()

    delete_group_thread(str(g.id), str(tid), db_session, owner)

    assert db_session.query(MailMessage).filter(MailMessage.thread_id == tid).count() == 0
    assert db_session.query(EmailThread).filter(EmailThread.id == tid).first() is None
