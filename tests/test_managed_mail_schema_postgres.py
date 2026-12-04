"""PostgreSQL schema tests for Stage 2 managed-mail receipts and epoch isolation."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import hysp_mail.database.models  # noqa: F401
from alembic import command
from hysp_mail.database.connection import Base
from hysp_mail.database.models.managed_mail import ManagedMailInboundReceipt
from hysp_mail.utils.snowflake import generate_snowflake_id

pytestmark = pytest.mark.integration


@pytest.fixture
def schema_db(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Engine, Config]]:
    raw_url = os.environ.get("HYSP_MAIL_TEST_POSTGRES_URL")
    if not raw_url:
        pytest.skip("set HYSP_MAIL_TEST_POSTGRES_URL to run PostgreSQL schema tests")
    url = make_url(raw_url)
    if url.get_backend_name() != "postgresql" or url.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("HYSP_MAIL_TEST_POSTGRES_URL must point to a local PostgreSQL test database")
    url = url.set(drivername="postgresql+psycopg2").difference_update_query(["options"])
    schema = f"managed_mail_schema_test_{uuid.uuid4().hex}"
    admin_engine = create_engine(url, poolclass=NullPool)
    scoped_url = url.update_query_dict({"options": f"-csearch_path={schema} -cstatement_timeout=15000"})
    engine = create_engine(scoped_url, poolclass=NullPool)
    project_root = Path(__file__).resolve().parents[1]
    config = Config(project_root / "alembic.ini")
    config.set_main_option("script_location", str(project_root / "alembic"))
    rendered_url = scoped_url.render_as_string(hide_password=False)
    config.set_main_option("sqlalchemy.url", rendered_url.replace("%", "%%"))
    monkeypatch.setenv("DATABASE_URL", rendered_url)
    created = False
    try:
        with admin_engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        command.upgrade(config, "hysp026")
        yield engine, config
    finally:
        if created:
            with admin_engine.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()
        admin_engine.dispose()


def _create_epochs(engine: Engine) -> tuple[int, int, int, int]:
    """Insert minimal independent managed resources and three ownership epochs."""
    resource_a, resource_b = generate_snowflake_id(), generate_snowflake_id()
    epoch_a, epoch_b, epoch_a_next = generate_snowflake_id(), generate_snowflake_id(), generate_snowflake_id()
    identity_id, claim_a, claim_b = generate_snowflake_id(), generate_snowflake_id(), generate_snowflake_id()
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO platform_service_identities
                       (id, name, credential_hash, credential_prefix, allowed_domain, environment)
                       VALUES (:id, 'schema-identity', :hash, 'schema-', 'bizs.app', 'test')"""
            ),
            {"id": identity_id, "hash": "1" * 64},
        )
        for resource, epoch, claim, address in (
            (resource_a, epoch_a, claim_a, "schema-a@bizs.app"),
            (resource_b, epoch_b, claim_b, "schema-b@bizs.app"),
        ):
            connection.execute(
                text(
                    """INSERT INTO address_claims
                           (id, service_identity_id, normalized_address, local_part, domain, organization_ref,
                            beneficiary_ref, status, policy_version, review_class)
                           VALUES (:id, :identity, :address, 'schema', 'bizs.app', 'org', 'person',
                                   'approved', 'v1', 'ordinary')"""
                ),
                {"id": claim, "identity": identity_id, "address": address},
            )
            connection.execute(
                text(
                    """INSERT INTO address_registry
                           (normalized_address, state, address_kind, owner_kind, owner_ref, policy_version)
                           VALUES (:address, 'assigned', 'managed', 'managed_mailbox', :resource_ref, 'v1')"""
                ),
                {"address": address, "resource_ref": str(resource)},
            )
            connection.execute(
                text(
                    """INSERT INTO managed_mail_resources
                           (id, service_identity_id, platform_resource_ref, normalized_address,
                            provisioning_claim_id, organization_ref, beneficiary_ref, lifecycle_state)
                           VALUES (:id, :identity, :ref, :address, :claim, 'org', 'person', 'active')"""
                ),
                {"id": resource, "identity": identity_id, "ref": f"resource_{resource}", "address": address, "claim": claim},
            )
            connection.execute(
                text(
                    """INSERT INTO managed_mail_epochs (id, resource_id, epoch_number, beneficiary_ref, state, opened_at)
                           VALUES (:epoch, :resource, 1, 'person', 'sealed', now())"""
                ),
                {"epoch": epoch, "resource": resource},
            )
        connection.execute(
            text(
                """INSERT INTO managed_mail_epochs (id, resource_id, epoch_number, beneficiary_ref, state, opened_at)
                       VALUES (:epoch, :resource, 2, 'person2', 'active', now())"""
            ),
            {"epoch": epoch_a_next, "resource": resource_a},
        )
    return resource_a, epoch_a, resource_b, epoch_b


