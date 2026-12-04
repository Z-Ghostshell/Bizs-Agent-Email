"""Legacy maintenance must not import, overwrite, or delete managed content."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.config.settings import Settings
from hysp_mail.database.connection import Base
from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import ManagedMailInboundReceipt
from hysp_mail.features.maintenance.jobs.blob_purge import run_blob_purge
from hysp_mail.features.maintenance.jobs.inbound_backfill import (
    collect_all_mailbox_outbound_eml_keys,
    collect_all_r2_eml_keys,
    collect_outbound_keys_for_mailbox,
    collect_r2_keys_for_mailbox,
    execute_backfill_keys,
    plan_backfill_keys,
)
from hysp_mail.features.maintenance.jobs.orphans import collect_orphan_personal_thread_ids, prune_orphan_personal_threads
from hysp_mail.features.maintenance.jobs.outbound_backfill import delete_outbound_mail_by_r2_key, process_outbound_eml_backfill
from hysp_mail.utils.snowflake import generate_snowflake_id

LEGACY_INBOUND = "bizs.dev/alice/2026-09-01/sender/1788200000000/ordinary.eml"
LEGACY_OUTBOUND = "outbound/bizs.dev/alice/2026-09-01/recipient/1788200000000/ordinary.eml"
HISTORICAL_INBOUND = "bizs.app/alice/2026-09-01/sender@private/1788200000000/subject-secret.eml"
HISTORICAL_OUTBOUND = "outbound/bizs.app/alice/2026-09-01/recipient@private/1788200000000/subject-secret.eml"
MANAGED_KEY = "managed/111/222/inbound/333.eml"
RECEIPT_LEGACY_KEY = "bizs.dev/alice/2026-09-01/sender/1788200000000/inventory.eml"


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()
    engine.dispose()


def _message(db, key: str, *, direction: str = "inbound", managed: bool = False) -> MailMessage:
    thread = EmailThread(
        id=generate_snowflake_id(),
        is_managed=managed,
        managed_resource_id=111 if managed else None,
        managed_epoch_id=222 if managed else None,
        user_id=None if managed else generate_snowflake_id(),
        subject="private subject",
        participants=[],
        message_count=1,
    )
    db.add(thread)
    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        is_managed=managed,
        managed_resource_id=111 if managed else None,
        managed_epoch_id=222 if managed else None,
        managed_receipt_id=333 if managed and direction == "inbound" else None,
        user_id=thread.user_id,
        direction=direction,
        from_address="sender@example.com",
        to_address="alice@bizs.dev",
        subject="private subject",
        text_body="body",
        r2_object_key=key,
        r2_bucket="bucket",
        raw_size=4,
        occurred_at=datetime.now(UTC),
    )
    db.add(msg)
    db.commit()
    return msg


def _receipt(db, key: str) -> ManagedMailInboundReceipt:
    receipt = ManagedMailInboundReceipt(
        id=generate_snowflake_id(),
        resource_id=111,
        epoch_id=222,
        normalized_address="alice@bizs.app",
        registry_revision=1,
        storage_backend="r2",
        bucket="bucket",
        object_key=key,
        status="pending",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    db.add(receipt)
    db.commit()
    return receipt


def _tombstone(db, key: str) -> DeletedMailMessage:
    row = DeletedMailMessage(
        id=generate_snowflake_id(),
        deletion_source="user_thread",
        original_message_id=generate_snowflake_id(),
        thread_id=generate_snowflake_id(),
        user_id=generate_snowflake_id(),
        mailbox_normalized_address="alice@bizs.app",
        direction="inbound",
        from_address="sender@example.com",
        to_address="alice@bizs.app",
        subject="private subject",
        occurred_at=datetime.now(UTC),
        r2_bucket="bucket",
        r2_object_key=key,
    )
    db.add(row)
    db.commit()
    return row


@pytest.mark.parametrize("key", [HISTORICAL_INBOUND, HISTORICAL_OUTBOUND, MANAGED_KEY])
def test_backfill_quarantines_reserved_paths_before_overwrite(db, key):
    old = _message(db, key, direction="outbound" if key.startswith("outbound/") else "inbound")
    with (
        patch("hysp_mail.features.maintenance.jobs.inbound_backfill.delete_outbound_mail_by_r2_key") as outbound_delete,
        patch("hysp_mail.features.maintenance.jobs.inbound_backfill.delete_inbound_mail_by_r2_key") as inbound_delete,
        patch("hysp_mail.features.maintenance.jobs.inbound_backfill._process_inbound_message") as inbound_ingest,
        patch("hysp_mail.features.maintenance.jobs.inbound_backfill.process_outbound_eml_backfill") as outbound_ingest,
    ):
        dry_run = plan_backfill_keys(db, [key], overwrite=True)
        result = execute_backfill_keys(db, [key], "bucket", overwrite=True)
    outbound_delete.assert_not_called()
    inbound_delete.assert_not_called()
    inbound_ingest.assert_not_called()
    outbound_ingest.assert_not_called()
    assert db.query(MailMessage).filter(MailMessage.id == old.id).one()
    for entry in (dry_run["eml_entries"][0], result["eml_entries"][0]):
        assert entry == {
            "object_key": "[quarantined]",
            "direction": "outbound" if key.startswith("outbound/") else "inbound",
            "outcome": "quarantined",
            "stored_at_ms": None,
            "mail_message_id": None,
            "error": None,
        }
        assert "secret" not in str(entry)
    assert dry_run["overwritten"] == result["overwritten"] == 0
    assert result["skipped"] == 1


def test_receipt_inventory_blocks_legacy_path_before_any_ingest_or_overwrite(db):
    _receipt(db, RECEIPT_LEGACY_KEY)
    old = _message(db, RECEIPT_LEGACY_KEY)
    with (
        patch("hysp_mail.features.maintenance.jobs.inbound_backfill.delete_inbound_mail_by_r2_key") as delete,
        patch("hysp_mail.features.maintenance.jobs.inbound_backfill._process_inbound_message") as ingest,
    ):
        result = execute_backfill_keys(db, [RECEIPT_LEGACY_KEY], "bucket", overwrite=True)
    delete.assert_not_called()
    ingest.assert_not_called()
    assert db.query(MailMessage).filter(MailMessage.id == old.id).one()
    assert result["eml_entries"][0]["object_key"] == "[quarantined]"


def test_managed_row_on_legacy_path_blocks_backfill_even_without_receipt(db):
    managed = _message(db, LEGACY_INBOUND, managed=True)
    with patch("hysp_mail.features.maintenance.jobs.inbound_backfill.delete_inbound_mail_by_r2_key") as delete:
        result = execute_backfill_keys(db, [LEGACY_INBOUND], "bucket", overwrite=True)
    delete.assert_not_called()
    assert db.query(MailMessage).filter(MailMessage.id == managed.id).one()
    assert result["skipped"] == 1


def test_unrecognized_outbound_key_does_not_delete_before_parse(db):
    key = "outbound/unsupported.test/alice/2026-09-01/r/1788200000000/bad.eml"
    old = _message(db, key, direction="outbound")
    with patch("hysp_mail.features.maintenance.jobs.inbound_backfill.delete_outbound_mail_by_r2_key") as delete:
        result = execute_backfill_keys(db, [key], "bucket", overwrite=True)
    delete.assert_not_called()
    assert db.query(MailMessage).filter(MailMessage.id == old.id).one()
    assert result["overwritten"] == 0
    assert plan_backfill_keys(db, [key], overwrite=True)["overwritten"] == 0


@pytest.mark.parametrize("key", [HISTORICAL_OUTBOUND, MANAGED_KEY, RECEIPT_LEGACY_KEY, LEGACY_OUTBOUND])
def test_direct_outbound_delete_respects_protected_object(db, key):
    if key == RECEIPT_LEGACY_KEY:
        _receipt(db, key)
    old = _message(db, key, direction="outbound")
    deleted = delete_outbound_mail_by_r2_key(db, key)
    protected = key in {MANAGED_KEY, RECEIPT_LEGACY_KEY}
    assert deleted is not protected
    assert bool(db.query(MailMessage).filter(MailMessage.id == old.id).first()) is protected


def test_direct_outbound_import_rejects_historical_key_before_fetch(db):
    with patch("hysp_mail.features.maintenance.jobs.outbound_backfill.fetch_eml") as fetch:
        assert process_outbound_eml_backfill(db, bucket="bucket", object_key=HISTORICAL_OUTBOUND).mail_message_id is None
    fetch.assert_not_called()


def test_discovery_ignores_managed_and_historical_paths(db):
    with patch("hysp_mail.features.maintenance.jobs.inbound_backfill.list_object_keys") as list_keys:
        list_keys.return_value = [LEGACY_INBOUND, LEGACY_OUTBOUND, HISTORICAL_INBOUND, HISTORICAL_OUTBOUND, MANAGED_KEY]
        assert collect_all_r2_eml_keys("bucket") == [LEGACY_INBOUND, HISTORICAL_INBOUND]
        assert collect_all_mailbox_outbound_eml_keys("bucket") == [LEGACY_OUTBOUND, HISTORICAL_OUTBOUND]
    with patch("hysp_mail.features.maintenance.jobs.inbound_backfill.list_object_keys") as list_keys:
        list_keys.side_effect = lambda _bucket, prefix: {
            "bizs.app/alice/": [HISTORICAL_INBOUND],
            "outbound/bizs.app/alice/": [HISTORICAL_OUTBOUND],
        }.get(prefix, [])
        assert collect_r2_keys_for_mailbox("bucket", "alice@bizs.app", since=None, until=None) == [HISTORICAL_INBOUND]
        assert collect_outbound_keys_for_mailbox("bucket", "alice@bizs.app", since=None, until=None) == [HISTORICAL_OUTBOUND]


def test_orphan_prune_preserves_managed_threads(db):
    managed = _message(db, MANAGED_KEY, managed=True)
    orphan = _message(db, LEGACY_INBOUND)
    assert collect_orphan_personal_thread_ids(db) == [orphan.thread_id]
    dry_run = prune_orphan_personal_threads(db, dry_run=True)
    assert dry_run["would_delete_threads"] == dry_run["would_delete_messages"] == 1
    applied = prune_orphan_personal_threads(db, dry_run=False)
    assert applied["deleted_threads"] == applied["deleted_messages"] == 1
    assert db.query(EmailThread).filter(EmailThread.id == managed.thread_id).one()
    assert db.query(MailMessage).filter(MailMessage.id == managed.id).one()


@pytest.mark.parametrize("key", [MANAGED_KEY, RECEIPT_LEGACY_KEY])
def test_blob_purge_never_deletes_reserved_or_inventory_objects(db, key):
    if key == RECEIPT_LEGACY_KEY:
        _receipt(db, key)
    row = _tombstone(db, key)
    with patch("hysp_mail.features.maintenance.jobs.blob_purge.delete_object") as delete:
        dry_run = run_blob_purge(db, dry_run=True)
        applied = run_blob_purge(db, dry_run=False)
    delete.assert_not_called()
    assert dry_run["skipped_protected"] == applied["skipped_protected"] == 1
    assert applied["purged_keys"] == applied["purged_rows"] == 0
    assert applied["sample"][0]["subject"] is None
    assert applied["sample"][0]["mailbox"] is None
    assert applied["sample"][0]["r2_object_key"] == "[quarantined]"
    assert row.blob_purged_at is None
    assert row.blob_purge_error == "skipped:managed_mail_inventory"


def test_ordinary_legacy_backfill_remains_available(db):
    with patch("hysp_mail.features.maintenance.jobs.inbound_backfill._process_inbound_message") as ingest:
        ingest.return_value = SimpleNamespace(mail_message_id=None)
        result = execute_backfill_keys(db, [LEGACY_INBOUND], "bucket", overwrite=False, settings=Settings())
    ingest.assert_called_once()
    assert result["skipped"] == 1
    assert result["eml_entries"][0]["object_key"] == LEGACY_INBOUND
