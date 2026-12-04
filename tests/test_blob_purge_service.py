"""Tests for blob purge service."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.maintenance.jobs.blob_purge import run_blob_purge
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _tombstone(
    sess,
    *,
    user_id: int,
    key: str | None = "bizs.dev/a/x.eml",
    mailbox: str = "alice@bizs.dev",
) -> DeletedMailMessage:
    row = DeletedMailMessage(
        id=generate_snowflake_id(),
        deletion_source="user_thread",
        original_message_id=generate_snowflake_id(),
        thread_id=generate_snowflake_id(),
        user_id=user_id,
        mailbox_normalized_address=mailbox,
        direction="inbound",
        from_address="x@y.com",
        to_address=mailbox,
        subject="S",
        occurred_at=datetime.now(UTC),
        r2_bucket="bucket" if key else None,
        r2_object_key=key,
    )
    sess.add(row)
    sess.commit()
    return row


def test_run_blob_purge_dry_run_counts(db_session):
    u = User(
        id=generate_snowflake_id(),
        email="alice@bizs.dev",
        name="A",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    _tombstone(db_session, user_id=u.id)
    _tombstone(db_session, user_id=u.id, key=None)

    result = run_blob_purge(db_session, user_id=u.id, dry_run=True)
    assert result["dry_run"] is True
    assert result["matched"] == 2
    assert result["with_blob"] == 1
    assert result["without_blob"] == 1


@patch("hysp_mail.features.maintenance.jobs.blob_purge.delete_object")
def test_run_blob_purge_apply_closes_without_blob(mock_delete, db_session):
    u = User(
        id=generate_snowflake_id(),
        email="alice@bizs.dev",
        name="A",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    row = _tombstone(db_session, user_id=u.id, key=None)

    result = run_blob_purge(db_session, user_id=u.id, dry_run=False)
    assert result["purged_keys"] == 0
    assert result["purged_rows"] == 1
    assert result["without_blob"] == 1
    mock_delete.assert_not_called()
    db_session.refresh(row)
    assert row.blob_purged_at is not None
    assert row.blob_purge_error is None

    again = run_blob_purge(db_session, user_id=u.id, dry_run=True)
    assert again["matched"] == 0


@patch("hysp_mail.features.maintenance.jobs.blob_purge.delete_object")
def test_run_blob_purge_apply_marks_purged(mock_delete, db_session):
    u = User(
        id=generate_snowflake_id(),
        email="alice@bizs.dev",
        name="A",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    _tombstone(db_session, user_id=u.id)

    result = run_blob_purge(db_session, user_id=u.id, dry_run=False)
    assert result["purged_keys"] == 1
    assert result["purged_rows"] == 1
    mock_delete.assert_called_once()


@patch("hysp_mail.features.maintenance.jobs.blob_purge.delete_object")
def test_run_blob_purge_skips_live_mail_reference(mock_delete, db_session):
    u = User(
        id=generate_snowflake_id(),
        email="alice@bizs.dev",
        name="A",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    db_session.add(u)
    key = "bizs.dev/a/x.eml"
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=generate_snowflake_id(),
            user_id=u.id,
            direction="inbound",
            from_address="x@y.com",
            to_address=u.email,
            text_body="hi",
            raw_size=1,
            has_attachments=False,
            occurred_at=datetime.now(UTC),
            r2_bucket="bucket",
            r2_object_key=key,
        )
    )
    db_session.commit()
    row = _tombstone(db_session, user_id=u.id, key=key)

    result = run_blob_purge(db_session, user_id=u.id, dry_run=False)
    assert result["purged_keys"] == 0
    assert result["skipped_live_reference"] == 1
    mock_delete.assert_not_called()
    db_session.refresh(row)
    assert row.blob_purged_at is None
    assert row.blob_purge_error == "skipped:live_mail_reference"


@patch("hysp_mail.features.maintenance.jobs.blob_purge.delete_object")
def test_run_blob_purge_dedupes_same_key(mock_delete, db_session):
    u = User(
        id=generate_snowflake_id(),
        email="alice@bizs.dev",
        name="A",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    _tombstone(db_session, user_id=u.id)
    _tombstone(db_session, user_id=u.id)

    result = run_blob_purge(db_session, user_id=u.id, dry_run=False)
    assert result["purged_keys"] == 1
    assert result["purged_rows"] == 2
    mock_delete.assert_called_once()
