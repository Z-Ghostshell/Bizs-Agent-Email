"""Receipt-time managed inbox safety gates and materialization."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.managed_service import ManagedServicePrincipal, hash_service_credential
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    EPOCH_ACTIVE,
    EPOCH_PURGED,
    EPOCH_SEALED,
    OWNER_MANAGED_MAILBOX,
    RESOURCE_ACTIVE,
    AddressClaim,
    AddressRegistry,
    ManagedMailEpoch,
    ManagedMailEpochPhysicalTarget,
    ManagedMailEpochStorageTarget,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.database.models.user import User
from hysp_mail.features.maintenance.jobs.legacy_fence import is_reserved_mail_namespace
from hysp_mail.features.managed_mail.ingest import ManagedInboundUnverifiable
from hysp_mail.features.managed_mail.receipt import admit_inbound_write, complete_inbound_write, preflight_inbound_receipt, verify_receipt_claim
from hysp_mail.features.managed_mail.service import ManagedMailError
from hysp_mail.processor.ingestion import _process_inbound_message, delete_inbound_mail_by_r2_key
from hysp_mail.storage.object_store import ObjectSizeExceeded
from hysp_mail.utils.snowflake import generate_snowflake_id

ADDRESS = "managed@bizs.app"
ACCOUNT = "a" * 32
TOKEN = "bms_managed_receipt_test_credential"
RAW = (
    b"From: sender@example.net\r\nTo: managed@bizs.app\r\nSubject: Confidential\r\n"
    b"Message-ID: <unique@sample.net>\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nbody"
)


@pytest.fixture
def boundary(monkeypatch):
    monkeypatch.setenv("MANAGED_MAIL_RECEIPT_SIGNING_KEY", "test-signing-key-must-remain-private-32bytes")
    monkeypatch.setenv("R2_INBOUND_BUCKET", "test-inbound")
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{ACCOUNT}.r2.cloudflarestorage.com")
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    monkeypatch.setenv("ENVIRONMENT", "test")
    get_settings.cache_clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    now = datetime.now(UTC)
    identity = PlatformServiceIdentity(
        id=generate_snowflake_id(),
        name="receipt-identity",
        credential_hash=hash_service_credential(TOKEN),
        credential_prefix=TOKEN[:12],
        scopes=["managed-mail:ingress"],
        allowed_domain="bizs.app",
        environment="test",
    )
    claim = AddressClaim(
        id=generate_snowflake_id(),
        service_identity_id=identity.id,
        normalized_address=ADDRESS,
        local_part="managed",
        domain="bizs.app",
        organization_ref="org_a",
        beneficiary_ref="human_a",
        status="approved",
        policy_version="test",
        review_class="automatic",
    )
    registry = AddressRegistry(
        normalized_address=ADDRESS,
        state=ADDRESS_ASSIGNED,
        address_kind="managed",
        owner_kind=OWNER_MANAGED_MAILBOX,
        service_identity_id=identity.id,
        organization_ref="org_a",
        beneficiary_ref="human_a",
        claim_id=claim.id,
        managed_resource_ref="mailbox_a",
        revision=3,
        policy_version="test",
    )
    resource = ManagedMailResource(
        id=generate_snowflake_id(),
        service_identity_id=identity.id,
        platform_resource_ref="mailbox_a",
        normalized_address=ADDRESS,
        provisioning_claim_id=claim.id,
        organization_ref="org_a",
        beneficiary_ref="human_a",
        lifecycle_state=RESOURCE_ACTIVE,
        revision=2,
        term_expires_at=now + timedelta(days=1),
        read_access_until=now + timedelta(days=30),
        recovery_expires_at=now + timedelta(days=90),
    )
    epoch = ManagedMailEpoch(
        id=generate_snowflake_id(),
        resource_id=resource.id,
        epoch_number=1,
        beneficiary_ref="human_a",
        state=EPOCH_ACTIVE,
        opened_at=now,
        storage_targets_initialized=True,
        physical_targets_initialized=True,
    )
    db.add(ManagedMailEpochStorageTarget(resource_id=resource.id, epoch_id=epoch.id, storage_backend="r2", bucket="test-inbound"))
    db.add(
        ManagedMailEpochPhysicalTarget(
            resource_id=resource.id, epoch_id=epoch.id, storage_backend="r2", physical_account=ACCOUNT, bucket="test-inbound"
        )
    )
    resource.current_epoch_id = epoch.id
    registry.owner_ref = str(resource.id)
    registry.source_ref = resource.platform_resource_ref
    db.add_all([identity, claim, registry, resource, epoch])
    db.commit()
    principal = ManagedServicePrincipal(
        identity_id=identity.id,
        name=identity.name,
        scopes=frozenset(identity.scopes),
        allowed_domain="bizs.app",
        resource_prefix=None,
        identity_revision=identity.revision,
        credential_hash=identity.credential_hash,
    )
    yield db, resource, epoch, registry, principal
    db.close()
    engine.dispose()
    get_settings.cache_clear()


def _preflight(boundary):
    db, _resource, _epoch, _registry, principal = boundary
    return preflight_inbound_receipt(db, principal=principal, address=ADDRESS, storage_backend="r2", physical_account=ACCOUNT, bucket="test-inbound")


def _admit_and_complete(boundary, receipt_payload):
    db, _resource, _epoch, _registry, principal = boundary
    receipt_id = int(receipt_payload["receipt_id"])
    claim = receipt_payload["signed_claim"]
    assert admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=claim)["write_state"] == "writing"
    return complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=claim)


def _notification(boundary, receipt_payload):
    return {
        "envelopeTo": ADDRESS,
        "envelopeFrom": "sender@example.net",
        "objectKey": receipt_payload["object_key"],
        "r2Bucket": "test-inbound",
        "rawSize": len(RAW),
        "receipt_id": receipt_payload["receipt_id"],
        "signed_claim": receipt_payload["signed_claim"],
        "managed_resource_id": receipt_payload["managed_resource_id"],
        "managed_epoch_id": receipt_payload["managed_epoch_id"],
        "registry_revision": receipt_payload["registry_revision"],
        "storage_backend": "r2",
        "physical_account": ACCOUNT,
        "bucket": "test-inbound",
    }


def _metadata(boundary, receipt_payload):
    db, _resource, _epoch, _registry, _principal = boundary
    receipt = db.get(ManagedMailInboundReceipt, int(receipt_payload["receipt_id"]))
    return {
        "ContentLength": len(RAW),
        "LastModified": receipt.created_at + timedelta(seconds=1),
        "Metadata": {
            "managed_receipt_id": receipt_payload["receipt_id"],
            "managed_receipt_claim": receipt_payload["signed_claim"],
            "managed_resource_id": receipt_payload["managed_resource_id"],
            "managed_epoch_id": receipt_payload["managed_epoch_id"],
            "registry_revision": str(receipt_payload["registry_revision"]),
            "storage_backend": "r2",
            "physical_account": ACCOUNT,
            "bucket": "test-inbound",
        },
    }


def test_preflight_commits_durable_claim_before_object_write(boundary):
    db, resource, epoch, _registry, _principal = boundary
    payload = _preflight(boundary)
    receipt = db.get(ManagedMailInboundReceipt, int(payload["receipt_id"]))
    assert payload["object_key"] == f"managed/{resource.id}/{epoch.id}/inbound/{receipt.id}.eml"
    assert receipt.status == "pending"
    assert receipt.write_state == "unadmitted"
    assert receipt.physical_account == payload["physical_account"] == ACCOUNT
    assert db.get(ManagedMailEpochPhysicalTarget, (resource.id, epoch.id, "r2", ACCOUNT, "test-inbound")) is not None
    assert verify_receipt_claim(payload["signed_claim"], receipt, stored_at=receipt.created_at + timedelta(seconds=1))
    assert not verify_receipt_claim(payload["signed_claim"], receipt, stored_at=receipt.expires_at + timedelta(seconds=1))
    assert not verify_receipt_claim("abc.a", receipt, stored_at=receipt.created_at)


def test_rotated_receipt_signing_key_retains_verification_of_admitted_mail(boundary, monkeypatch):
    db, _resource, _epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    receipt_id = int(payload["receipt_id"])
    assert admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])["write_state"] == "writing"
    original_key = get_settings().MANAGED_MAIL_RECEIPT_SIGNING_KEY
    monkeypatch.setenv("MANAGED_MAIL_RECEIPT_SIGNING_KEY", "replacement-signing-key-32-bytes-minimum")
    get_settings.cache_clear()
    with pytest.raises(ManagedMailError) as exc:
        complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    assert exc.value.code == "receipt_unavailable"
    db.rollback()
    monkeypatch.setenv("MANAGED_MAIL_RECEIPT_VERIFICATION_KEYS", json.dumps([original_key]))
    get_settings.cache_clear()
    assert complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])["write_state"] == "stored"
    receipt = db.get(ManagedMailInboundReceipt, receipt_id)
    assert verify_receipt_claim(payload["signed_claim"], receipt, stored_at=receipt.write_admitted_at)
    metadata = _metadata(boundary, payload)
    with (
        patch("hysp_mail.features.managed_mail.ingest.get_object_metadata", return_value=metadata),
        patch("hysp_mail.features.managed_mail.ingest.fetch_eml", return_value=RAW),
    ):
        result = _process_inbound_message(_notification(boundary, payload), db)
    assert result.mail_message_id is not None


def test_admitted_upload_completed_after_claim_expiry_can_be_indexed(boundary):
    db, _resource, _epoch, _registry, principal = boundary
    issued_at = datetime.now(UTC) - timedelta(minutes=11)
    with patch("hysp_mail.features.managed_mail.receipt.utcnow", return_value=issued_at):
        payload = _preflight(boundary)
    receipt_id = int(payload["receipt_id"])
    receipt = db.get(ManagedMailInboundReceipt, receipt_id)
    assert receipt.expires_at.replace(tzinfo=UTC) < datetime.now(UTC)
    with patch("hysp_mail.features.managed_mail.receipt.utcnow", return_value=issued_at + timedelta(seconds=10)):
        admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    completed_at = datetime.now(UTC)
    with patch("hysp_mail.features.managed_mail.receipt.utcnow", return_value=completed_at):
        complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    receipt = db.get(ManagedMailInboundReceipt, receipt_id)
    assert receipt.write_admitted_at < receipt.expires_at < receipt.write_completed_at
    metadata = _metadata(boundary, payload)
    metadata["LastModified"] = completed_at - timedelta(seconds=1)
    assert verify_receipt_claim(payload["signed_claim"], receipt, stored_at=metadata["LastModified"])
    assert not verify_receipt_claim(payload["signed_claim"], receipt, stored_at=completed_at + timedelta(minutes=3))
    with (
        patch("hysp_mail.features.managed_mail.ingest.get_object_metadata", return_value=metadata),
        patch("hysp_mail.features.managed_mail.ingest.fetch_eml", return_value=RAW),
    ):
        result = _process_inbound_message(_notification(boundary, payload), db)
    assert result.mail_message_id is not None
    assert db.get(ManagedMailInboundReceipt, receipt_id).status == "indexed"


def test_ingress_api_requires_write_protocol_before_issuing_key(boundary):
    db, _resource, _epoch, _registry, _principal = boundary
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    path = "/api/v1/internal/managed-mail/inbound-receipts/preflight"
    payload = {"address": ADDRESS, "storage_backend": "r2", "physical_account": ACCOUNT, "bucket": "test-inbound"}
    try:
        with TestClient(app) as client:
            for older in (payload, {**payload, "write_protocol": "no-write-admission"}):
                refused = client.post(path, headers={"Authorization": f"Bearer {TOKEN}"}, json=older)
                assert refused.status_code == 422
                assert db.query(ManagedMailInboundReceipt).count() == 0
            accepted = client.post(path, headers={"Authorization": f"Bearer {TOKEN}"}, json={**payload, "write_protocol": "admit-complete-v1"})
            assert accepted.status_code == 200, accepted.text
            claim = accepted.json()
            assert claim["physical_account"] == ACCOUNT
            assert db.get(ManagedMailInboundReceipt, int(claim["receipt_id"])).write_state == "unadmitted"
            base = f"/api/v1/internal/managed-mail/inbound-receipts/{claim['receipt_id']}"
            credentials = {"signed_claim": claim["signed_claim"]}
            assert client.post(f"{base}/complete", headers={"Authorization": f"Bearer {TOKEN}"}, json=credentials).status_code == 409
            assert client.post(f"{base}/admit", headers={"Authorization": "Bearer wrong"}, json=credentials).status_code == 401
            admitted = client.post(f"{base}/admit", headers={"Authorization": f"Bearer {TOKEN}"}, json=credentials)
            assert admitted.status_code == 200, admitted.text
            assert admitted.headers["cache-control"] == "private, no-store"
            assert admitted.json()["write_state"] == "writing"
            assert client.post(f"{base}/admit", headers={"Authorization": f"Bearer {TOKEN}"}, json=credentials).status_code == 409
            first = client.post(f"{base}/complete", headers={"Authorization": f"Bearer {TOKEN}"}, json=credentials)
            replay = client.post(f"{base}/complete", headers={"Authorization": f"Bearer {TOKEN}"}, json=credentials)
            assert first.status_code == replay.status_code == 200
            assert first.json()["replayed"] is False and replay.json()["replayed"] is True
    finally:
        app.dependency_overrides.clear()


def test_write_admission_is_one_shot_and_completion_is_idempotent(boundary):
    db, resource, epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    row_id = int(payload["receipt_id"])
    row = db.get(ManagedMailInboundReceipt, row_id)
    assert row.write_state == "unadmitted"
    with pytest.raises(ManagedMailError):
        complete_inbound_write(db, principal=principal, receipt_id=row_id, claim=payload["signed_claim"])
    db.rollback()
    with pytest.raises(ManagedMailError):
        admit_inbound_write(db, principal=principal, receipt_id=row_id, claim="wrong.claim")
    db.rollback()
    assert admit_inbound_write(db, principal=principal, receipt_id=row_id, claim=payload["signed_claim"])["write_state"] == "writing"
    with pytest.raises(ManagedMailError):
        admit_inbound_write(db, principal=principal, receipt_id=row_id, claim=payload["signed_claim"])
    db.rollback()
    assert db.get(ManagedMailInboundReceipt, row_id).write_state == "writing"
    first = complete_inbound_write(db, principal=principal, receipt_id=row_id, claim=payload["signed_claim"])
    replay = complete_inbound_write(db, principal=principal, receipt_id=row_id, claim=payload["signed_claim"])
    assert first == {"receipt_id": str(row_id), "write_state": "stored", "replayed": False}
    assert replay == {"receipt_id": str(row_id), "write_state": "stored", "replayed": True}
    assert db.get(ManagedMailInboundReceipt, row_id).write_completed_at is not None
    assert resource.current_epoch_id == epoch.id


def test_seal_rejects_admission_and_completion_only_tracks_bytes(boundary):
    db, _resource, epoch, _registry, principal = boundary
    pre_seal = _preflight(boundary)
    assert admit_inbound_write(db, principal=principal, receipt_id=int(pre_seal["receipt_id"]), claim=pre_seal["signed_claim"])
    unopened = _preflight(boundary)
    epoch.state = EPOCH_SEALED
    epoch.sealed_at = datetime.now(UTC)
    db.commit()
    with pytest.raises(ManagedMailError, match="not admissible"):
        admit_inbound_write(db, principal=principal, receipt_id=int(unopened["receipt_id"]), claim=unopened["signed_claim"])
    db.rollback()
    completed = complete_inbound_write(db, principal=principal, receipt_id=int(pre_seal["receipt_id"]), claim=pre_seal["signed_claim"])
    assert completed["write_state"] == "stored"
    with patch("hysp_mail.features.managed_mail.ingest.get_object_metadata") as metadata:
        with pytest.raises(ManagedInboundUnverifiable):
            _process_inbound_message(_notification(boundary, pre_seal), db)
        metadata.assert_not_called()
    assert db.query(MailMessage).count() == 0


def test_managed_ingestion_requires_confirmed_completion(boundary):
    db, _resource, _epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    assert admit_inbound_write(db, principal=principal, receipt_id=int(payload["receipt_id"]), claim=payload["signed_claim"])
    with patch("hysp_mail.features.managed_mail.ingest.get_object_metadata") as metadata:
        with pytest.raises(ManagedInboundUnverifiable):
            _process_inbound_message(_notification(boundary, payload), db)
        metadata.assert_not_called()


def test_preflight_denies_rotated_account_and_unverified_historical_epoch(boundary):
    db, _resource, epoch, _registry, principal = boundary
    with pytest.raises(ManagedMailError, match="does not match configured credentials"):
        preflight_inbound_receipt(db, principal=principal, address=ADDRESS, storage_backend="r2", physical_account="b" * 32, bucket="test-inbound")
    assert db.query(ManagedMailInboundReceipt).count() == 0
    epoch.physical_targets_initialized = False
    db.commit()
    with pytest.raises(ManagedMailError, match="reconciliation"):
        _preflight(boundary)
    assert db.query(ManagedMailInboundReceipt).count() == 0


def test_ingest_never_reads_from_rotated_account(boundary, monkeypatch):
    db, _resource, _epoch, _registry, _principal = boundary
    payload = _preflight(boundary)
    _admit_and_complete(boundary, payload)
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{'b' * 32}.r2.cloudflarestorage.com")
    get_settings.cache_clear()
    with patch("hysp_mail.features.managed_mail.ingest.get_object_metadata") as metadata:
        with pytest.raises(ManagedInboundUnverifiable, match="differs from captured receipt"):
            _process_inbound_message(_notification(boundary, payload), db)
        metadata.assert_not_called()


def test_historical_unknown_account_cannot_verify_receipt(boundary):
    db, _resource, _epoch, _registry, _principal = boundary
    payload = _preflight(boundary)
    receipt = db.get(ManagedMailInboundReceipt, int(payload["receipt_id"]))
    receipt.physical_account = None
    db.commit()
    assert not verify_receipt_claim(payload["signed_claim"], receipt, stored_at=receipt.created_at + timedelta(seconds=1))
    with patch("hysp_mail.features.managed_mail.ingest.get_object_metadata") as metadata:
        with pytest.raises(ManagedInboundUnverifiable):
            _process_inbound_message(_notification(boundary, payload), db)
        metadata.assert_not_called()


def test_managed_ingestion_rejects_missing_or_mismatched_evidence_before_raw_fetch(boundary):
    db, _resource, _epoch, _registry, _principal = boundary
    payload = _preflight(boundary)
    _admit_and_complete(boundary, payload)
    notification = _notification(boundary, payload)
    with patch("hysp_mail.features.managed_mail.ingest.fetch_eml") as fetch:
        with pytest.raises(ManagedInboundUnverifiable):
            _process_inbound_message({"envelopeTo": ADDRESS, "objectKey": payload["object_key"]}, db)
        modified = {**notification, "managed_epoch_id": "123"}
        with pytest.raises(ManagedInboundUnverifiable):
            _process_inbound_message(modified, db)
        with patch("hysp_mail.features.managed_mail.ingest.get_object_metadata", return_value={"Metadata": {}}):
            with pytest.raises(ManagedInboundUnverifiable):
                _process_inbound_message(notification, db)
        fetch.assert_not_called()
    assert db.query(MailMessage).count() == 0


def test_managed_ingestion_rejects_get_growth_and_shrink_after_head(boundary):
    db, _resource, _epoch, _registry, _principal = boundary
    payload = _preflight(boundary)
    _admit_and_complete(boundary, payload)
    with patch("hysp_mail.features.managed_mail.ingest.get_object_metadata", return_value=_metadata(boundary, payload)):
        with patch("hysp_mail.features.managed_mail.ingest.fetch_eml", side_effect=ObjectSizeExceeded("secret provider error")):
            with pytest.raises(ManagedInboundUnverifiable, match="differs from stored evidence") as error:
                _process_inbound_message(_notification(boundary, payload), db)
            assert "secret provider error" not in str(error.value)
        with patch("hysp_mail.features.managed_mail.ingest.fetch_eml", return_value=RAW[:-1]):
            with pytest.raises(ManagedInboundUnverifiable, match="differs from stored evidence"):
                _process_inbound_message(_notification(boundary, payload), db)
    assert db.query(MailMessage).count() == 0
    assert db.get(ManagedMailInboundReceipt, int(payload["receipt_id"])).status == "pending"


def test_managed_receipt_indexes_once_without_legacy_holder_or_rule_eval(boundary):
    db, resource, epoch, _registry, _principal = boundary
    payload = _preflight(boundary)
    _admit_and_complete(boundary, payload)
    notification = _notification(boundary, payload)
    with (
        patch("hysp_mail.features.managed_mail.ingest.get_object_metadata", return_value=_metadata(boundary, payload)),
        patch("hysp_mail.features.managed_mail.ingest.fetch_eml", return_value=RAW) as fetch,
    ):
        result = _process_inbound_message(notification, db)
        replay = _process_inbound_message(notification, db)
    fetch.assert_called_once_with("test-inbound", payload["object_key"], backend="r2", physical_account=ACCOUNT, max_bytes=len(RAW))
    assert result.mail_message_id == replay.mail_message_id
    assert result.publish_rule_eval is False
    assert db.query(MailMessage).count() == 1
    msg = db.query(MailMessage).one()
    thread = db.query(EmailThread).one()
    assert msg.is_managed and thread.is_managed
    assert msg.user_id is None and msg.group_id is None and thread.mailbox_id is None
    assert msg.managed_resource_id == resource.id == thread.managed_resource_id
    assert msg.managed_epoch_id == epoch.id == thread.managed_epoch_id
    assert db.get(ManagedMailInboundReceipt, int(payload["receipt_id"])).status == "indexed"


def test_transfer_blocks_old_receipt_and_never_rebinds_it_to_new_epoch(boundary):
    db, resource, epoch, registry, _principal = boundary
    payload = _preflight(boundary)
    replacement = ManagedMailEpoch(
        id=generate_snowflake_id(),
        resource_id=resource.id,
        epoch_number=2,
        beneficiary_ref="human_b",
        state=EPOCH_ACTIVE,
        opened_at=datetime.now(UTC),
    )
    epoch.state = EPOCH_SEALED
    epoch.sealed_at = datetime.now(UTC)
    resource.current_epoch_id = replacement.id
    registry.revision += 1
    db.add(replacement)
    db.commit()
    with patch("hysp_mail.features.managed_mail.ingest.get_object_metadata") as metadata:
        with pytest.raises(ManagedInboundUnverifiable):
            _process_inbound_message(_notification(boundary, payload), db)
        metadata.assert_not_called()
    assert db.query(MailMessage).count() == 0


def test_purge_watermark_blocks_replay_even_if_epoch_state_were_restored(boundary):
    db, resource, epoch, _registry, _principal = boundary
    payload = _preflight(boundary)
    db.add(
        ManagedMailPurgeWatermark(
            resource_id=resource.id,
            epoch_id=epoch.id,
            purged_at=datetime.now(UTC),
            receipt_count=0,
            message_count=0,
            thread_count=0,
            object_count=0,
        )
    )
    db.commit()
    with pytest.raises(ManagedInboundUnverifiable):
        _process_inbound_message(_notification(boundary, payload), db)
    with pytest.raises(ManagedMailError):
        _preflight(boundary)


def test_preflight_rejects_mismatched_managed_registry_source(boundary):
    db, resource, _epoch, registry, _principal = boundary
    registry.source_ref = str(resource.id)
    db.commit()
    with pytest.raises(ManagedMailError, match="Recipient cannot receive managed mail"):
        _preflight(boundary)


def test_managed_keys_cannot_enter_legacy_ingestion_or_overwrite(boundary):
    db, _resource, _epoch, _registry, _principal = boundary
    object_key = "managed/1/2/inbound/3.eml"
    assert is_reserved_mail_namespace(object_key)
    with patch("hysp_mail.processor.ingestion.fetch_eml") as fetch:
        with pytest.raises(ManagedInboundUnverifiable):
            _process_inbound_message({"envelopeTo": "legacy@bizs.dev", "objectKey": object_key}, db)
        with pytest.raises(ManagedInboundUnverifiable):
            delete_inbound_mail_by_r2_key(db, object_key)
    fetch.assert_not_called()


@pytest.mark.parametrize("object_key", ["bizs.app/alice/old.eml", "outbound/bizs.app/alice/old.eml"])
def test_address_prefix_keys_are_not_reserved(boundary, object_key):
    db, _resource, _epoch, _registry, _principal = boundary
    assert not is_reserved_mail_namespace(object_key)
    with patch("hysp_mail.processor.ingestion.fetch_eml") as fetch:
        result = _process_inbound_message({"envelopeTo": "legacy@bizs.dev", "objectKey": object_key}, db)
    assert result.mail_message_id is None
    fetch.assert_not_called()


def test_verified_legacy_recipient_uses_ordinary_ingress(boundary):
    db, _resource, _epoch, registry, principal = boundary
    registry.owner_kind = "user_primary"
    registry.owner_ref = "25"
    registry.source_ref = "25"
    registry.address_kind = "legacy"
    registry.service_identity_id = None
    db.add(User(id=25, email=ADDRESS, name="Legacy", is_active=True))
    db.commit()
    result = preflight_inbound_receipt(
        db,
        principal=principal,
        address=ADDRESS,
        storage_backend="r2",
        physical_account=ACCOUNT,
        bucket="test-inbound",
    )
    assert result == {"managed": False}
    assert db.query(ManagedMailInboundReceipt).count() == 0


def test_preflight_rejects_purged_and_suspended_epoch(boundary):
    db, resource, epoch, _registry, _principal = boundary
    resource.safety_suspension_mode = "all"
    db.commit()
    with pytest.raises(ManagedMailError):
        _preflight(boundary)
    resource.safety_suspension_mode = "none"
    epoch.state = EPOCH_PURGED
    db.commit()
    with pytest.raises(ManagedMailError):
        _preflight(boundary)
