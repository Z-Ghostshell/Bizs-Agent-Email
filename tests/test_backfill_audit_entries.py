"""Tests for per-EML audit entries in backfill results."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.maintenance.jobs.inbound_backfill import backfill_result_for_api, plan_backfill_keys
from hysp_mail.utils.snowflake import generate_snowflake_id

KEY_A = "bizs.dev/hiram/2026-03-22/sender/1774180800000/a.eml"
KEY_B = "bizs.dev/hiram/2026-04-01/sender/1775044800000/b.eml"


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


def test_plan_backfill_keys_eml_entries_and_sample(db_session):
    db_session.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=generate_snowflake_id(),
            user_id=generate_snowflake_id(),
            direction="inbound",
            from_address="a@example.com",
            to_address="hiram@bizs.dev",
            text_body="x",
            raw_size=1,
            has_attachments=False,
            occurred_at=datetime.now(UTC),
            r2_object_key=KEY_A,
            r2_bucket="b",
        )
    )
    db_session.commit()

    result = plan_backfill_keys(db_session, [KEY_A, KEY_B], overwrite=False)
    assert result["eml_total"] == 2
    assert len(result["eml_entries"]) == 2
    assert len(result["sample"]) == 2
    assert result["eml_entries_capped"] is False

    outcomes = {e["object_key"]: e["outcome"] for e in result["eml_entries"]}
    assert outcomes[KEY_A] == "would_skip"
    assert outcomes[KEY_B] == "would_ingest"

    for entry in result["eml_entries"]:
        assert entry["direction"] == "inbound"
        assert entry["stored_at_ms"] is not None


def test_backfill_result_for_api_strips_eml_entries():
    payload = {
        "scanned": 2,
        "ingested": 1,
        "skipped": 1,
        "errors": 0,
        "eml_total": 2,
        "sample": [{"object_key": "k", "direction": "inbound", "outcome": "would_ingest"}],
        "eml_entries": [{"object_key": "k", "direction": "inbound", "outcome": "would_ingest"}],
    }
    api = backfill_result_for_api(payload)
    assert "eml_entries" not in api
    assert api["eml_total"] == 2
    assert len(api["sample"]) == 1
