"""Tests for orphan personal thread scan and prune."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.maintenance.jobs.orphans import collect_orphan_personal_thread_ids, prune_orphan_personal_threads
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


def _thread(sess, *, user_id: int, mailbox_id: int | None) -> EmailThread:
    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=user_id,
        group_id=None,
        mailbox_id=mailbox_id,
        subject="S",
        participants=[],
        message_count=0,
    )
    sess.add(t)
    sess.commit()
    sess.refresh(t)
    return t


def _inbound_message(sess, *, thread_id: int, user_id: int, mailbox_id: int | None) -> None:
    now = datetime.now(UTC)
    m = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread_id,
        user_id=user_id,
        group_id=None,
        mailbox_id=mailbox_id,
        direction="inbound",
        from_address="a@x.com",
        to_address="b@y.com",
        text_body="",
        occurred_at=now,
    )
    sess.add(m)
    sess.commit()


def test_orphan_null_mailbox_id(db_session):
    u = _user(db_session, "alice@bizs.dev")
    t = _thread(db_session, user_id=u.id, mailbox_id=None)
    assert t.id in collect_orphan_personal_thread_ids(db_session)


def test_orphan_unclaimed_mailbox_address(db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb = Mailbox(
        id=generate_snowflake_id(),
        normalized_address="ghost@bizs.dev",
        current_user_id=u.id,
    )
    db_session.add(mb)
    db_session.commit()
    t = _thread(db_session, user_id=u.id, mailbox_id=mb.id)
    assert t.id in collect_orphan_personal_thread_ids(db_session)


def test_not_orphan_when_address_claimed(db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb = get_or_create_mailbox_for_user(db_session, "alice@bizs.dev", u.id)
    db_session.commit()
    t = _thread(db_session, user_id=u.id, mailbox_id=mb.id)
    assert t.id not in collect_orphan_personal_thread_ids(db_session)


def test_dry_run_then_delete(db_session):
    u = _user(db_session, "alice@bizs.dev")
    t = _thread(db_session, user_id=u.id, mailbox_id=None)
    tid = t.id
    _inbound_message(db_session, thread_id=tid, user_id=u.id, mailbox_id=None)

    r1 = prune_orphan_personal_threads(db_session, dry_run=True)
    assert r1["dry_run"] is True
    assert r1["would_delete_threads"] == 1
    assert r1["would_delete_messages"] == 1

    assert db_session.query(EmailThread).filter(EmailThread.id == tid).first() is not None

    r2 = prune_orphan_personal_threads(db_session, dry_run=False)
    assert r2["dry_run"] is False
    assert r2["deleted_threads"] == 1
    assert r2["deleted_messages"] == 1

    assert db_session.query(EmailThread).filter(EmailThread.id == tid).first() is None
    assert db_session.query(MailMessage).filter(MailMessage.thread_id == tid).count() == 0
