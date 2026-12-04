"""Personal mail threads merge via RFC headers only within the same mailbox."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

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
from hysp_mail.processor.ingestion import _find_or_create_thread, _process_inbound_message
from hysp_mail.protocol.parse import ParsedEmail
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _user(sess, email: str = "hiram@bizs.dev") -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name="Hiram",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _alias(sess, user: User, email: str) -> None:
    sess.add(
        UserEmailAlias(
            id=generate_snowflake_id(),
            user_id=user.id,
            email=email,
        )
    )
    sess.commit()


def test_same_mailbox_merges_via_in_reply_to(db_session):
    user = _user(db_session)
    mb = get_or_create_mailbox_for_user(db_session, "hiram@bizs.dev", user.id)
    db_session.commit()

    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        mailbox_id=mb.id,
        subject="Hello",
        participants=["ext@example.com", "hiram@bizs.dev"],
        message_count=1,
    )
    db_session.add(thread)
    db_session.flush()
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=thread.id,
            user_id=user.id,
            mailbox_id=mb.id,
            direction="inbound",
            from_address="ext@example.com",
            to_address="hiram@bizs.dev",
            subject="Hello",
            message_id="<orig@example.com>",
            text_body="hi",
            occurred_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    merged = _find_or_create_thread(
        db_session,
        user_id=user.id,
        group_id=None,
        mailbox_id=mb.id,
        subject="Re: Hello",
        in_reply_to="<orig@example.com>",
        references=None,
        from_address="ext@example.com",
        to_address="hiram@bizs.dev",
    )

    assert merged.id == thread.id
    assert db_session.query(EmailThread).count() == 1


def test_cross_mailbox_does_not_merge_via_in_reply_to(db_session):
    user = _user(db_session)
    mb_primary = get_or_create_mailbox_for_user(db_session, "hiram@bizs.dev", user.id)
    _alias(db_session, user, "user@bizs.dev")
    mb_alias = get_or_create_mailbox_for_user(db_session, "user@bizs.dev", user.id)
    db_session.commit()

    alias_thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        mailbox_id=mb_alias.id,
        subject="Hello",
        participants=["ext@example.com", "user@bizs.dev"],
        message_count=1,
    )
    db_session.add(alias_thread)
    db_session.flush()
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=alias_thread.id,
            user_id=user.id,
            mailbox_id=mb_alias.id,
            direction="inbound",
            from_address="ext@example.com",
            to_address="user@bizs.dev",
            subject="Hello",
            message_id="<alias-inbound@example.com>",
            text_body="hi",
            occurred_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    primary_thread = _find_or_create_thread(
        db_session,
        user_id=user.id,
        group_id=None,
        mailbox_id=mb_primary.id,
        subject="Receive: Hello",
        in_reply_to="<alias-inbound@example.com>",
        references=None,
        from_address="user@bizs.dev",
        to_address="hiram@bizs.dev",
    )

    assert primary_thread.id != alias_thread.id
    assert primary_thread.mailbox_id == mb_primary.id
    assert db_session.query(EmailThread).count() == 2


@patch("hysp_mail.processor.ingestion._try_forward")
@patch("hysp_mail.processor.ingestion.fetch_eml")
@patch("hysp_mail.processor.ingestion.parse_eml")
def test_auto_forwarded_inbound_to_primary_gets_separate_thread(
    mock_parse,
    mock_fetch,
    mock_try_forward,
    db_session,
):
    user = _user(db_session)
    _alias(db_session, user, "user@bizs.dev")
    mb_alias = get_or_create_mailbox_for_user(db_session, "user@bizs.dev", user.id)
    mb_primary = get_or_create_mailbox_for_user(db_session, "hiram@bizs.dev", user.id)
    db_session.commit()

    alias_thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        mailbox_id=mb_alias.id,
        subject="Hello",
        participants=["inflab@bizs.dev", "user@bizs.dev"],
        message_count=2,
    )
    db_session.add(alias_thread)
    db_session.flush()
    outbound_mid = "<rule-outbound@example.com>"
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=alias_thread.id,
            user_id=user.id,
            mailbox_id=mb_alias.id,
            direction="outbound",
            from_address="user@bizs.dev",
            to_address="hiram@bizs.dev",
            subject="Receive: Hello",
            message_id=outbound_mid,
            text_body="summary",
            occurred_at=datetime.now(UTC),
        )
    )
    db_session.commit()

    mock_fetch.return_value = b"raw"
    mock_parse.return_value = ParsedEmail(
        text_body="summary",
        is_auto_forwarded=True,
        message_id_header="<rule-copy@example.com>",
        in_reply_to=outbound_mid,
    )

    result = _process_inbound_message(
        {
            "envelopeTo": "hiram@bizs.dev",
            "envelopeFrom": "user@bizs.dev",
            "subject": "Receive: Hello",
            "objectKey": "k.eml",
            "r2Bucket": "b",
            "rawSize": 100,
        },
        db_session,
    )

    assert result.mail_message_id is not None
    mock_try_forward.assert_not_called()

    copy = db_session.query(MailMessage).filter(MailMessage.id == result.mail_message_id).one()
    assert copy.direction == "inbound"
    assert copy.mailbox_id == mb_primary.id
    assert copy.thread_id != alias_thread.id

    primary_thread = db_session.query(EmailThread).filter(EmailThread.id == copy.thread_id).one()
    assert primary_thread.mailbox_id == mb_primary.id
    assert db_session.query(EmailThread).count() == 2
