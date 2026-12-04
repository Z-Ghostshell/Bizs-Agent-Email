"""Tests for reply From identity (primary vs alias)."""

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
from hysp_mail.features.mailing.identity import resolve_outbound_from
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
        name="Alice",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _thread(sess, user: User) -> EmailThread:
    tid = generate_snowflake_id()
    t = EmailThread(
        id=tid,
        user_id=user.id,
        group_id=None,
        subject="Subj",
        participants=[],
        message_count=1,
    )
    sess.add(t)
    sess.commit()
    sess.refresh(t)
    return t


def test_reply_uses_primary_inbound_to_address(db_session):
    u = _user(db_session, "alice@bizs.dev")
    t = _thread(db_session, u)
    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=t.id,
        user_id=u.id,
        direction="inbound",
        from_address="bob@example.com",
        to_address="alice@bizs.dev",
        subject="Hi",
        text_body="x",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(inbound)
    db_session.commit()
    prior = [inbound]
    from_hdr, hint, dhint = resolve_outbound_from(db_session, u, prior, "")
    assert hint == "alice@bizs.dev"
    assert dhint == "Alice"
    assert "alice@bizs.dev" in from_hdr
    assert "Alice" in from_hdr


def test_reply_uses_alias_inbound_to_address(db_session):
    u = _user(db_session, "alice@bizs.dev")
    db_session.add(
        UserEmailAlias(
            id=generate_snowflake_id(),
            user_id=u.id,
            email="sales@bizs.dev",
        )
    )
    db_session.commit()
    t = _thread(db_session, u)
    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=t.id,
        user_id=u.id,
        direction="inbound",
        from_address="bob@example.com",
        to_address="sales@bizs.dev",
        subject="Hi",
        text_body="x",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(inbound)
    db_session.commit()
    prior = [inbound]
    from_hdr, hint, dhint = resolve_outbound_from(db_session, u, prior, "")
    assert hint == "sales@bizs.dev"
    assert dhint is None
    assert from_hdr == "sales@bizs.dev"


def test_reply_uses_alias_display_name_when_set(db_session):
    u = _user(db_session, "alice@bizs.dev")
    db_session.add(
        UserEmailAlias(
            id=generate_snowflake_id(),
            user_id=u.id,
            email="sales@bizs.dev",
            display_name="Sales Desk",
        )
    )
    db_session.commit()
    t = _thread(db_session, u)
    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=t.id,
        user_id=u.id,
        direction="inbound",
        from_address="bob@example.com",
        to_address="sales@bizs.dev",
        subject="Hi",
        text_body="x",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(inbound)
    db_session.commit()
    prior = [inbound]
    from_hdr, hint, dhint = resolve_outbound_from(db_session, u, prior, "")
    assert hint == "sales@bizs.dev"
    assert dhint == "Sales Desk"
    assert from_hdr == "Sales Desk <sales@bizs.dev>"


def test_reply_uses_alias_thread_mailbox_when_no_inbound(db_session):
    """Outbound-only thread: identity comes from thread mailbox (compose / alias tab), not primary."""
    u = _user(db_session, "alice@bizs.dev")
    db_session.add(
        UserEmailAlias(
            id=generate_snowflake_id(),
            user_id=u.id,
            email="sales@bizs.dev",
        )
    )
    db_session.commit()
    t = _thread(db_session, u)
    outbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=t.id,
        user_id=u.id,
        direction="outbound",
        from_address="Alice <sales@bizs.dev>",
        to_address="bob@example.com",
        subject="Hi",
        text_body="x",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(outbound)
    db_session.commit()
    prior = [outbound]
    from_hdr, hint, dhint = resolve_outbound_from(db_session, u, prior, "", thread_mailbox_normalized="sales@bizs.dev")
    assert hint == "sales@bizs.dev"
    assert dhint is None
    assert from_hdr == "sales@bizs.dev"


def test_inbound_identity_takes_precedence_over_thread_mailbox(db_session):
    """Latest inbound to_address wins even if thread_mailbox_normalized points elsewhere."""
    u = _user(db_session, "alice@bizs.dev")
    db_session.add(
        UserEmailAlias(
            id=generate_snowflake_id(),
            user_id=u.id,
            email="sales@bizs.dev",
        )
    )
    db_session.commit()
    t = _thread(db_session, u)
    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=t.id,
        user_id=u.id,
        direction="inbound",
        from_address="bob@example.com",
        to_address="sales@bizs.dev",
        subject="Hi",
        text_body="x",
        occurred_at=datetime.now(UTC),
    )
    db_session.add(inbound)
    db_session.commit()
    prior = [inbound]
    from_hdr, hint, dhint = resolve_outbound_from(db_session, u, prior, "", thread_mailbox_normalized="alice@bizs.dev")
    assert hint == "sales@bizs.dev"
    assert dhint is None
    assert from_hdr == "sales@bizs.dev"
