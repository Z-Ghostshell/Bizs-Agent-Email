"""Isolated, fault-injected epoch purge tests; no external object storage."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    ADDRESS_RECOVERY_HOLD,
    EPOCH_ACTIVE,
    EPOCH_PURGED,
    EPOCH_SEALED,
    RESOURCE_ACTIVE,
    RESOURCE_PURGED,
    AddressClaim,
    AddressRegistry,
    ManagedMailCommand,
    ManagedMailEpoch,
    ManagedMailEpochPhysicalTarget,
    ManagedMailEpochStorageTarget,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.database.models.managed_sso import ManagedMailSSOExchange, ManagedMailWebSession
from hysp_mail.features.managed_mail import purge

NOW = datetime(2026, 9, 28, tzinfo=UTC)
R2_ACCOUNT = "a" * 32
AZURE_ACCOUNT = "mailstorage"


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


class FakeObjects:
    def __init__(self):
        self.keys: dict[tuple[str, str, str], set[str]] = {}
        self.list_failure = False
        self.delete_failure = False
        self.deleted: list[str] = []
        self.listed: list[tuple[str, str, str, str, int]] = []

    def list_object_keys_page(self, bucket, prefix, *, limit, backend, physical_account, continuation_token=None):
        self.listed.append((backend, physical_account, bucket, prefix, limit))
        if self.list_failure:
            raise OSError("simulated listing outage")
        keys = sorted(key for key in self.keys.get((backend, physical_account, bucket), ()) if key.startswith(prefix))
        return keys[:limit], "next" if len(keys) > limit else None

    def delete_object(self, bucket, key, *, backend, physical_account):
        if self.delete_failure:
            raise OSError("simulated delete outage")
        self.deleted.append(key)
        self.keys[(backend, physical_account, bucket)].discard(key)


@pytest.fixture
def objects(monkeypatch):
    fake = FakeObjects()
    monkeypatch.setattr(purge.object_store, "list_object_keys_page", fake.list_object_keys_page)
    monkeypatch.setattr(purge.object_store, "delete_object", fake.delete_object)
    return fake


def _resource(db, *, sealed=False):
    identity = PlatformServiceIdentity(
        id=11, name="marketplace", credential_hash="a" * 64, credential_prefix="bms_test", scopes=[], allowed_domain="bizs.app", environment="test"
    )
    claim = AddressClaim(
        id=12,
        service_identity_id=11,
        normalized_address="agent@bizs.app",
        local_part="agent",
        domain="bizs.app",
        organization_ref="org",
        beneficiary_ref="owner",
        status="approved",
        policy_version="test",
        review_class="automatic",
    )
    registry = AddressRegistry(
        normalized_address="agent@bizs.app",
        state=ADDRESS_ASSIGNED,
        address_kind="managed",
        owner_kind="managed_mailbox",
        owner_ref="13",
        service_identity_id=11,
        organization_ref="org",
        beneficiary_ref="owner",
        policy_version="test",
    )
    resource = ManagedMailResource(
        id=13,
        service_identity_id=11,
        platform_resource_ref="box",
        normalized_address="agent@bizs.app",
        provisioning_claim_id=12,
        organization_ref="org",
        beneficiary_ref="owner2" if sealed else "owner",
        lifecycle_state=RESOURCE_ACTIVE,
        current_epoch_id=16 if sealed else 14,
        read_access_until=NOW + timedelta(days=7) if sealed else NOW - timedelta(days=1),
    )
    epoch = ManagedMailEpoch(
        id=14,
        resource_id=13,
        epoch_number=1,
        beneficiary_ref="owner",
        state=EPOCH_SEALED if sealed else EPOCH_ACTIVE,
        opened_at=NOW - timedelta(days=30),
        sealed_at=NOW - timedelta(days=2) if sealed else None,
        content_purge_at=NOW - timedelta(days=1) if sealed else None,
        storage_targets_initialized=True,
        physical_targets_initialized=True,
    )
    db.add_all((identity, claim, registry, resource, epoch))
    db.add(ManagedMailEpochStorageTarget(resource_id=13, epoch_id=14, storage_backend="r2", bucket="managed-bucket"))
    db.add(ManagedMailEpochPhysicalTarget(resource_id=13, epoch_id=14, storage_backend="r2", physical_account=R2_ACCOUNT, bucket="managed-bucket"))
    if sealed:
        db.add(
            ManagedMailEpoch(
                id=16,
                resource_id=13,
                epoch_number=2,
                beneficiary_ref="owner2",
                state=EPOCH_ACTIVE,
                opened_at=NOW - timedelta(days=2),
                storage_targets_initialized=True,
                physical_targets_initialized=True,
            )
        )
    db.commit()
    return resource, epoch


def _receipt(db, *, epoch_id=14, receipt_id=15, bucket="managed-bucket", backend="r2", account=None, expires_at=None, write_state="stored"):
    account = account or (R2_ACCOUNT if backend == "r2" else AZURE_ACCOUNT)
    key = f"managed/13/{epoch_id}/inbound/{receipt_id}.eml"
    if epoch_id == 16:
        db.get(ManagedMailEpoch, 16).storage_targets_initialized = True
        db.get(ManagedMailEpoch, 16).physical_targets_initialized = True
    if db.get(ManagedMailEpochStorageTarget, (13, epoch_id, backend, bucket)) is None:
        db.add(ManagedMailEpochStorageTarget(resource_id=13, epoch_id=epoch_id, storage_backend=backend, bucket=bucket))
    if db.get(ManagedMailEpochPhysicalTarget, (13, epoch_id, backend, account, bucket)) is None:
        db.add(ManagedMailEpochPhysicalTarget(resource_id=13, epoch_id=epoch_id, storage_backend=backend, physical_account=account, bucket=bucket))
    db.add(
        ManagedMailInboundReceipt(
            id=receipt_id,
            resource_id=13,
            epoch_id=epoch_id,
            normalized_address="agent@bizs.app",
            registry_revision=1,
            storage_backend=backend,
            physical_account=account,
            bucket=bucket,
            object_key=key,
            status="pending",
            write_state=write_state,
            write_admitted_at=NOW - timedelta(hours=1) if write_state in {"writing", "stored"} else None,
            write_completed_at=NOW - timedelta(minutes=30) if write_state == "stored" else None,
            created_at=NOW - timedelta(hours=1),
            expires_at=expires_at or NOW - timedelta(minutes=10),
        )
    )
    db.commit()
    return key


def _message(db, *, epoch_id=14, thread_id=50, message_id=51, key=None):
    receipt = db.get(ManagedMailInboundReceipt, 15)
    receipt.status = "indexed"
    receipt.indexed_at = NOW - timedelta(minutes=30)
    db.add(
        EmailThread(
            id=thread_id,
            is_managed=True,
            managed_resource_id=13,
            managed_epoch_id=epoch_id,
            subject="sensitive subject",
            participants=["private@example.com"],
            last_activity_at=NOW,
            message_count=1,
        )
    )
    db.add(
        MailMessage(
            id=message_id,
            thread_id=thread_id,
            is_managed=True,
            managed_resource_id=13,
            managed_epoch_id=epoch_id,
            direction="inbound",
            managed_receipt_id=15,
            from_address="private@example.com",
            to_address="agent@bizs.app",
            subject="sensitive",
            text_body="sensitive body",
            r2_bucket="managed-bucket",
            r2_object_key=key,
            occurred_at=NOW - timedelta(days=4),
        )
    )
    db.commit()


def _run(db):
    return purge.purge_epoch(db, resource_id=13, epoch_id=14, batch_size=2, now=NOW)


def _mark_command(db, operation_id: str, *, epoch_id: int | None, resource_id: int | None = 13):
    if epoch_id is None:
        # Old rows predate the epoch binding. SQLite has the added column but
        # not the PostgreSQL NOT VALID constraint on new writes.
        db.execute(
            text(
                """INSERT INTO managed_mail_commands
                       (service_identity_id, operation_id, command_kind, target_ref,
                        request_hash, resource_id, actor_ref, status,
                        response_status, response_json, completed_at)
                   VALUES (11, :operation_id, 'message.mark', '51', :hash,
                           :resource_id, 'agent:private-holder', 'completed', 200,
                           '{"message_id": "51", "status": "read"}', :completed_at)"""
            ),
            {"operation_id": operation_id, "hash": "a" * 64, "resource_id": resource_id, "completed_at": NOW},
        )
    else:
        db.add(
            ManagedMailCommand(
                service_identity_id=11,
                operation_id=operation_id,
                command_kind="message.mark",
                target_ref="51",
                request_hash="a" * 64,
                resource_id=resource_id,
                epoch_id=epoch_id,
                actor_ref="agent:private-holder",
                status="completed",
                response_status=200,
                response_json={"message_id": "51", "status": "read"},
                completed_at=NOW,
            )
        )
    db.commit()


def test_bounded_resume_deletes_index_and_orphans_then_finalizes(db, objects):
    resource, epoch = _resource(db)
    key = _receipt(db)
    _message(db, key=key)
    extra = "managed/13/14/inbound/orphan.eml"
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = {key, extra}

    assert _run(db).state == "deleting_messages"
    assert resource.lifecycle_state == "purging"
    assert resource.sso_revocation_version == 2
    assert db.get(MailMessage, 51) is None
    assert _run(db).state == "deleting_threads"
    assert _run(db).state == "deleting_objects"
    assert set(objects.deleted) == {key, extra}
    assert db.query(ManagedMailInboundReceipt).count() == 1
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"
    assert db.query(ManagedMailInboundReceipt).count() == 0
    assert resource.sso_revocation_version == 2
    assert epoch.state == EPOCH_PURGED
    assert resource.lifecycle_state == RESOURCE_PURGED
    assert db.get(AddressRegistry, resource.normalized_address).state == ADDRESS_RECOVERY_HOLD
    watermark = db.get(ManagedMailPurgeWatermark, (13, 14))
    assert watermark is not None
    assert watermark.receipt_count == watermark.message_count == watermark.thread_count == watermark.object_count == 0
    assert _run(db).state == "purged"
    assert objects.listed and all(prefix == "managed/13/14/" and limit == 2 for _, _, _, prefix, limit in objects.listed)


def test_mark_commands_are_batched_by_epoch_without_touching_control_commands(db, objects):
    _resource(db, sealed=True)
    for n in range(3):
        _mark_command(db, f"old-mark-{n}", epoch_id=14)
    _mark_command(db, "new-mark", epoch_id=16)
    db.add(
        ManagedMailCommand(
            service_identity_id=11,
            operation_id="control-transition",
            command_kind="resource.transfer",
            target_ref="13",
            request_hash="b" * 64,
            resource_id=13,
            actor_ref="platform",
            status="completed",
            response_status=200,
            response_json={"revision": 3},
            completed_at=NOW,
        )
    )
    db.commit()

    assert _run(db).state == "deleting_mark_commands"
    assert _run(db).state == "deleting_mark_commands"
    assert all(db.get(ManagedMailCommand, (11, f"old-mark-{n}")) is None for n in range(3))
    assert db.get(ManagedMailCommand, (11, "new-mark")) is not None
    assert db.get(ManagedMailCommand, (11, "control-transition")) is not None
    assert _run(db).state == "purged"
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is not None


def test_already_purged_epoch_retry_compacts_explicit_mark_commands(db, objects):
    _resource(db)
    assert _run(db).state == "purged"
    _mark_command(db, "pre-existing-bound-mark", epoch_id=14)
    assert _run(db).state == "deleting_mark_commands"
    assert db.get(ManagedMailCommand, (11, "pre-existing-bound-mark")) is None
    assert _run(db).state == "purged"


def test_unbound_historical_mark_blocks_purge_without_guessing_owner(db, objects):
    resource, old_epoch = _resource(db, sealed=True)
    _mark_command(db, "unbound-old", epoch_id=None)
    _mark_command(db, "new-mark", epoch_id=16)
    with pytest.raises(purge.PurgeBlocked, match="Unbound historical mark"):
        _run(db)
    assert old_epoch.state == EPOCH_SEALED
    assert resource.lifecycle_state == RESOURCE_ACTIVE
    assert db.get(ManagedMailCommand, (11, "unbound-old")) is not None
    assert db.get(ManagedMailCommand, (11, "new-mark")) is not None
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None
    assert objects.deleted == []


def test_unbound_mark_without_resource_binding_blocks_global_finalization(db, objects):
    _resource(db)
    _mark_command(db, "unbound-without-resource", epoch_id=None, resource_id=None)
    with pytest.raises(purge.PurgeBlocked, match="Unbound historical mark"):
        _run(db)
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None


def test_bounded_purge_erases_expired_exchange_and_session_bindings(db, objects):
    resource, epoch = _resource(db)
    _receipt(db)
    db.add_all(
        (
            ManagedMailSSOExchange(
                id=30,
                token_hash="a" * 64,
                service_identity_id=11,
                issuer="marketplace",
                subject="owner",
                resource_id=resource.id,
                epoch_id=epoch.id,
                audience="https://mail.bizs.app",
                return_path="/managed-mail/inbox",
                revocation_version=1,
                identity_revision=1,
                expires_at=NOW - timedelta(minutes=1),
            ),
            ManagedMailWebSession(
                id=31,
                token_hash="b" * 64,
                service_identity_id=11,
                issuer="marketplace",
                subject="owner",
                resource_id=resource.id,
                epoch_id=epoch.id,
                audience="https://mail.bizs.app",
                surface="managed_webmail",
                revocation_version=1,
                identity_revision=1,
                expires_at=NOW - timedelta(minutes=1),
            ),
        )
    )
    db.commit()
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = set()
    assert _run(db).state == "deleting_sso_credentials"
    assert db.get(ManagedMailSSOExchange, 30) is None
    assert db.get(ManagedMailWebSession, 31) is not None
    assert _run(db).state == "deleting_sso_credentials"
    assert db.get(ManagedMailWebSession, 31) is None
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"
    assert db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) is not None


def test_sealed_epoch_does_not_touch_new_holder_or_namespace(db, objects):
    resource, old = _resource(db, sealed=True)
    old_key = _receipt(db)
    new_key = _receipt(db, epoch_id=16, receipt_id=18)
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = {old_key, new_key}
    db.add_all(
        (
            ManagedMailSSOExchange(
                id=40,
                token_hash="c" * 64,
                service_identity_id=11,
                issuer="marketplace",
                subject="owner",
                resource_id=resource.id,
                epoch_id=old.id,
                audience="https://mail.bizs.app",
                return_path="/managed-mail/inbox",
                revocation_version=1,
                identity_revision=1,
                expires_at=NOW - timedelta(minutes=1),
            ),
            ManagedMailWebSession(
                id=41,
                token_hash="d" * 64,
                service_identity_id=11,
                issuer="marketplace",
                subject="owner2",
                resource_id=resource.id,
                epoch_id=16,
                audience="https://mail.bizs.app",
                surface="managed_webmail",
                revocation_version=2,
                identity_revision=1,
                expires_at=NOW + timedelta(minutes=5),
            ),
        )
    )
    db.commit()
    assert _run(db).state == "deleting_sso_credentials"
    assert db.get(ManagedMailSSOExchange, 40) is None
    assert db.get(ManagedMailWebSession, 41) is not None
    assert _run(db).state == "deleting_objects"
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"
    assert old.state == EPOCH_PURGED
    assert resource.lifecycle_state == RESOURCE_ACTIVE
    assert resource.current_epoch_id == 16
    assert db.get(AddressRegistry, resource.normalized_address).state == ADDRESS_ASSIGNED
    assert new_key in objects.keys[("r2", R2_ACCOUNT, "managed-bucket")]
    assert db.get(ManagedMailInboundReceipt, 18) is not None


def test_storage_listing_failure_never_marks_purged(db, objects):
    resource, epoch = _resource(db)
    _receipt(db)
    objects.list_failure = True
    with pytest.raises(OSError, match="listing outage"):
        _run(db)
    assert epoch.state == "purging"
    assert resource.lifecycle_state == "purging"
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None
    objects.list_failure = False
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = set()
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"


def test_storage_partial_delete_retries_without_finalizing(db, objects):
    _resource(db)
    key = _receipt(db)
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = {key}
    objects.delete_failure = True
    with pytest.raises(OSError, match="delete outage"):
        _run(db)
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None
    assert db.get(ManagedMailInboundReceipt, 15) is not None
    objects.delete_failure = False
    assert _run(db).state == "deleting_objects"
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"


def test_empty_anchored_epoch_relists_and_purges(db, objects):
    resource, epoch = _resource(db)
    assert _run(db).state == "purged"
    assert epoch.state == EPOCH_PURGED
    assert resource.lifecycle_state == RESOURCE_PURGED
    assert objects.listed == [("r2", R2_ACCOUNT, "managed-bucket", "managed/13/14/", 2)] * 2
    assert db.get(ManagedMailEpochStorageTarget, (13, 14, "r2", "managed-bucket")) is not None
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is not None


def test_missing_provenance_never_deletes_index_or_finalizes(db, objects):
    _resource(db)
    db.get(ManagedMailEpoch, 14).storage_targets_initialized = False
    db.commit()
    with pytest.raises(purge.PurgeBlocked, match="provenance"):
        _run(db)
    assert objects.deleted == []
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None


@pytest.mark.parametrize("write_state", ["writing", "legacy_unknown"])
def test_ambiguous_upload_waits_past_expiry_and_grace(db, objects, write_state):
    _resource(db)
    key = _receipt(db, write_state=write_state, expires_at=NOW - timedelta(days=50))
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = set()
    assert _run(db).state == "waiting_for_uploads"
    assert _run(db).state == "waiting_for_uploads"
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None
    assert db.get(ManagedMailInboundReceipt, 15) is not None
    assert objects.listed == []  # An empty list is not a provider write fence.
    # Provider PUT can commit after deletion/list; an unresolved intent must
    # remain discoverable and keep the old epoch from finalizing.
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")].add(key)
    assert _run(db).state == "waiting_for_uploads"
    assert key in objects.keys[("r2", R2_ACCOUNT, "managed-bucket")]
    assert objects.deleted == []


def test_confirmed_upload_after_seal_is_deleted_and_never_indexed(db, objects):
    _resource(db, sealed=True)
    key = _receipt(db, write_state="writing", expires_at=NOW - timedelta(days=5))
    assert _run(db).state == "waiting_for_uploads"
    receipt = db.get(ManagedMailInboundReceipt, 15)
    receipt.write_state = "stored"  # Authenticated completion of provider-acknowledged PUT.
    receipt.write_completed_at = NOW
    db.commit()
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = {key}
    assert _run(db).state == "deleting_objects"
    assert db.query(MailMessage).count() == 0
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"
    assert key not in objects.keys[("r2", R2_ACCOUNT, "managed-bucket")]


def test_unadmitted_receipt_expires_without_open_intent(db, objects):
    _resource(db)
    _receipt(db, write_state="unadmitted", expires_at=NOW - timedelta(days=5))
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is not None


def test_many_receipts_compact_after_object_delete_and_relist(db, objects):
    _resource(db)
    keys = [_receipt(db, receipt_id=15 + i) for i in range(7)]
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = set(keys)
    assert [_run(db).state for _ in range(4)] == ["deleting_objects"] * 4
    assert db.query(ManagedMailInboundReceipt).count() == 7
    assert [_run(db).state for _ in range(3)] == ["deleting_receipts"] * 3
    assert db.query(ManagedMailInboundReceipt).count() == 1
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"
    assert db.query(ManagedMailInboundReceipt).count() == 0
    assert len(objects.listed) >= 8


def test_multiple_storage_targets_include_azure_and_relist_on_failure(db, objects):
    _resource(db)
    first = _receipt(db)
    second = _receipt(db, receipt_id=17, bucket="azure-container", backend="azure_blob")
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = {first}
    objects.keys[("azure_blob", AZURE_ACCOUNT, "azure-container")] = {second}
    assert _run(db).state == "deleting_objects"
    objects.list_failure = True
    with pytest.raises(OSError, match="listing outage"):
        _run(db)
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None
    objects.list_failure = False
    assert _run(db).state == "deleting_objects"
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"
    assert first not in objects.keys[("r2", R2_ACCOUNT, "managed-bucket")]
    assert second not in objects.keys[("azure_blob", AZURE_ACCOUNT, "azure-container")]


def test_invalid_receipt_key_blocks_deletion(db, objects):
    _resource(db)
    _receipt(db)
    receipt = db.get(ManagedMailInboundReceipt, 15)
    receipt.object_key = "managed/13/16/wrong-epoch.eml"
    db.commit()
    with pytest.raises(purge.PurgeBlocked, match="invalid object target"):
        _run(db)
    assert objects.deleted == []


def test_same_bucket_name_on_distinct_backends_is_relisted(db, objects):
    _resource(db)
    _receipt(db)
    _receipt(db, receipt_id=17, backend="azure_blob")
    assert _run(db).state == "deleting_receipts"
    assert _run(db).state == "purged"
    assert {(backend, account, bucket) for backend, account, bucket, _, _ in objects.listed} == {
        ("r2", R2_ACCOUNT, "managed-bucket"),
        ("azure_blob", AZURE_ACCOUNT, "managed-bucket"),
    }


def test_object_batch_size_one_still_checks_all_storage_targets(db, objects):
    _resource(db)
    first = _receipt(db)
    second = _receipt(db, receipt_id=17, bucket="azure-container", backend="azure_blob")
    objects.keys[("r2", R2_ACCOUNT, "managed-bucket")] = {first}
    objects.keys[("azure_blob", AZURE_ACCOUNT, "azure-container")] = {second}
    states = [purge.purge_epoch(db, resource_id=13, epoch_id=14, batch_size=1, now=NOW).state for _ in range(7)]
    assert states[-1] == "purged"
    assert {backend for backend, _, _, _, _ in objects.listed} == {"r2", "azure_blob"}


def test_due_scheduler_skips_blocked_epoch_and_rotates_attempts(db, objects):
    _resource(db)
    db.get(ManagedMailEpoch, 14).storage_targets_initialized = False
    db.add_all(
        [
            AddressClaim(
                id=102,
                service_identity_id=11,
                normalized_address="second@bizs.app",
                local_part="second",
                domain="bizs.app",
                organization_ref="org",
                beneficiary_ref="second",
                status="approved",
                policy_version="test",
                review_class="automatic",
            ),
            AddressRegistry(
                normalized_address="second@bizs.app",
                state=ADDRESS_ASSIGNED,
                address_kind="managed",
                owner_kind="managed_mailbox",
                owner_ref="103",
                service_identity_id=11,
                organization_ref="org",
                beneficiary_ref="second",
                policy_version="test",
            ),
            ManagedMailResource(
                id=103,
                service_identity_id=11,
                platform_resource_ref="second",
                normalized_address="second@bizs.app",
                provisioning_claim_id=102,
                organization_ref="org",
                beneficiary_ref="second",
                lifecycle_state=RESOURCE_ACTIVE,
                current_epoch_id=104,
                read_access_until=NOW - timedelta(days=1),
            ),
            ManagedMailEpoch(
                id=104,
                resource_id=103,
                epoch_number=1,
                beneficiary_ref="second",
                state=EPOCH_ACTIVE,
                opened_at=NOW - timedelta(days=10),
                storage_targets_initialized=True,
                physical_targets_initialized=True,
            ),
            ManagedMailEpochStorageTarget(resource_id=103, epoch_id=104, storage_backend="r2", bucket="second-bucket"),
            ManagedMailEpochPhysicalTarget(resource_id=103, epoch_id=104, storage_backend="r2", physical_account=R2_ACCOUNT, bucket="second-bucket"),
        ]
    )
    db.commit()

    results = purge.purge_due_epochs(db, batch_size=1, max_epochs=2, now=NOW)
    assert [(result.epoch_id, result.state) for result in results] == [(14, "blocked"), (104, "purged")]
    assert db.get(ManagedMailEpoch, 14).last_purge_attempt_at == NOW.replace(tzinfo=None)
    assert db.get(ManagedMailPurgeWatermark, (13, 14)) is None
    assert db.get(ManagedMailPurgeWatermark, (103, 104)) is not None
    assert purge.purge_due_epochs(db, batch_size=1, max_epochs=2, now=NOW) == []
    assert [(result.epoch_id, result.state) for result in purge.purge_due_epochs(db, batch_size=1, max_epochs=2, now=NOW + timedelta(minutes=1))] == [
        (14, "blocked")
    ]


def test_due_scheduler_reports_storage_outage_and_retries_without_watermark(db, objects):
    resource, epoch = _resource(db)
    objects.list_failure = True
    result = purge.purge_due_epochs(db, batch_size=1, max_epochs=1, now=NOW)
    assert [(item.epoch_id, item.state) for item in result] == [(epoch.id, "blocked")]
    assert resource.lifecycle_state == "purging"
    assert db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) is None
    assert purge.purge_due_epochs(db, max_epochs=1, now=NOW) == []

    objects.list_failure = False
    result = purge.purge_due_epochs(db, batch_size=1, max_epochs=1, now=NOW + timedelta(seconds=1))
    assert [(item.epoch_id, item.state) for item in result] == [(epoch.id, "purged")]
    assert db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) is not None


def test_not_due_current_epoch_never_purges(db, objects):
    resource, epoch = _resource(db)
    _receipt(db)
    resource.read_access_until = NOW + timedelta(days=1)
    db.commit()
    with pytest.raises(purge.PurgeBlocked, match="not due"):
        _run(db)
    assert epoch.state == EPOCH_ACTIVE
    assert objects.deleted == []