def _insert_receipt(engine: Engine, *, resource: int, epoch: int, receipt: int, object_key: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO managed_mail_inbound_receipts
                       (id, resource_id, epoch_id, normalized_address, registry_revision,
                        storage_backend, bucket, object_key, expires_at)
                       VALUES (:id, :resource, :epoch, 'schema-a@bizs.app', 1,
                               'r2', 'inbound', :key, now() + interval '1 hour')"""
            ),
            {"id": receipt, "resource": resource, "epoch": epoch, "key": object_key},
        )


def _insert_thread(engine: Engine, *, resource: int, epoch: int) -> int:
    thread = generate_snowflake_id()
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO email_threads
                       (id, is_managed, managed_resource_id, managed_epoch_id, subject, participants, message_count, status)
                       VALUES (:id, true, :resource, :epoch, 'subject', '[]', 0, 'active')"""
            ),
            {"id": thread, "resource": resource, "epoch": epoch},
        )
    return thread


def _insert_message(engine: Engine, *, thread: int, resource: int | None, epoch: int | None, receipt: int | None) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO mail_messages
                       (id, thread_id, is_managed, managed_resource_id, managed_epoch_id, managed_receipt_id,
                        direction, from_address, to_address, text_body, raw_size, has_attachments, occurred_at)
                       VALUES (:id, :thread, true, :resource, :epoch, :receipt,
                               'inbound', 'external@example.com', 'schema-a@bizs.app', 'content', 7, false, now())"""
            ),
            {"id": generate_snowflake_id(), "thread": thread, "resource": resource, "epoch": epoch, "receipt": receipt},
        )


def test_hysp027_schema_and_legacy_rows_survive(schema_db: tuple[Engine, Config]) -> None:
    engine, config = schema_db
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO email_threads (id, subject, participants, message_count, status) VALUES (1, 'legacy', '[]', 0, 'active')")
        )
        connection.execute(
            text(
                """INSERT INTO mail_messages
                       (id, thread_id, direction, from_address, to_address, text_body, raw_size, has_attachments, occurred_at)
                       VALUES (2, 1, 'inbound', 'legacy@example.com', 'recipient@example.com', '', 0, false, now())"""
            )
        )
    command.upgrade(config, "hysp027")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT is_managed, managed_resource_id, managed_epoch_id FROM email_threads WHERE id = 1")).one() == (
            False,
            None,
            None,
        )
        assert connection.execute(
            text("SELECT is_managed, managed_resource_id, managed_epoch_id, managed_receipt_id FROM mail_messages WHERE id = 2")
        ).one() == (False, None, None, None)
        inspector = inspect(connection)
        assert {"resource_id", "epoch_id", "storage_backend", "bucket", "object_key", "expires_at"} <= {
            column["name"] for column in inspector.get_columns("managed_mail_inbound_receipts")
        }
        assert {"write_state", "physical_account"}.isdisjoint(column["name"] for column in inspector.get_columns("managed_mail_inbound_receipts"))
        assert {"resource_id", "epoch_id", "purged_at", "receipt_count", "message_count", "thread_count", "object_count"} <= {
            column["name"] for column in inspector.get_columns("managed_mail_purge_watermarks")
        }
        assert "physical_accounts_verified" not in {column["name"] for column in inspector.get_columns("managed_mail_purge_watermarks")}
    command.downgrade(config, "hysp026")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM mail_messages WHERE id = 2")) == 1
        assert "managed_receipt_id" not in {column["name"] for column in inspect(connection).get_columns("mail_messages")}


def test_hysp027_to_head_preserves_historical_rows_and_matches_metadata(schema_db: tuple[Engine, Config]) -> None:
    engine, config = schema_db
    command.upgrade(config, "hysp027")
    resource, epoch, purged_resource, purged_epoch = _create_epochs(engine)
    receipt = generate_snowflake_id()
    _insert_receipt(engine, resource=resource, epoch=epoch, receipt=receipt, object_key=f"managed/{receipt}.eml")
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO managed_mail_purge_watermarks
                       (resource_id, epoch_id, purged_at, receipt_count, message_count, thread_count, object_count)
                       VALUES (:resource, :epoch, now(), 1, 0, 0, 1)"""
            ),
            {"resource": purged_resource, "epoch": purged_epoch},
        )
        connection.execute(
            text(
                """INSERT INTO managed_mail_commands
                       (service_identity_id, operation_id, command_kind, target_ref, request_hash, resource_id, actor_ref)
                       SELECT service_identity_id, 'historical-mark', 'message.mark', 'historical-message', :hash, id, 'schema-test'
                       FROM managed_mail_resources WHERE id = :resource"""
            ),
            {"resource": resource, "hash": "2" * 64},
        )

    command.upgrade(config, "hysp028")
    with engine.connect() as connection:
        assert "sso_revocation_version" in {column["name"] for column in inspect(connection).get_columns("managed_mail_resources")}
        assert {"managed_mail_sso_exchanges", "managed_mail_web_sessions"} <= set(inspect(connection).get_table_names())
    command.upgrade(config, "hysp029")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT storage_targets_initialized FROM managed_mail_epochs WHERE id = :id"), {"id": epoch}) is False
        assert connection.scalar(text("SELECT count(*) FROM managed_mail_epoch_storage_targets")) == 0
    command.upgrade(config, "hysp030")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT physical_targets_initialized FROM managed_mail_epochs WHERE id = :id"), {"id": epoch}) is False
        assert connection.scalar(text("SELECT physical_account FROM managed_mail_inbound_receipts WHERE id = :id"), {"id": receipt}) is None
        assert (
            connection.scalar(text("SELECT physical_accounts_verified FROM managed_mail_purge_watermarks WHERE epoch_id = :id"), {"id": purged_epoch})
            is False
        )
        assert connection.scalar(text("SELECT count(*) FROM managed_mail_epoch_physical_targets")) == 0
    command.upgrade(config, "hysp031")
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT write_state, write_admitted_at, write_completed_at FROM managed_mail_inbound_receipts WHERE id = :id"),
            {"id": receipt},
        ).one() == ("legacy_unknown", None, None)
    command.upgrade(config, "head")  # hysp032 preserves unbound marks; hysp033 adds durable operation inventories.
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT epoch_id FROM managed_mail_commands WHERE operation_id = 'historical-mark'")) is None
        assert connection.scalar(text("SELECT count(*) FROM managed_mail_inbound_receipts WHERE id = :id"), {"id": receipt}) == 1
        watermark_columns = {column["name"] for column in inspect(connection).get_columns("managed_mail_purge_watermarks")}
        assert "physical_accounts_verified" in watermark_columns
        assert {"object_key", "bucket", "physical_account"}.isdisjoint(watermark_columns)
        for table_name in (
            "managed_mail_resources",
            "managed_mail_epochs",
            "managed_mail_epoch_storage_targets",
            "managed_mail_epoch_physical_targets",
            "managed_mail_inbound_receipts",
            "managed_mail_purge_watermarks",
            "managed_mail_commands",
            "managed_mail_sso_exchanges",
            "managed_mail_web_sessions",
            "managed_outbound_operations",
            "managed_export_operations",
            "managed_export_handoffs",
            "managed_mail_outbox",
            "managed_mail_content_revisions",
            "email_threads",
            "mail_messages",
        ):
            expected = {column.name for column in Base.metadata.tables[table_name].columns}
            actual = {column["name"] for column in inspect(connection).get_columns(table_name)}
            assert expected <= actual, (table_name, expected - actual)
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                text(
                    """INSERT INTO managed_mail_commands
                           (service_identity_id, operation_id, command_kind, target_ref, request_hash, resource_id, actor_ref)
                           SELECT service_identity_id, 'new-unbound-mark', 'message.mark', 'new-message', :hash, id, 'schema-test'
                           FROM managed_mail_resources WHERE id = :resource"""
                ),
                {"resource": resource, "hash": "3" * 64},
            )


