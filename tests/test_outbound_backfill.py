"""Tests for outbound EML backfill import."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.database.models.mail_message import OUTBOUND_SOURCE_SMART_RULE, MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.mailing.eml import build_outbound_eml
from hysp_mail.features.maintenance.jobs.outbound_backfill import process_outbound_eml_backfill
from hysp_mail.features.threads.tombstone_lifecycle import RESTORATION_SOURCE_EML_SYNC
from hysp_mail.utils.snowflake import generate_snowflake_id

OUTBOUND_KEY = "outbound/bizs.dev/hiram/2026-07-04/recipient_at_example.com/1783713600000/re-project-a1b2c3d4.eml"
OUTBOUND_KEY_GMAIL = "outbound/bizs.dev/hiram/2026-07-04/user_at_gmail.com/1783155225577/test2-send-email-store-in-r2-1663301e.eml"
OUTBOUND_KEY_BIZS = "outbound/bizs.dev/hiram/2026-07-04/user_at_bizs.dev/1783155402826/test3-store-send-email-to-r2-e0bbb95e.eml"


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    sess = Session()
    yield sess
    sess.close()


def _user(sess) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="hiram@bizs.dev",
        name="Hiram",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    return u


def _outbound_eml_bytes() -> bytes:
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    return build_outbound_eml(
        from_addr="hiram@bizs.dev",
        to="recipient@example.com",
        subject="Re: Project",
        text="hello outbound",
        message_id="<out-backfill@test>",
        occurred_at=when,
    )


@patch("hysp_mail.features.maintenance.jobs.outbound_backfill.fetch_eml")
def test_process_outbound_eml_backfill_creates_row(mock_fetch, db_session):
    _user(db_session)
    mock_fetch.return_value = _outbound_eml_bytes()

    result = process_outbound_eml_backfill(
        db_session,
        bucket="bucket",
        object_key=OUTBOUND_KEY,
    )

    assert result.mail_message_id is not None
    msg = db_session.query(MailMessage).filter(MailMessage.id == result.mail_message_id).one()
    assert msg.direction == "outbound"
    assert msg.r2_object_key == OUTBOUND_KEY
    assert msg.text_body == "hello outbound"
    assert msg.resend_id is None
    assert msg.outbound_source is None


@patch("hysp_mail.features.maintenance.jobs.outbound_backfill.fetch_eml")
def test_process_outbound_eml_backfill_rule_sendto_sets_source(mock_fetch, db_session):
    _user(db_session)
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    mock_fetch.return_value = build_outbound_eml(
        from_addr="hiram@bizs.dev",
        to="notify@ext.com",
        subject="Alert",
        text="Receive: Hello",
        message_id="<rule-sendto-backfill@test>",
        occurred_at=when,
        headers={"X-Hysp-Rule-Sendto": "hysp-mail"},
    )

    result = process_outbound_eml_backfill(
        db_session,
        bucket="bucket",
        object_key=OUTBOUND_KEY,
    )

    assert result.mail_message_id is not None
    msg = db_session.query(MailMessage).filter(MailMessage.id == result.mail_message_id).one()
    assert msg.outbound_source == OUTBOUND_SOURCE_SMART_RULE
    assert msg.outbound_source_label is None


@patch("hysp_mail.features.maintenance.jobs.outbound_backfill.fetch_eml")
def test_process_outbound_eml_backfill_rule_reply_sets_source(mock_fetch, db_session):
    _user(db_session)
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    mock_fetch.return_value = build_outbound_eml(
        from_addr="hiram@bizs.dev",
        to="sender@ext.com",
        subject="Re: Project",
        text="Auto reply body",
        message_id="<rule-reply-backfill@test>",
        occurred_at=when,
        headers={"X-Hysp-Rule-Reply": "hysp-mail"},
    )

    result = process_outbound_eml_backfill(
        db_session,
        bucket="bucket",
        object_key=OUTBOUND_KEY,
    )

    assert result.mail_message_id is not None
    msg = db_session.query(MailMessage).filter(MailMessage.id == result.mail_message_id).one()
    assert msg.outbound_source == OUTBOUND_SOURCE_SMART_RULE
    assert msg.outbound_source_label is None


@patch("hysp_mail.features.maintenance.jobs.outbound_backfill.fetch_eml")
def test_process_outbound_eml_backfill_marks_tombstone_restored(mock_fetch, db_session):
    u = _user(db_session)
    mock_fetch.return_value = _outbound_eml_bytes()
    tomb = DeletedMailMessage(
        id=generate_snowflake_id(),
        deletion_source="user_thread",
        original_message_id=generate_snowflake_id(),
        thread_id=generate_snowflake_id(),
        user_id=u.id,
        direction="outbound",
        from_address="hiram@bizs.dev",
        to_address="recipient@example.com",
        subject="Re: Project",
        occurred_at=datetime.now(UTC),
        r2_bucket="bucket",
        r2_object_key=OUTBOUND_KEY,
    )
    db_session.add(tomb)
    db_session.commit()

    process_outbound_eml_backfill(db_session, bucket="bucket", object_key=OUTBOUND_KEY)
    db_session.refresh(tomb)
    assert tomb.restored_at is not None
    assert tomb.restoration_source == RESTORATION_SOURCE_EML_SYNC


def _duplicate_message_id_eml(*, to: str, subject: str) -> bytes:
    when = datetime(2026, 7, 4, 12, 0, 0, tzinfo=UTC)
    return build_outbound_eml(
        from_addr="hiram@bizs.dev",
        to=to,
        subject=subject,
        text="body",
        message_id="<outbound@bizs.dev>",
        occurred_at=when,
    )


@patch("hysp_mail.features.maintenance.jobs.outbound_backfill.fetch_eml")
def test_process_outbound_eml_backfill_duplicate_message_id_imports_both(mock_fetch, db_session):
    """Two outbound blobs with the same Message-ID must not delete each other."""
    _user(db_session)
    eml_by_key = {
        OUTBOUND_KEY_GMAIL: _duplicate_message_id_eml(to="user@gmail.com", subject="test2"),
        OUTBOUND_KEY_BIZS: _duplicate_message_id_eml(to="user@bizs.dev", subject="test3"),
    }
    mock_fetch.side_effect = lambda _bucket, key: eml_by_key[key]

    first = process_outbound_eml_backfill(db_session, bucket="bucket", object_key=OUTBOUND_KEY_GMAIL)
    second = process_outbound_eml_backfill(
        db_session,
        bucket="bucket",
        object_key=OUTBOUND_KEY_BIZS,
        overwrite=True,
    )

    assert first.mail_message_id is not None
    assert second.mail_message_id is not None
    rows = db_session.query(MailMessage).filter(MailMessage.direction == "outbound").order_by(MailMessage.r2_object_key.asc()).all()
    assert len(rows) == 2
    by_key = {r.r2_object_key: r for r in rows}
    assert set(by_key) == {OUTBOUND_KEY_GMAIL, OUTBOUND_KEY_BIZS}
    assert by_key[OUTBOUND_KEY_GMAIL].to_address == "user@gmail.com"
    assert by_key[OUTBOUND_KEY_GMAIL].message_id == "<outbound@bizs.dev>"
    assert by_key[OUTBOUND_KEY_BIZS].message_id != "<outbound@bizs.dev>"
    assert by_key[OUTBOUND_KEY_BIZS].message_id.startswith("<outbound+by-key-")
