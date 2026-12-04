"""Tests for GET /threads recipient filter (mailbox_id / mailboxes.normalized_address)."""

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
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.threads.visibility import apply_recipient_filter, visible_personal_threads_query
from hysp_mail.protocol.addressing import normalize_mail_address as _normalize_addr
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


def _add_outbound(
    sess,
    *,
    thread: EmailThread,
    user: User,
    from_addr: str,
    to_addr: str = "ext@example.com",
) -> None:
    m = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        mailbox_id=thread.mailbox_id,
        direction="outbound",
        from_address=from_addr,
        to_address=to_addr,
        subject="S",
        text_body="b",
        occurred_at=datetime.now(UTC),
    )
    sess.add(m)
    sess.commit()


def test_recipient_filter_matches_mailbox_identity(db_session):
    """Filter by recipient selects threads by mailbox_id, not by message to_address."""
    u = _user(db_session, "alice@bizs.dev")
    mb_alice = get_or_create_mailbox_for_user(db_session, "alice@bizs.dev", u.id)
    mb_other = _mailbox_for_alias(db_session, u, "other@bizs.dev")
    db_session.commit()

    t1 = EmailThread(
        id=generate_snowflake_id(),
        user_id=u.id,
        group_id=None,
        mailbox_id=mb_alice.id,
        subject="A",
        participants=[],
        message_count=1,
    )
    t2 = EmailThread(
        id=generate_snowflake_id(),
        user_id=u.id,
        group_id=None,
        mailbox_id=mb_other.id,
        subject="B",
        participants=[],
        message_count=1,
    )
    db_session.add_all([t1, t2])
    db_session.commit()
    _add_outbound(db_session, thread=t1, user=u, from_addr="alice@bizs.dev")
    _add_outbound(db_session, thread=t2, user=u, from_addr="other@bizs.dev")

    norm = _normalize_addr("alice@bizs.dev")
    q = visible_personal_threads_query(db_session, u)
    q = apply_recipient_filter(q, norm)
    rows = q.all()
    assert len(rows) == 1
    assert rows[0].id == t1.id


def test_recipient_filter_includes_outbound_only_thread(db_session):
    """Alias tab includes threads with only outbound when mailbox_id matches."""
    u = _user(db_session, "alice@bizs.dev")
    mb_alias = _mailbox_for_alias(db_session, u, "alias@bizs.dev")
    db_session.commit()

    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=u.id,
        group_id=None,
        mailbox_id=mb_alias.id,
        subject="Compose",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.commit()
    _add_outbound(db_session, thread=t, user=u, from_addr="U <alias@bizs.dev>")

    norm = _normalize_addr("alias@bizs.dev")
    q = visible_personal_threads_query(db_session, u)
    q = apply_recipient_filter(q, norm)
    rows = q.all()
    assert len(rows) == 1
    assert rows[0].id == t.id


def test_recipient_filter_excludes_other_mailbox(db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb_other = _mailbox_for_alias(db_session, u, "other@bizs.dev")
    db_session.commit()

    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=u.id,
        group_id=None,
        mailbox_id=mb_other.id,
        subject="X",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.commit()
    _add_outbound(db_session, thread=t, user=u, from_addr="other@bizs.dev")

    norm = _normalize_addr("alias@bizs.dev")
    q = visible_personal_threads_query(db_session, u)
    q = apply_recipient_filter(q, norm)
    assert q.count() == 0


def test_all_tab_no_recipient_returns_all_mailboxes(db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb_alice = get_or_create_mailbox_for_user(db_session, "alice@bizs.dev", u.id)
    mb_other = _mailbox_for_alias(db_session, u, "other@bizs.dev")
    db_session.commit()

    t1 = EmailThread(
        id=generate_snowflake_id(),
        user_id=u.id,
        group_id=None,
        mailbox_id=mb_alice.id,
        subject="A",
        participants=[],
        message_count=0,
    )
    t2 = EmailThread(
        id=generate_snowflake_id(),
        user_id=u.id,
        group_id=None,
        mailbox_id=mb_other.id,
        subject="B",
        participants=[],
        message_count=0,
    )
    db_session.add_all([t1, t2])
    db_session.commit()

    q = visible_personal_threads_query(db_session, u)
    rows = q.all()
    assert len(rows) == 2
    assert {r.id for r in rows} == {t1.id, t2.id}