def test_hysp033_enforces_outbound_content_purge_and_export_expiry(schema_db: tuple[Engine, Config]) -> None:
    engine, config = schema_db
    command.upgrade(config, "head")
    resource, epoch, _, _ = _create_epochs(engine)
    identity = generate_snowflake_id()
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO platform_service_identities
                       (id, name, credential_hash, credential_prefix, allowed_domain, environment)
                       VALUES (:id, 'stage3-identity', :hash, 'stage3-', 'bizs.app', 'test')"""
            ),
            {"id": identity, "hash": "a" * 64},
        )
        connection.execute(
            text(
                """INSERT INTO managed_outbound_operations
                       (service_identity_id, operation_id, resource_id, epoch_id, kind, client_intent_hash,
                        policy_version, policy_snapshot, provider_idempotency_key, provider_window_ends_at,
                        encryption_version, key_version, nonce, wrapped_dek, ciphertext, status)
                       VALUES (:identity, 'stage3-op', :resource, :epoch, 'send', :hash, 'v1', '{}',
                               'stage3-idem', now() + interval '24 hours', 'aes-256-gcm-v1', '1',
                               :nonce, :dek, :ciphertext, 'review_required')"""
            ),
            {
                "identity": identity,
                "resource": resource,
                "epoch": epoch,
                "hash": "b" * 64,
                "nonce": b"n" * 12,
                "dek": b"wrapped",
                "ciphertext": b"encrypted",
            },
        )
    with pytest.raises(IntegrityError, match="ck_managed_outbound_ciphertext"):
        with engine.begin() as connection:
            connection.execute(text("UPDATE managed_outbound_operations SET ciphertext = NULL WHERE operation_id = 'stage3-op'"))
    with engine.begin() as connection:
        connection.execute(
            text(
                """UPDATE managed_outbound_operations
                       SET ciphertext = NULL, nonce = NULL, wrapped_dek = NULL, content_purged_at = now()
                       WHERE operation_id = 'stage3-op'"""
            )
        )
        assert connection.execute(
            text("SELECT status, ciphertext, content_purged_at IS NOT NULL FROM managed_outbound_operations WHERE operation_id = 'stage3-op'")
        ).one() == ("review_required", None, True)
    with pytest.raises(IntegrityError, match="ck_managed_outbound_ciphertext"):
        with engine.begin() as connection:
            connection.execute(text("UPDATE managed_outbound_operations SET status = 'dispatching' WHERE operation_id = 'stage3-op'"))

    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO managed_export_operations
                       (service_identity_id, operation_id, resource_id, epoch_id, client_intent_hash,
                        caller_hash, recipient_key_fingerprint, content_revision, byte_limit, status,
                        wrapped_dek, recipient_wrapped_dek, expires_at)
                       VALUES (:identity, 'stage3-export', :resource, :epoch, :hash, :hash, :hash,
                               1, 4096, 'failed', :dek, :dek, now() + interval '1 hour')"""
            ),
            {"identity": identity, "resource": resource, "epoch": epoch, "hash": "a" * 64, "dek": b"wrapped"},
        )
    with pytest.raises(IntegrityError, match="ck_managed_export_expired_key"):
        with engine.begin() as connection:
            connection.execute(text("UPDATE managed_export_operations SET status = 'expired' WHERE operation_id = 'stage3-export'"))
    with engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE managed_export_operations SET status = 'expired', wrapped_dek = NULL, "
                "recipient_wrapped_dek = NULL WHERE operation_id = 'stage3-export'"
            )
        )
    with pytest.raises(RuntimeError, match="Refusing to discard"):
        command.downgrade(config, "hysp032")


