"""Integration tests for EML-as-truth lifecycle (sync restore + purge guard)."""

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
from hysp_mail.database.models.user import User
from hysp_mail.features.maintenance.jobs.blob_purge import run_blob_purge
from hysp_mail.features.maintenance.jobs.inbound_backfill import execute_backfill_keys
from hysp_mail.utils.snowflake import generate_snowflake_id

INBOUND_KEY = "bizs.dev/hiram/2026-03-22/sender/1774180800000/a.eml"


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


@patch("hysp_mail.processor.ingestion._process_inbound_message")
def test_backfill_inbound_marks_tombstone_restored(mock_ingest, db_session):
    u = _user(db_session)
    tomb = DeletedMailMessage(
        id=generate_snowflake_id(),
        deletion_source="user_thread",
        original_message_id=generate_snowflake_id(),
        thread_id=generate_snowflake_id(),
        user_id=u.id,
        direction="inbound",
        from_address="a@example.com",
        to_address=u.email,
        subject="Hi",
        occurred_at=datetime.now(UTC),
        r2_bucket="bucket",
        r2_object_key=INBOUND_KEY,
    )
    db_session.add(tomb)
    db_session.commit()

    from hysp_mail.processor.ingestion import IngestResult

    mock_ingest.return_value = IngestResult(generate_snowflake_id(), False)

    result = execute_backfill_keys(db_session, [INBOUND_KEY], "bucket", overwrite=False)
    assert result["inbound_ingested"] == 1
    db_session.refresh(tomb)
    assert tomb.restored_at is not None


def test_restored_tombstone_not_in_purge_queue(db_session):
    u = _user(db_session)
    tomb = DeletedMailMessage(
        id=generate_snowflake_id(),
        deletion_source="user_thread",
        original_message_id=generate_snowflake_id(),
        thread_id=generate_snowflake_id(),
        user_id=u.id,
        direction="inbound",
        from_address="a@example.com",
        to_address=u.email,
        subject="Hi",
        occurred_at=datetime.now(UTC),
        r2_bucket="bucket",
        r2_object_key=INBOUND_KEY,
        restored_at=datetime.now(UTC),
        restoration_source="eml_sync",
    )
    pending = DeletedMailMessage(
        id=generate_snowflake_id(),
        deletion_source="user_thread",
        original_message_id=generate_snowflake_id(),
        thread_id=generate_snowflake_id(),
        user_id=u.id,
        direction="inbound",
        from_address="a@example.com",
        to_address=u.email,
        subject="Other",
        occurred_at=datetime.now(UTC),
        r2_bucket="bucket",
        r2_object_key="bizs.dev/hiram/other.eml",
    )
    db_session.add_all([tomb, pending])
    db_session.commit()

    dry = run_blob_purge(db_session, user_id=u.id, dry_run=True)
    assert dry["matched"] == 1
