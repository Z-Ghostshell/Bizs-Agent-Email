"""Tests for tombstone lifecycle on EML sync restore."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.database.connection import Base
from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.features.threads.tombstone_lifecycle import (
    RESTORATION_SOURCE_EML_SYNC,
    mark_tombstones_restored_for_object,
    pending_purge_filter,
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


def _tombstone(**kwargs) -> DeletedMailMessage:
    defaults = {
        "id": generate_snowflake_id(),
        "deletion_source": "user_thread",
        "original_message_id": generate_snowflake_id(),
        "thread_id": generate_snowflake_id(),
        "user_id": generate_snowflake_id(),
        "direction": "inbound",
        "from_address": "a@x.com",
        "to_address": "b@bizs.dev",
        "subject": "S",
        "occurred_at": datetime.now(UTC),
        "r2_bucket": "bucket",
        "r2_object_key": "bizs.dev/b/x.eml",
    }
    defaults.update(kwargs)
    return DeletedMailMessage(**defaults)


def test_mark_tombstones_restored_for_object(db_session):
    row = _tombstone()
    db_session.add(row)
    db_session.commit()

    n = mark_tombstones_restored_for_object(
        db_session,
        bucket="bucket",
        object_key="bizs.dev/b/x.eml",
    )
    db_session.commit()
    db_session.refresh(row)

    assert n == 1
    assert row.restored_at is not None
    assert row.restoration_source == RESTORATION_SOURCE_EML_SYNC


def test_restored_tombstone_excluded_from_pending_purge(db_session):
    row = _tombstone(restored_at=datetime.now(UTC), restoration_source=RESTORATION_SOURCE_EML_SYNC)
    pending = _tombstone(r2_object_key="other.eml")
    db_session.add_all([row, pending])
    db_session.commit()

    count = pending_purge_filter(db_session.query(DeletedMailMessage)).count()
    assert count == 1