def test_schema_rejects_cross_epoch_and_mixed_thread_references(schema_db: tuple[Engine, Config]) -> None:
    engine, config = schema_db
    command.upgrade(config, "hysp027")
    resource_a, epoch_a, resource_b, epoch_b = _create_epochs(engine)
    receipt_id = generate_snowflake_id()
    _insert_receipt(engine, resource=resource_a, epoch=epoch_a, receipt=receipt_id, object_key=f"managed/{receipt_id}.eml")
    thread_a = _insert_thread(engine, resource=resource_a, epoch=epoch_a)
    thread_b = _insert_thread(engine, resource=resource_b, epoch=epoch_b)
    _insert_message(engine, thread=thread_a, resource=resource_a, epoch=epoch_a, receipt=receipt_id)
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM mail_messages WHERE managed_receipt_id = :id"), {"id": receipt_id}) == 1

    with pytest.raises(IntegrityError):
        _insert_receipt(engine, resource=resource_b, epoch=epoch_a, receipt=generate_snowflake_id(), object_key="wrong-epoch")
    with pytest.raises(IntegrityError):
        _insert_receipt(engine, resource=resource_a, epoch=epoch_a, receipt=generate_snowflake_id(), object_key=f"managed/{receipt_id}.eml")
    with pytest.raises(IntegrityError):
        _insert_thread(engine, resource=resource_a, epoch=epoch_b)
    with pytest.raises(IntegrityError):
        _insert_message(engine, thread=thread_b, resource=resource_a, epoch=epoch_a, receipt=generate_snowflake_id())
    with pytest.raises(IntegrityError):
        _insert_message(engine, thread=thread_a, resource=resource_a, epoch=epoch_b, receipt=receipt_id)
    with pytest.raises(IntegrityError):
        _insert_message(engine, thread=thread_a, resource=resource_a, epoch=epoch_a, receipt=None)
    with pytest.raises(IntegrityError):
        _insert_message(engine, thread=thread_a, resource=resource_a, epoch=epoch_a, receipt=receipt_id)
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(text("UPDATE mail_messages SET is_managed = false WHERE managed_receipt_id = :receipt"), {"receipt": receipt_id})
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(text("UPDATE email_threads SET managed_epoch_id = :other WHERE id = :thread"), {"other": epoch_b, "thread": thread_a})
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                text(
                    """INSERT INTO mail_messages
                           (id, thread_id, direction, from_address, to_address, text_body, raw_size, has_attachments, occurred_at)
                           VALUES (:id, :thread, 'outbound', 'legacy@example.com', 'other@example.com', '', 0, false, now())"""
                ),
                {"id": generate_snowflake_id(), "thread": thread_a},
            )
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                text(
                    """INSERT INTO email_threads
                           (id, is_managed, managed_resource_id, managed_epoch_id, user_id, subject, participants, message_count, status)
                           VALUES (:id, true, :resource, :epoch, 1, 'mixed', '[]', 0, 'active')"""
                ),
                {"id": generate_snowflake_id(), "resource": resource_a, "epoch": epoch_a},
            )


