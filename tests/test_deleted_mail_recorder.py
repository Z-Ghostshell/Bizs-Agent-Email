"""Tests for deleted mail tombstone recorder."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.deleted_mail_message import DELETION_SOURCE_USER_THREAD, DeletedMailMessage
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.threads.tombstone_recorder import record_deleted_messages
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _user(sess) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="alice@bizs.dev",
        name="Alice",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def test_record_deleted_messages_snapshots_r2_fields(db_session):
    u = _user(db_session)
    mb = get_or_create_mailbox_for_user(db_session, u.email, u.id)
    db_session.commit()
    tid = generate_snowflake_id()
    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=tid,
        user_id=u.id,
        mailbox_id=mb.id,
        direction="inbound",
        from_address="x@y.com",
        to_address=u.email,
        subject="Hello",
        text_body="t",
        r2_bucket="bucket",
        r2_object_key="bizs.dev/alice/a.eml",
        raw_size=100,
        occurred_at=datetime.now(UTC),
    )
    db_session.add(msg)
    db_session.commit()

    n = record_deleted_messages(
        db_session,
        [msg],
        source=DELETION_SOURCE_USER_THREAD,
        deleted_by_user_id=u.id,
    )
    db_session.commit()

    assert n == 1
    row = db_session.query(DeletedMailMessage).one()
    assert row.original_message_id == msg.id
    assert row.mailbox_normalized_address == "alice@bizs.dev"
    assert row.r2_object_key == "bizs.dev/alice/a.eml"
    assert row.deletion_source == DELETION_SOURCE_USER_THREAD
