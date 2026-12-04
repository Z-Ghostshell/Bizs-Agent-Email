"""Tests for personal thread visibility (mailbox current holder)."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.threads.visibility import assert_personal_thread_access, visible_personal_threads_query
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


def _mailbox_for_alias(sess, user: User, address: str):
    alias = UserEmailAlias(id=generate_snowflake_id(), user_id=user.id, email=address)
    sess.add(alias)
    sess.flush()
    return get_or_create_mailbox_for_user(sess, address, user.id)


def test_visible_threads_when_user_holds_mailbox(db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb = _mailbox_for_alias(db_session, u, "sales@bizs.dev")
    db_session.commit()
    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=u.id,
        group_id=None,
        mailbox_id=mb.id,
        subject="S",
        participants=[],
        message_count=0,
    )
    db_session.add(t)
    db_session.commit()

    rows = visible_personal_threads_query(db_session, u).all()
    assert len(rows) == 1
    assert_personal_thread_access(db_session, u, t.id)


def test_holder_sees_thread_not_prior_snapshot_user(db_session):
    """Current mailbox holder sees thread; user who only matches old user_id does not."""
    alice = _user(db_session, "alice@bizs.dev")
    bob = _user(db_session, "bob@bizs.dev")
    mb = _mailbox_for_alias(db_session, bob, "sales@bizs.dev")
    db_session.commit()
    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=alice.id,
        group_id=None,
        mailbox_id=mb.id,
        subject="S",
        participants=[],
        message_count=0,
    )
    db_session.add(t)
    db_session.commit()

    assert visible_personal_threads_query(db_session, bob).count() == 1
    assert visible_personal_threads_query(db_session, alice).count() == 0