def test_purge_watermark_is_content_free_and_downgrade_refuses_data(schema_db: tuple[Engine, Config]) -> None:
    engine, config = schema_db
    command.upgrade(config, "hysp027")
    resource, epoch, _, _ = _create_epochs(engine)
    expected = {"resource_id", "epoch_id", "purged_at", "receipt_count", "message_count", "thread_count", "object_count"}
    with engine.begin() as connection:
        connection.execute(
            text(
                """INSERT INTO managed_mail_purge_watermarks
                       (resource_id, epoch_id, purged_at, receipt_count, message_count, thread_count, object_count)
                       VALUES (:resource, :epoch, now(), 1, 2, 3, 4)"""
            ),
            {"resource": resource, "epoch": epoch},
        )
    with engine.connect() as connection:
        actual = {column["name"] for column in inspect(connection).get_columns("managed_mail_purge_watermarks")}
        assert actual == expected
        assert "physical_accounts_verified" not in actual  # introduced by hysp030, not hysp027
        assert {"object_key", "storage_backend", "bucket"} <= {
            column["name"] for column in inspect(connection).get_columns("managed_mail_inbound_receipts")
        }
    with pytest.raises(RuntimeError, match="Refusing to drop managed-mail receipt, content, or purge watermark"):
        command.downgrade(config, "hysp026")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM managed_mail_purge_watermarks")) == 1
    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(
                text(
                    """INSERT INTO managed_mail_purge_watermarks
                           (resource_id, epoch_id, purged_at, receipt_count, message_count, thread_count, object_count)
                           VALUES (:resource, :epoch, now(), 0, -1, 0, 0)"""
                ),
                {"resource": resource, "epoch": epoch},
            )


@pytest.mark.parametrize("evidence", ["receipt", "thread", "message"])
def test_downgrade_refuses_managed_content(schema_db: tuple[Engine, Config], evidence: str) -> None:
    engine, config = schema_db
    command.upgrade(config, "hysp027")
    resource, epoch, _, _ = _create_epochs(engine)
    if evidence == "receipt":
        receipt = generate_snowflake_id()
        _insert_receipt(engine, resource=resource, epoch=epoch, receipt=receipt, object_key=f"managed/{receipt}.eml")
    else:
        thread = _insert_thread(engine, resource=resource, epoch=epoch)
        if evidence == "message":
            receipt = generate_snowflake_id()
            _insert_receipt(engine, resource=resource, epoch=epoch, receipt=receipt, object_key=f"managed/{receipt}.eml")
            _insert_message(engine, thread=thread, resource=resource, epoch=epoch, receipt=receipt)
    with pytest.raises(RuntimeError, match="Refusing to drop managed-mail receipt, content, or purge watermark"):
        command.downgrade(config, "hysp026")


def test_receipt_datetime_columns_are_timezone_aware() -> None:
    receipt = ManagedMailInboundReceipt(
        id=generate_snowflake_id(),
        resource_id=generate_snowflake_id(),
        epoch_id=generate_snowflake_id(),
        normalized_address="test@bizs.app",
        registry_revision=1,
        storage_backend="r2",
        bucket="inbound",
        object_key="managed/receipt.eml",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
    )
    assert receipt.created_at is None  # supplied by the database, not the application clock
    assert receipt.__table__.c.expires_at.type.timezone is True
