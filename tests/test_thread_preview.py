"""Tests for thread list preview snippets."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import GROUP_ROLE_MEMBER, MailGroup, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.threads.preview import (
    PREVIEW_MAX_LEN,
    latest_preview_by_thread_id,
    preview_from_message,
    thread_has_attachments_by_thread_id,
)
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


def test_preview_from_message_prefers_plain_text():
    assert preview_from_message("  hello  world  ", None) == "hello world"


def test_preview_from_message_truncates():
    long_text = "a" * (PREVIEW_MAX_LEN + 50)
    out = preview_from_message(long_text, None)
    assert out is not None
    assert len(out) == PREVIEW_MAX_LEN + 1  # ellipsis
    assert out.endswith("…")


def test_preview_from_message_html_when_no_text():
    html = "<p>Hi <b>there</b></p>"
    out = preview_from_message("", html)
    assert out is not None
    assert "Hi" in out
    assert "there" in out


def test_latest_preview_by_thread_id_uses_most_recent(db_session):
    owner = _user(db_session, "o@x.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="g@x.dev",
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
            role=GROUP_ROLE_MEMBER,
        ),
    )
    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="Sub",
        participants=[],
        message_count=2,
        last_activity_at=datetime.now(UTC),
    )
    db_session.add(t)
    db_session.flush()
    t1 = datetime(2024, 1, 1, 12, 0, tzinfo=UTC)
    t2 = datetime(2024, 1, 2, 12, 0, tzinfo=UTC)
    db_session.add_all(
        [
            MailMessage(
                id=generate_snowflake_id(),
                thread_id=t.id,
                user_id=None,
                group_id=g.id,
                direction="inbound",
                from_address="a@b.c",
                to_address="g@x.dev",
                subject="Sub",
                text_body="older",
                occurred_at=t1,
            ),
            MailMessage(
                id=generate_snowflake_id(),
                thread_id=t.id,
                user_id=None,
                group_id=g.id,
                direction="inbound",
                from_address="a@b.c",
                to_address="g@x.dev",
                subject="Sub",
                text_body="newer text",
                occurred_at=t2,
            ),
        ],
    )
    db_session.commit()
    m = latest_preview_by_thread_id(db_session, [t.id])
    assert m[t.id] == "newer text"


def test_thread_has_attachments_by_thread_id(db_session):
    owner = _user(db_session, "att@x.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="att-g@x.dev",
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
            role=GROUP_ROLE_MEMBER,
        ),
    )
    with_att = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="With att",
        participants=[],
        message_count=1,
        last_activity_at=datetime.now(UTC),
    )
    without_att = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="No att",
        participants=[],
        message_count=1,
        last_activity_at=datetime.now(UTC),
    )
    db_session.add_all([with_att, without_att])
    db_session.flush()
    db_session.add_all(
        [
            MailMessage(
                id=generate_snowflake_id(),
                thread_id=with_att.id,
                user_id=None,
                group_id=g.id,
                direction="inbound",
                from_address="a@b.c",
                to_address="att-g@x.dev",
                subject="With att",
                text_body="hi",
                has_attachments=True,
                occurred_at=datetime.now(UTC),
            ),
            MailMessage(
                id=generate_snowflake_id(),
                thread_id=without_att.id,
                user_id=None,
                group_id=g.id,
                direction="inbound",
                from_address="a@b.c",
                to_address="att-g@x.dev",
                subject="No att",
                text_body="hi",
                has_attachments=False,
                occurred_at=datetime.now(UTC),
            ),
        ],
    )
    db_session.commit()
    m = thread_has_attachments_by_thread_id(db_session, [with_att.id, without_att.id])
    assert m[with_att.id] is True
    assert without_att.id not in m
