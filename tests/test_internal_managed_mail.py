"""Managed-mail control-plane authentication and command tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.managed_service import hash_service_credential
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    ADDRESS_CLAIM_APPROVED,
    ADDRESS_CLAIM_CANCELLED,
    ADDRESS_CLAIM_EXPIRED,
    ADDRESS_RECOVERY_HOLD,
    ADDRESS_RETIRED,
    EPOCH_PURGED,
    RESOURCE_PROVISIONING,
    RESOURCE_PURGED,
    AddressClaim,
    AddressRegistry,
    ManagedMailCommand,
    ManagedMailEpoch,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.features.managed_mail.policy import CLAIM_SCOPE
from hysp_mail.utils.snowflake import generate_snowflake_id

TOKEN = "bms_test_control_plane_secret"
SCOPES = ["managed-mail:claims", "managed-mail:claims:review", "managed-mail:resources", "managed-mail:read"]


@pytest.fixture
def managed_client(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    monkeypatch.setenv("R2_INBOUND_BUCKET", "test-inbound")
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{'a' * 32}.r2.cloudflarestorage.com")
    get_settings.cache_clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    identity = PlatformServiceIdentity(
        id=generate_snowflake_id(),
        name="marketplace-test",
        credential_hash=hash_service_credential(TOKEN),
        credential_prefix=TOKEN[:12],
        scopes=SCOPES,
        allowed_domain="bizs.app",
        environment="test",
        resource_prefix="mailbox_",
        is_active=True,
    )
    session.add(identity)
    session.commit()

    def override_get_db():
        yield session

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app), session, identity
    session.close()
    get_settings.cache_clear()


def _headers(operation_id: str | None = None, *, token: str = TOKEN) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if operation_id:
        headers["Idempotency-Key"] = operation_id
    return headers


def _reserve(tc: TestClient, operation_id: str, local_part: str = "team-alpha") -> dict:
    response = tc.post(
        "/api/v1/internal/managed-mail/address-claims",
        headers=_headers(operation_id),
        json={
            "local_part": local_part,
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )
    assert response.status_code in {200, 201}, response.text
    return response.json()


def _ensure(tc: TestClient, claim_id: str, operation_id: str = "op-resource") -> dict:
    response = tc.put(
        "/api/v1/internal/managed-mail/resources/mailbox_1",
        headers=_headers(operation_id),
        json={
            "platform_resource_ref": "mailbox_1",
            "claim_id": claim_id,
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )
    assert response.status_code in {200, 201}, response.text
    return response.json()


def _activate(tc: TestClient, resource_id: str, operation_id: str, *, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource_id}/transitions",
        headers=_headers(operation_id),
        json={
            "action": "activate",
            "expected_revision": 1,
            "entitlement_revision": 1,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=1)).isoformat(),
            "read_access_until": (now + timedelta(days=30)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _mark_purge_complete(db, resource_id: str) -> ManagedMailResource:
    resource = db.get(ManagedMailResource, int(resource_id))
    assert resource is not None
    epoch = db.get(ManagedMailEpoch, resource.current_epoch_id)
    assert epoch is not None
    resource.lifecycle_state = RESOURCE_PURGED
    resource.purged_at = datetime.now(UTC)
    epoch.state = EPOCH_PURGED
    epoch.purged_at = resource.purged_at
    db.add(
        ManagedMailPurgeWatermark(
            resource_id=resource.id,
            epoch_id=epoch.id,
            purged_at=resource.purged_at,
            physical_accounts_verified=True,
            receipt_count=0,
            message_count=0,
            thread_count=0,
            object_count=0,
        )
    )
    registry = db.get(AddressRegistry, resource.normalized_address)
    assert registry is not None
    registry.state = ADDRESS_RECOVERY_HOLD
    registry.recovery_expires_at = resource.recovery_expires_at
    db.commit()
    return resource


def test_managed_identity_must_match_the_current_environment(managed_client):
    tc, db, identity = managed_client
    identity.environment = "production"
    db.commit()

    response = tc.post(
        "/api/v1/internal/managed-mail/address-claims",
        headers=_headers("op-wrong-environment"),
        json={
            "local_part": "environment-bound",
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )

    assert response.status_code == 401


def test_internal_api_rejects_missing_and_wrong_credentials(managed_client):
    tc, _db, _identity = managed_client
    payload = {
        "local_part": "hello",
        "organization_ref": "org_1",
        "beneficiary_ref": "person_1",
        "actor_ref": "actor_1",
    }
    assert tc.post("/api/v1/internal/managed-mail/address-claims", json=payload).status_code == 401
    assert (
        tc.post(
            "/api/v1/internal/managed-mail/address-claims",
            headers=_headers("op-bad", token="wrong"),
            json=payload,
        ).status_code
        == 401
    )


def test_scope_is_checked_per_endpoint(managed_client):
    tc, db, identity = managed_client
    identity.scopes = [CLAIM_SCOPE]
    db.commit()
    claim = _reserve(tc, "op-scope-claim")
    response = tc.get(
        f"/api/v1/internal/managed-mail/address-claims/{claim['claim_id']}",
        headers=_headers(),
    )
    assert response.status_code == 403


def test_reservation_rejects_local_parts_invalid_for_delivery(managed_client):
    tc, _db, _identity = managed_client

    response = tc.post(
        "/api/v1/internal/managed-mail/address-claims",
        headers=_headers("op-invalid-local-part"),
        json={
            "local_part": "team..alpha",
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_local_part"


def test_operation_id_is_trimmed_and_rejects_non_printable_ascii(managed_client):
    tc, db, _identity = managed_client
    first = _reserve(tc, " normalized-key ", "normalized-key")
    replay = _reserve(tc, "normalized-key", "normalized-key")
    assert replay == {**first, "replayed": True}
    assert db.query(ManagedMailCommand).count() == 1

    operation = tc.get(
        "/api/v1/internal/managed-mail/operations/%20normalized-key%20",
        headers=_headers(),
    )
    assert operation.status_code == 200
    assert operation.json()["operation_id"] == "normalized-key"
    assert operation.json()["response_status"] == 201

    rejected = tc.post(
        "/api/v1/internal/managed-mail/address-claims",
        headers=_headers("\x7f"),
        json={
            "local_part": "non-printable-key",
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "invalid_operation_id"

    invalid_status = tc.get(
        "/api/v1/internal/managed-mail/operations/%7F",
        headers=_headers(),
    )
    assert invalid_status.status_code == 422
    assert invalid_status.json()["detail"]["code"] == "invalid_operation_id"


def test_lifecycle_event_rejects_non_opaque_operation_id(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-opaque-claim", "opaque-event-id")
    resource = _ensure(tc, claim["claim_id"], "op-opaque-resource")
    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("private@example.com"),
        json={"action": "activate", "expected_revision": 1, "actor_ref": "actor_1"},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_operation_id"
    assert db.query(ManagedMailCommand).count() == 2


def test_operation_status_supports_printable_keys_with_slashes(managed_client):
    tc, _db, _identity = managed_client
    _reserve(tc, "claim/with/slashes", "slash-key")

    operation = tc.get(
        "/api/v1/internal/managed-mail/operations/claim/with/slashes",
        headers=_headers(),
    )

    assert operation.status_code == 200
    assert operation.json()["operation_id"] == "claim/with/slashes"
    assert operation.json()["response_status"] == 201


def test_reservation_is_idempotent_and_changed_request_conflicts(managed_client):
    tc, db, _identity = managed_client
    first = _reserve(tc, "op-claim-1")
    replay = _reserve(tc, "op-claim-1")
    assert replay == {**first, "replayed": True}
    assert db.query(ManagedMailCommand).count() == 1

    changed = tc.post(
        "/api/v1/internal/managed-mail/address-claims",
        headers=_headers("op-claim-1"),
        json={
            "local_part": "team-beta",
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "idempotency_conflict"


@pytest.mark.parametrize("local_part", ["support", "support-team", "adm1n", "hysp"])
def test_protected_local_part_requires_review_before_reservation(managed_client, local_part: str):
    tc, _db, _identity = managed_client
    pending = _reserve(tc, f"op-protected-{local_part}", local_part)
    assert pending["status"] == "pending"
    assert pending["review_class"] == "protected"

    approved = tc.post(
        f"/api/v1/internal/managed-mail/address-claims/{pending['claim_id']}/transitions",
        headers=_headers("op-review"),
        json={"action": "approve", "actor_ref": "reviewer_1", "reason_code": "approved_brand_use"},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["expires_at"] is not None


def test_pending_protected_claim_can_cancel_after_unrelated_occupancy(managed_client):
    tc, db, identity = managed_client
    pending = _reserve(tc, "op-pending-cancel-claim", "support-team")
    db.add(
        AddressRegistry(
            normalized_address="support-team@bizs.app",
            state=ADDRESS_ASSIGNED,
            address_kind="managed",
            owner_kind="managed_mailbox",
            owner_ref="other-resource",
            source_ref="other-resource",
            service_identity_id=identity.id,
            organization_ref="org_2",
            beneficiary_ref="person_2",
            managed_resource_ref="other-resource",
            revision=1,
            policy_version="managed-mail-v1",
        )
    )
    db.commit()

    cancelled = tc.post(
        f"/api/v1/internal/managed-mail/address-claims/{pending['claim_id']}/transitions",
        headers=_headers("op-pending-cancel"),
        json={"action": "cancel", "actor_ref": "actor_1", "reason_code": "no_longer_needed"},
    )

    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == ADDRESS_CLAIM_CANCELLED
    registry = db.get(AddressRegistry, "support-team@bizs.app")
    assert registry is not None
    assert registry.owner_ref == "other-resource"


def test_ensure_resource_replays_without_creating_another_epoch(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-claim-resource")
    first = _ensure(tc, claim["claim_id"])
    replay = _ensure(tc, claim["claim_id"])
    assert replay == {**first, "replayed": True}
    assert first["safety_suspension_mode"] == "none"
    assert first["effective_restriction_mode"] == "all"
    assert db.query(ManagedMailResource).count() == 1
    assert db.query(ManagedMailEpoch).count() == 1

    operation = tc.get(
        "/api/v1/internal/managed-mail/operations/op-resource",
        headers=_headers(),
    )
    assert operation.status_code == 200
    assert operation.json()["response_status"] == 201


def test_resource_prefix_requires_a_namespace_boundary(managed_client):
    tc, db, identity = managed_client
    identity.resource_prefix = "org_1"
    db.commit()
    claim = _reserve(tc, "op-boundary-claim", "prefix-boundary")

    denied = tc.put(
        "/api/v1/internal/managed-mail/resources/org_10:mailbox_1",
        headers=_headers("op-boundary-denied"),
        json={
            "platform_resource_ref": "org_10:mailbox_1",
            "claim_id": claim["claim_id"],
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "resource_prefix_denied"

    allowed = tc.put(
        "/api/v1/internal/managed-mail/resources/org_1:mailbox_1",
        headers=_headers("op-boundary-allowed"),
        json={
            "platform_resource_ref": "org_1:mailbox_1",
            "claim_id": claim["claim_id"],
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )
    assert allowed.status_code == 201, allowed.text


def test_current_resource_prefix_restricts_reads_replays_and_operation_status(managed_client):
    tc, db, identity = managed_client
    claim = _reserve(tc, "op-prefix-claim")
    resource = _ensure(tc, claim["claim_id"], "op-prefix-resource")
    active = _activate(tc, resource["resource_id"], "op-prefix-active")

    identity.resource_prefix = "other_"
    db.commit()

    fetched = tc.get(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}",
        headers=_headers(),
    )
    assert fetched.status_code == 403
    assert fetched.json()["detail"]["code"] == "resource_prefix_denied"

    replay = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-prefix-active"),
        json={
            "action": "activate",
            "expected_revision": 1,
            "entitlement_revision": 1,
            "actor_ref": "actor_1",
            "term_expires_at": active["term_expires_at"],
            "read_access_until": active["read_access_until"],
            "recovery_expires_at": active["recovery_expires_at"],
        },
    )
    assert replay.status_code == 403
    assert replay.json()["detail"]["code"] == "resource_prefix_denied"

    operation = tc.get(
        "/api/v1/internal/managed-mail/operations/op-prefix-active",
        headers=_headers(),
    )
    assert operation.status_code == 403
    assert operation.json()["detail"]["code"] == "resource_prefix_denied"


def test_managed_errors_are_no_store_and_replayed(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-error-replay-claim")
    resource = _ensure(tc, claim["claim_id"], "op-error-replay-resource")
    request = {
        "action": "activate",
        "expected_revision": 1,
        "actor_ref": "actor_1",
    }

    first = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-error-replay"),
        json=request,
    )
    assert first.status_code == 409
    assert first.headers["cache-control"] == "private, no-store"
    assert first.json()["detail"]["code"] == "term_expired"
    failed_command = db.get(ManagedMailCommand, (_identity.id, "op-error-replay"))
    assert failed_command is not None
    assert failed_command.status == "failed"

    persisted = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert persisted is not None
    now = datetime.now(UTC)
    persisted.term_expires_at = now + timedelta(days=1)
    persisted.read_access_until = now + timedelta(days=30)
    persisted.recovery_expires_at = now + timedelta(days=90)
    db.commit()

    replay = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-error-replay"),
        json=request,
    )
    assert replay.status_code == 409
    assert replay.json() == first.json()

    operation = tc.get(
        "/api/v1/internal/managed-mail/operations/op-error-replay",
        headers=_headers(),
    )
    assert operation.status_code == 200
    assert operation.json()["response_status"] == 409
    assert operation.json()["response"] == first.json()["detail"]


def test_failed_missing_resource_operation_replays_and_remains_readable(managed_client):
    tc, _db, _identity = managed_client
    request = {
        "action": "suspend",
        "expected_revision": 1,
        "actor_ref": "actor_1",
        "reason_code": "security_review",
        "safety_suspension_mode": "all",
    }

    first = tc.post(
        "/api/v1/internal/managed-mail/resources/999/transitions",
        headers=_headers("op-missing-resource"),
        json=request,
    )
    assert first.status_code == 404
    assert first.json()["detail"]["code"] == "resource_not_found"

    replay = tc.post(
        "/api/v1/internal/managed-mail/resources/999/transitions",
        headers=_headers("op-missing-resource"),
        json=request,
    )
    assert replay.status_code == 404
    assert replay.json() == first.json()

    operation = tc.get(
        "/api/v1/internal/managed-mail/operations/op-missing-resource",
        headers=_headers(),
    )
    assert operation.status_code == 200
    assert operation.json()["response_status"] == 404
    assert operation.json()["response"] == first.json()["detail"]


def test_failed_resource_operation_obeys_current_resource_prefix(managed_client):
    tc, db, identity = managed_client
    claim = _reserve(tc, "op-failed-prefix-claim")
    resource = _ensure(tc, claim["claim_id"], "op-failed-prefix-resource")
    request = {
        "action": "activate",
        "expected_revision": 1,
        "actor_ref": "actor_1",
    }
    first = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-failed-prefix-transition"),
        json=request,
    )
    assert first.status_code == 409
    assert first.json()["detail"]["code"] == "term_expired"

    identity.resource_prefix = "other_"
    db.commit()

    replay = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-failed-prefix-transition"),
        json=request,
    )
    assert replay.status_code == 403
    assert replay.json()["detail"]["code"] == "resource_prefix_denied"

    operation = tc.get(
        "/api/v1/internal/managed-mail/operations/op-failed-prefix-transition",
        headers=_headers(),
    )
    assert operation.status_code == 403
    assert operation.json()["detail"]["code"] == "resource_prefix_denied"


def test_authentication_errors_are_no_store(managed_client):
    tc, _db, _identity = managed_client
    response = tc.get("/api/v1/internal/managed-mail/address-claims/1")
    assert response.status_code == 401
    assert response.headers["cache-control"] == "private, no-store"


def test_entitlement_deadlines_require_a_positive_read_retention_window(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-zero-retention-claim", "zero-retention")
    resource = _ensure(tc, claim["claim_id"], "op-zero-retention-resource")
    now = datetime.now(UTC)
    term = now + timedelta(days=30)

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-zero-retention"),
        json={
            "action": "activate",
            "expected_revision": 1,
            "entitlement_revision": 1,
            "actor_ref": "actor_1",
            "term_expires_at": term.isoformat(),
            "read_access_until": term.isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_lifecycle_deadline"


def test_resource_revision_and_deadline_regression_are_rejected(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-claim-revision")
    resource = _ensure(tc, claim["claim_id"], "op-resource-revision")
    now = datetime.now(UTC)
    activate = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-activate"),
        json={
            "action": "activate",
            "expected_revision": 1,
            "entitlement_revision": 1,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=30)).isoformat(),
            "read_access_until": (now + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    )
    assert activate.status_code == 200, activate.text
    assert activate.json()["revision"] == 2

    stale = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-stale"),
        json={
            "action": "suspend",
            "expected_revision": 1,
            "actor_ref": "actor_1",
            "reason_code": "security_review",
            "safety_suspension_mode": "all",
        },
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "revision_conflict"

    regressed = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-regressed"),
        json={
            "action": "renew",
            "expected_revision": 2,
            "entitlement_revision": 2,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=1)).isoformat(),
            "read_access_until": (now + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    )
    assert regressed.status_code == 409
    assert regressed.json()["detail"]["code"] == "deadline_regression"


def test_deadlines_require_entitlement_revision(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-deadline-guard-claim")
    resource = _ensure(tc, claim["claim_id"], "op-deadline-guard-resource")
    active = _activate(tc, resource["resource_id"], "op-deadline-guard-active")
    now = datetime.now(UTC)

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-deadline-without-revision"),
        json={
            "action": "renew",
            "expected_revision": active["revision"],
            "actor_ref": "actor_1",
            "read_access_until": (now - timedelta(seconds=1)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "entitlement_revision_required"


def test_lifecycle_deadlines_require_timezone_offsets(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-naive-deadline-claim", "naive-deadline")
    resource = _ensure(tc, claim["claim_id"], "op-naive-deadline-resource")
    now = datetime.now(UTC).replace(tzinfo=None)

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-naive-deadline"),
        json={
            "action": "activate",
            "expected_revision": 1,
            "entitlement_revision": 1,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=30)).isoformat(),
            "read_access_until": (now + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    )

    assert response.status_code == 422
    assert "timezone offset" in response.text


def test_equivalent_timestamp_offsets_replay_the_same_request(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-offset-claim")
    resource = _ensure(tc, claim["claim_id"], "op-offset-resource")
    now = datetime.now(UTC).replace(microsecond=0)
    request = {
        "action": "activate",
        "expected_revision": 1,
        "entitlement_revision": 1,
        "actor_ref": "actor_1",
        "term_expires_at": (now + timedelta(days=30)).isoformat(),
        "read_access_until": (now + timedelta(days=60)).isoformat(),
        "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
    }
    first = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-offset-active"),
        json=request,
    )
    assert first.status_code == 200, first.text

    offset = timezone(timedelta(hours=-7))
    replay_request = {
        **request,
        "term_expires_at": datetime.fromisoformat(request["term_expires_at"]).astimezone(offset).isoformat(),
        "read_access_until": datetime.fromisoformat(request["read_access_until"]).astimezone(offset).isoformat(),
        "recovery_expires_at": datetime.fromisoformat(request["recovery_expires_at"]).astimezone(offset).isoformat(),
    }
    replay = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-offset-active"),
        json=replay_request,
    )

    assert replay.status_code == 200, replay.text
    assert replay.json() == {**first.json(), "replayed": True}


def test_all_access_suspension_survives_lifecycle_and_transfer(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-suspension-claim")
    resource = _ensure(tc, claim["claim_id"], "op-suspension-resource")
    active = _activate(tc, resource["resource_id"], "op-suspension-active")

    suspended = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-suspension-all"),
        json={
            "action": "suspend",
            "expected_revision": active["revision"],
            "actor_ref": "operator_1",
            "reason_code": "abuse_review",
            "safety_suspension_mode": "all",
        },
    )
    assert suspended.status_code == 200, suspended.text
    assert suspended.json()["safety_suspension_mode"] == "all"

    read_only = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-suspension-read-only"),
        json={
            "action": "read-only",
            "expected_revision": suspended.json()["revision"],
            "actor_ref": "actor_1",
        },
    )
    assert read_only.status_code == 200, read_only.text
    assert read_only.json()["safety_suspension_mode"] == "all"

    renewed = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-suspension-renew"),
        json={
            "action": "renew",
            "expected_revision": read_only.json()["revision"],
            "entitlement_revision": 2,
            "actor_ref": "actor_1",
            "term_expires_at": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
            "read_access_until": (datetime.now(UTC) + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (datetime.now(UTC) + timedelta(days=90)).isoformat(),
        },
    )
    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["safety_suspension_mode"] == "all"

    transferred = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-suspension-transfer"),
        json={
            "action": "transfer",
            "expected_revision": renewed.json()["revision"],
            "actor_ref": "actor_1",
            "beneficiary_ref": "person_2",
            "old_epoch_purge_at": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
        },
    )
    assert transferred.status_code == 200, transferred.text
    assert transferred.json()["safety_suspension_mode"] == "all"
    assert db.query(ManagedMailEpoch).filter(ManagedMailEpoch.resource_id == int(resource["resource_id"])).count() == 2

    unsuspended = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-suspension-clear"),
        json={
            "action": "unsuspend",
            "expected_revision": transferred.json()["revision"],
            "actor_ref": "operator_1",
            "reason_code": "abuse_review_cleared",
        },
    )
    assert unsuspended.status_code == 200, unsuspended.text
    assert unsuspended.json()["safety_suspension_mode"] == "none"
    assert unsuspended.json()["effective_restriction_mode"] == "none"


def test_outbound_safety_suspension_survives_renewal(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-outbound-suspension-claim")
    resource = _ensure(tc, claim["claim_id"], "op-outbound-suspension-resource")
    active = _activate(tc, resource["resource_id"], "op-outbound-suspension-active")

    suspended = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-outbound-suspension-set"),
        json={
            "action": "suspend",
            "expected_revision": active["revision"],
            "actor_ref": "operator_1",
            "reason_code": "delivery_review",
            "safety_suspension_mode": "outbound",
        },
    ).json()
    read_only = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-outbound-suspension-read-only"),
        json={"action": "read-only", "expected_revision": suspended["revision"], "actor_ref": "actor_1"},
    ).json()
    now = datetime.now(UTC)
    renewed = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-outbound-suspension-renew"),
        json={
            "action": "renew",
            "expected_revision": read_only["revision"],
            "entitlement_revision": 2,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=30)).isoformat(),
            "read_access_until": (now + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    )

    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["safety_suspension_mode"] == "outbound"
    assert renewed.json()["effective_restriction_mode"] == "outbound"


def test_suspend_requires_reason_and_cannot_weaken_existing_suspension(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-suspend-reason-claim")
    resource = _ensure(tc, claim["claim_id"], "op-suspend-reason-resource")
    active = _activate(tc, resource["resource_id"], "op-suspend-reason-active")

    missing_reason = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-suspend-reason-missing"),
        json={
            "action": "suspend",
            "expected_revision": active["revision"],
            "actor_ref": "operator_1",
            "safety_suspension_mode": "all",
        },
    )
    assert missing_reason.status_code == 422
    assert missing_reason.json()["detail"]["code"] == "reason_code_required"

    suspended = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-suspend-reason-set"),
        json={
            "action": "suspend",
            "expected_revision": active["revision"],
            "actor_ref": "operator_1",
            "reason_code": "abuse_review",
            "safety_suspension_mode": "all",
        },
    ).json()
    weakened = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-suspend-reason-weaken"),
        json={
            "action": "suspend",
            "expected_revision": suspended["revision"],
            "actor_ref": "operator_1",
            "reason_code": "delivery_only",
            "safety_suspension_mode": "outbound",
        },
    )

    assert weakened.status_code == 409
    assert weakened.json()["detail"]["code"] == "suspension_weakening_requires_unsuspend"


def test_unsuspend_requires_audit_reason(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-unsuspend-reason-claim")
    resource = _ensure(tc, claim["claim_id"], "op-unsuspend-reason-resource")
    active = _activate(tc, resource["resource_id"], "op-unsuspend-reason-active")
    suspended = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-unsuspend-reason-suspend"),
        json={
            "action": "suspend",
            "expected_revision": active["revision"],
            "actor_ref": "operator_1",
            "reason_code": "abuse_review",
            "safety_suspension_mode": "all",
        },
    ).json()

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-unsuspend-reason-missing"),
        json={
            "action": "unsuspend",
            "expected_revision": suspended["revision"],
            "actor_ref": "operator_1",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "reason_code_required"


def test_read_only_unsuspend_keeps_outbound_disabled(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-read-only-unsuspend-claim")
    resource = _ensure(tc, claim["claim_id"], "op-read-only-unsuspend-resource")
    active = _activate(tc, resource["resource_id"], "op-read-only-unsuspend-active")
    suspended = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-read-only-unsuspend-all"),
        json={
            "action": "suspend",
            "expected_revision": active["revision"],
            "actor_ref": "operator_1",
            "reason_code": "abuse_review",
            "safety_suspension_mode": "all",
        },
    ).json()
    read_only = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-read-only-unsuspend-read-only"),
        json={
            "action": "read-only",
            "expected_revision": suspended["revision"],
            "actor_ref": "actor_1",
        },
    ).json()

    unsuspended = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-read-only-unsuspend-clear"),
        json={
            "action": "unsuspend",
            "expected_revision": read_only["revision"],
            "actor_ref": "operator_1",
            "reason_code": "abuse_review_cleared",
        },
    )

    assert unsuspended.status_code == 200, unsuspended.text
    assert unsuspended.json()["lifecycle_state"] == "read_only"
    assert unsuspended.json()["safety_suspension_mode"] == "none"
    assert unsuspended.json()["effective_restriction_mode"] == "outbound"


def test_read_only_resource_purge_moves_active_epoch_to_purging(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-read-only-purge-claim")
    resource = _ensure(tc, claim["claim_id"], "op-read-only-purge-resource")
    active = _activate(tc, resource["resource_id"], "op-read-only-purge-active")
    persisted = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert persisted is not None
    persisted.read_access_until = datetime.now(UTC) + timedelta(days=30)
    db.commit()

    read_only = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-read-only-purge-read-only"),
        json={"action": "read-only", "expected_revision": active["revision"], "actor_ref": "actor_1"},
    )
    assert read_only.status_code == 200, read_only.text

    persisted.read_access_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    purging = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-read-only-purge-start"),
        json={"action": "purge", "expected_revision": persisted.revision, "actor_ref": "actor_1"},
    )

    assert purging.status_code == 200, purging.text
    epoch = db.get(ManagedMailEpoch, persisted.current_epoch_id)
    assert epoch is not None
    assert epoch.state == "purging"


def test_sqlite_epoch_index_allows_history_but_one_current_epoch(managed_client):
    _tc, db, _identity = managed_client
    sql = db.scalar(text("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'uq_managed_mail_active_epoch'"))

    assert sql is not None
    assert "WHERE state IN ('provisioning', 'active')" in sql


def test_transfer_snapshots_old_epoch_purge_deadline(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-claim-transfer")
    resource = _ensure(tc, claim["claim_id"], "op-resource-transfer")
    now = datetime.now(UTC)
    activated = _activate(tc, resource["resource_id"], "op-transfer-activate", now=now)
    purge_at = now + timedelta(days=30)
    transferred = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-transfer"),
        json={
            "action": "transfer",
            "expected_revision": activated["revision"],
            "actor_ref": "actor_1",
            "beneficiary_ref": "person_2",
            "old_epoch_purge_at": purge_at.isoformat(),
        },
    )
    assert transferred.status_code == 200, transferred.text
    assert transferred.json()["beneficiary_ref"] == "person_2"
    assert db.get(ManagedMailResource, int(resource["resource_id"])).sso_revocation_version == 2
    epochs = db.query(ManagedMailEpoch).order_by(ManagedMailEpoch.epoch_number).all()
    assert [epoch.state for epoch in epochs] == ["sealed", "active"]
    assert epochs[0].content_purge_at is not None


def test_transfer_rejects_elapsed_absolute_entitlement_deadlines(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-expired-transfer-claim")
    resource = _ensure(tc, claim["claim_id"], "op-expired-transfer-resource")
    active = _activate(tc, resource["resource_id"], "op-expired-transfer-active")
    persisted = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert persisted is not None
    persisted.term_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-expired-transfer"),
        json={
            "action": "transfer",
            "expected_revision": active["revision"],
            "actor_ref": "actor_1",
            "beneficiary_ref": "person_2",
            "old_epoch_purge_at": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "term_expired"


def test_retired_resource_keeps_permanent_registry_tombstone(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-claim-retire")
    resource = _ensure(tc, claim["claim_id"], "op-resource-retire")
    _activate(tc, resource["resource_id"], "op-active-retire")
    persisted = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert persisted is not None
    persisted.lifecycle_state = RESOURCE_PURGED
    persisted.recovery_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    persisted.purged_at = datetime.now(UTC)
    epoch = db.get(ManagedMailEpoch, persisted.current_epoch_id)
    assert epoch is not None
    epoch.state = EPOCH_PURGED
    epoch.purged_at = persisted.purged_at
    registry = db.get(AddressRegistry, persisted.normalized_address)
    assert registry is not None
    registry.state = ADDRESS_RECOVERY_HOLD
    registry.recovery_expires_at = persisted.recovery_expires_at
    db.commit()

    retired = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-retire"),
        json={"action": "retire", "expected_revision": persisted.revision, "actor_ref": "actor_1"},
    )
    assert retired.status_code == 200, retired.text
    registry = db.get(AddressRegistry, "team-alpha@bizs.app")
    assert registry is not None
    assert registry.state == ADDRESS_RETIRED
    conflict = tc.post(
        "/api/v1/internal/managed-mail/address-claims",
        headers=_headers("op-reclaim-retired"),
        json={
            "local_part": "team-alpha",
            "organization_ref": "org_2",
            "beneficiary_ref": "person_3",
            "actor_ref": "actor_2",
        },
    )
    assert conflict.status_code == 409


def test_pending_protected_claim_can_expire_without_a_reservation(managed_client):
    tc, db, _identity = managed_client
    pending = _reserve(tc, "op-pending-expire-claim", "support-team")
    assert pending["status"] == "pending"
    assert pending["expires_at"] is None

    expired = tc.post(
        f"/api/v1/internal/managed-mail/address-claims/{pending['claim_id']}/transitions",
        headers=_headers("op-pending-expire"),
        json={"action": "expire", "actor_ref": "actor_1", "reason_code": "review_timeout"},
    )

    assert expired.status_code == 200, expired.text
    assert expired.json()["status"] == ADDRESS_CLAIM_EXPIRED
    assert db.get(AddressRegistry, pending["address"]) is None


def test_expire_rejects_an_unexpired_approved_claim(managed_client):
    tc, db, _identity = managed_client
    approved = _reserve(tc, "op-unexpired")

    response = tc.post(
        f"/api/v1/internal/managed-mail/address-claims/{approved['claim_id']}/transitions",
        headers=_headers("op-expire-too-early"),
        json={"action": "expire", "actor_ref": "actor_1", "reason_code": "cleanup"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "claim_not_expired"
    claim = db.get(AddressClaim, int(approved["claim_id"]))
    assert claim is not None
    assert claim.status == ADDRESS_CLAIM_APPROVED
    assert db.get(AddressRegistry, approved["address"]) is not None


def test_expired_registry_binding_mismatch_fails_closed(managed_client):
    tc, db, identity = managed_client
    original = _reserve(tc, "op-corrupt-source", "team-beta")
    original_claim = db.get(AddressClaim, int(original["claim_id"]))
    registry = db.get(AddressRegistry, "team-beta@bizs.app")
    assert original_claim is not None
    assert registry is not None
    expired_at = datetime.now(UTC) - timedelta(seconds=1)
    registry.normalized_address = "team-alpha@bizs.app"
    registry.reservation_expires_at = expired_at
    original_claim.expires_at = expired_at
    db.commit()

    response = tc.post(
        "/api/v1/internal/managed-mail/address-claims",
        headers=_headers("op-corrupt-replacement"),
        json={
            "local_part": "team-alpha",
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "registry_inconsistent"
    db.expire_all()
    persisted_claim = db.get(AddressClaim, original_claim.id)
    assert persisted_claim is not None
    assert persisted_claim.status == ADDRESS_CLAIM_APPROVED
    persisted_registry = db.get(AddressRegistry, "team-alpha@bizs.app")
    assert persisted_registry is not None
    assert persisted_registry.service_identity_id == identity.id


def test_expired_reservation_is_released_during_next_claim(managed_client):
    tc, db, _identity = managed_client
    original = _reserve(tc, "op-expiring")
    registry = db.get(AddressRegistry, "team-alpha@bizs.app")
    assert registry is not None
    registry.reservation_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    original_claim = db.get(AddressClaim, int(original["claim_id"]))
    assert original_claim is not None
    original_claim.expires_at = registry.reservation_expires_at
    db.commit()

    replacement = _reserve(tc, "op-after-expiry")

    assert replacement["claim_id"] != original["claim_id"]
    db.refresh(original_claim)
    assert original_claim.status == ADDRESS_CLAIM_EXPIRED


def test_resource_ensure_rejects_a_different_claim_for_same_resource(managed_client):
    tc, _db, _identity = managed_client
    first_claim = _reserve(tc, "op-first-claim")
    _ensure(tc, first_claim["claim_id"], "op-first-resource")
    second_claim = _reserve(tc, "op-second-claim", "team-beta")

    response = tc.put(
        "/api/v1/internal/managed-mail/resources/mailbox_1",
        headers=_headers("op-wrong-claim"),
        json={
            "platform_resource_ref": "mailbox_1",
            "claim_id": second_claim["claim_id"],
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "resource_identity_conflict"


def test_retirement_waits_for_recovery_deadline_and_is_terminal(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-terminal-claim")
    resource = _ensure(tc, claim["claim_id"], "op-terminal-resource")
    _activate(tc, resource["resource_id"], "op-terminal-active")
    persisted = _mark_purge_complete(db, resource["resource_id"])

    early = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-terminal-retire-early"),
        json={"action": "retire", "expected_revision": persisted.revision, "actor_ref": "actor_1"},
    )
    assert early.status_code == 409
    assert early.json()["detail"]["code"] == "retirement_not_due"

    persisted.recovery_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    retired = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-terminal-retire"),
        json={"action": "retire", "expected_revision": persisted.revision, "actor_ref": "actor_1"},
    ).json()
    invalid = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-terminal-reopen"),
        json={"action": "read-only", "expected_revision": retired["revision"], "actor_ref": "actor_1"},
    )
    assert invalid.status_code == 409
    assert invalid.json()["detail"]["code"] == "invalid_resource_transition"


def test_recovery_rejects_purged_state_without_verified_watermark(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-unverified-recovery-claim", "unverified-recovery")
    resource = _ensure(tc, claim["claim_id"], "op-unverified-recovery-resource")
    _activate(tc, resource["resource_id"], "op-unverified-recovery-active")
    purged = _mark_purge_complete(db, resource["resource_id"])
    db.delete(db.get(ManagedMailPurgeWatermark, (purged.id, purged.current_epoch_id)))
    db.commit()
    now = datetime.now(UTC)

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-unverified-recovery"),
        json={
            "action": "recover",
            "expected_revision": purged.revision,
            "entitlement_revision": 2,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=30)).isoformat(),
            "read_access_until": (now + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=120)).isoformat(),
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "old_epoch_not_purged"
    assert db.get(ManagedMailResource, purged.id).current_epoch_id == purged.current_epoch_id


@pytest.mark.parametrize("safety_mode", ["none", "outbound", "all"])
def test_purged_resource_can_recover_before_deadline(managed_client, safety_mode):
    tc, db, _identity = managed_client
    claim = _reserve(tc, f"op-recovery-claim-{safety_mode}")
    resource = _ensure(tc, claim["claim_id"], f"op-recovery-resource-{safety_mode}")
    active = _activate(tc, resource["resource_id"], f"op-recovery-active-{safety_mode}")
    if safety_mode != "none":
        suspended = tc.post(
            f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
            headers=_headers(f"op-recovery-suspend-{safety_mode}"),
            json={
                "action": "suspend",
                "expected_revision": active["revision"],
                "actor_ref": "operator_1",
                "reason_code": "safety_review",
                "safety_suspension_mode": safety_mode,
            },
        )
        assert suspended.status_code == 200, suspended.text
    purged = _mark_purge_complete(db, resource["resource_id"])
    previous_revocation = purged.sso_revocation_version
    previous_epoch_id = purged.current_epoch_id
    now = datetime.now(UTC)
    recovered = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers(f"op-recovery-{safety_mode}"),
        json={
            "action": "recover",
            "expected_revision": purged.revision,
            "entitlement_revision": 2,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=30)).isoformat(),
            "read_access_until": (now + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=120)).isoformat(),
        },
    )

    assert recovered.status_code == 200, recovered.text
    assert recovered.json()["lifecycle_state"] == "active"
    assert recovered.json()["safety_suspension_mode"] == safety_mode
    assert recovered.json()["effective_restriction_mode"] == safety_mode
    refreshed = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert refreshed.sso_revocation_version == previous_revocation + 1
    assert refreshed.current_epoch_id != previous_epoch_id
    assert db.query(ManagedMailEpoch).filter(ManagedMailEpoch.resource_id == int(resource["resource_id"])).count() == 2


def test_recovery_requires_a_fresh_entitlement_revision(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-fresh-recovery-claim")
    resource = _ensure(tc, claim["claim_id"], "op-fresh-recovery-resource")
    _activate(tc, resource["resource_id"], "op-fresh-recovery-active")
    purged = _mark_purge_complete(db, resource["resource_id"])

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-fresh-recovery"),
        json={
            "action": "recover",
            "expected_revision": purged.revision,
            "actor_ref": "actor_1",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "entitlement_revision_required"


def test_read_only_resource_requires_renew_instead_of_reactivation(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-reactivate-claim", "reactivate")
    resource = _ensure(tc, claim["claim_id"], "op-reactivate-resource")
    active = _activate(tc, resource["resource_id"], "op-reactivate-active")
    read_only = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-reactivate-read-only"),
        json={"action": "read-only", "expected_revision": active["revision"], "actor_ref": "actor_1"},
    ).json()

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-reactivate-rejected"),
        json={
            "action": "activate",
            "expected_revision": read_only["revision"],
            "actor_ref": "actor_1",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "invalid_resource_transition"


def test_expired_active_resource_can_enter_read_only_then_purge(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-expired-read-only-claim")
    resource = _ensure(tc, claim["claim_id"], "op-expired-read-only-resource")
    active = _activate(tc, resource["resource_id"], "op-expired-read-only-active")
    persisted = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert persisted is not None
    persisted.term_expires_at = datetime.now(UTC) - timedelta(days=31)
    persisted.read_access_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()

    read_only = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-expired-read-only"),
        json={"action": "read-only", "expected_revision": active["revision"], "actor_ref": "actor_1"},
    )
    assert read_only.status_code == 200, read_only.text
    assert read_only.json()["lifecycle_state"] == "read_only"
    assert read_only.json()["effective_restriction_mode"] == "all"

    purging = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-expired-purge"),
        json={"action": "purge", "expected_revision": read_only.json()["revision"], "actor_ref": "actor_1"},
    )
    assert purging.status_code == 200, purging.text
    assert purging.json()["lifecycle_state"] == "purging"


def test_provisioning_failure_requires_reason_and_permanently_retires_address(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-fail-claim", "failed-provision")
    resource = _ensure(tc, claim["claim_id"], "op-fail-resource")
    resource_id = int(resource["resource_id"])

    missing_reason = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource_id}/transitions",
        headers=_headers("op-fail-missing-reason"),
        json={"action": "fail", "expected_revision": 1, "actor_ref": "actor_1"},
    )
    assert missing_reason.status_code == 422
    assert missing_reason.json()["detail"]["code"] == "reason_code_required"
    persisted = db.get(ManagedMailResource, resource_id)
    assert persisted is not None
    assert persisted.lifecycle_state == RESOURCE_PROVISIONING

    failed = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource_id}/transitions",
        headers=_headers("op-fail-terminal"),
        json={
            "action": "fail",
            "expected_revision": 1,
            "actor_ref": "actor_1",
            "reason_code": "provider_setup_failed",
        },
    )
    assert failed.status_code == 200, failed.text
    assert failed.json()["lifecycle_state"] == "retired"

    persisted = db.get(ManagedMailResource, resource_id)
    assert persisted is not None
    epoch = db.get(ManagedMailEpoch, persisted.current_epoch_id)
    registry = db.get(AddressRegistry, persisted.normalized_address)
    assert epoch is not None
    assert epoch.state == EPOCH_PURGED
    assert epoch.sealed_at is not None
    assert epoch.purged_at is not None
    assert registry is not None
    assert registry.state == ADDRESS_RETIRED
    assert registry.retired_at is not None

    replay = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource_id}/transitions",
        headers=_headers("op-fail-terminal"),
        json={
            "action": "fail",
            "expected_revision": 1,
            "actor_ref": "actor_1",
            "reason_code": "provider_setup_failed",
        },
    )
    assert replay.status_code == 200
    assert replay.json() == {**failed.json(), "replayed": True}

    activation = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource_id}/transitions",
        headers=_headers("op-fail-activate"),
        json={
            "action": "activate",
            "expected_revision": failed.json()["revision"],
            "entitlement_revision": 1,
            "actor_ref": "actor_1",
            "term_expires_at": (datetime.now(UTC) + timedelta(days=30)).isoformat(),
            "read_access_until": (datetime.now(UTC) + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (datetime.now(UTC) + timedelta(days=90)).isoformat(),
        },
    )
    assert activation.status_code == 409
    assert activation.json()["detail"]["code"] == "invalid_resource_transition"

    reclaim = tc.post(
        "/api/v1/internal/managed-mail/address-claims",
        headers=_headers("op-fail-reclaim"),
        json={
            "local_part": "failed-provision",
            "organization_ref": "org_1",
            "beneficiary_ref": "person_1",
            "actor_ref": "actor_1",
        },
    )
    assert reclaim.status_code == 409
    assert reclaim.json()["detail"]["code"] == "address_unavailable"


def test_fail_rejects_non_provisioning_resource(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-fail-active-claim", "active-fail")
    resource = _ensure(tc, claim["claim_id"], "op-fail-active-resource")
    active = _activate(tc, resource["resource_id"], "op-fail-active")

    failed = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-fail-active-rejected"),
        json={
            "action": "fail",
            "expected_revision": active["revision"],
            "actor_ref": "actor_1",
            "reason_code": "not_applicable",
        },
    )
    assert failed.status_code == 409
    assert failed.json()["detail"]["code"] == "invalid_resource_transition"


def test_renew_updates_active_entitlement_without_lifecycle_side_effect(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-renew-claim")
    resource = _ensure(tc, claim["claim_id"], "op-renew-resource")
    active = _activate(tc, resource["resource_id"], "op-renew-active")
    now = datetime.now(UTC)

    renewed = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-renew"),
        json={
            "action": "renew",
            "expected_revision": active["revision"],
            "entitlement_revision": 2,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=60)).isoformat(),
            "read_access_until": (now + timedelta(days=90)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=120)).isoformat(),
        },
    )

    assert renewed.status_code == 200, renewed.text
    assert renewed.json()["lifecycle_state"] == "active"
    assert renewed.json()["applied_entitlement_revision"] == 2
    assert renewed.json()["current_epoch_id"] == active["current_epoch_id"]


def test_renew_rejects_resource_after_previous_read_deadline(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-expired-renew-claim")
    resource = _ensure(tc, claim["claim_id"], "op-expired-renew-resource")
    active = _activate(tc, resource["resource_id"], "op-expired-renew-active")
    persisted = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert persisted is not None
    original_epoch_id = persisted.current_epoch_id
    persisted.read_access_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    now = datetime.now(UTC)

    renewed = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-expired-renew"),
        json={
            "action": "renew",
            "expected_revision": active["revision"],
            "entitlement_revision": 2,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=60)).isoformat(),
            "read_access_until": (now + timedelta(days=90)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=120)).isoformat(),
        },
    )

    assert renewed.status_code == 409
    assert renewed.json()["detail"]["code"] == "read_access_expired"
    db.refresh(persisted)
    assert persisted.lifecycle_state == "active"
    assert persisted.applied_entitlement_revision == 1
    assert persisted.current_epoch_id == original_epoch_id


def test_purge_waits_for_deadline_and_only_starts_purging(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-purge-deadline-claim")
    resource = _ensure(tc, claim["claim_id"], "op-purge-deadline-resource")
    active = _activate(tc, resource["resource_id"], "op-purge-deadline-active")
    read_only = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-purge-deadline-read-only"),
        json={"action": "read-only", "expected_revision": active["revision"], "actor_ref": "actor_1"},
    ).json()

    early = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-purge-too-early"),
        json={"action": "purge", "expected_revision": read_only["revision"], "actor_ref": "actor_1"},
    )
    assert early.status_code == 409
    assert early.json()["detail"]["code"] == "purge_not_due"

    persisted = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert persisted is not None
    persisted.read_access_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    started = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-purge-start"),
        json={"action": "purge", "expected_revision": persisted.revision, "actor_ref": "actor_1"},
    )
    assert started.status_code == 200, started.text
    assert started.json()["lifecycle_state"] == "purging"
    epoch = db.get(ManagedMailEpoch, persisted.current_epoch_id)
    assert epoch is not None
    assert epoch.state == "purging"
    assert persisted.purged_at is None
    assert epoch.purged_at is None


def test_unrelated_action_rejects_entitlement_fields_without_advancing_revision(managed_client):
    tc, db, _identity = managed_client
    claim = _reserve(tc, "op-unrelated-entitlement-claim")
    resource = _ensure(tc, claim["claim_id"], "op-unrelated-entitlement-resource")
    now = datetime.now(UTC)

    response = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-unrelated-entitlement"),
        json={
            "action": "suspend",
            "expected_revision": 1,
            "entitlement_revision": 100,
            "actor_ref": "actor_1",
            "reason_code": "abuse_review",
            "safety_suspension_mode": "all",
            "term_expires_at": (now + timedelta(days=30)).isoformat(),
            "read_access_until": (now + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "entitlement_fields_not_allowed"
    persisted = db.get(ManagedMailResource, int(resource["resource_id"]))
    assert persisted is not None
    assert persisted.revision == 1
    assert persisted.applied_entitlement_revision == 0
    assert persisted.term_expires_at is None
    assert persisted.read_access_until is None
    assert persisted.recovery_expires_at is None


def test_get_resource_returns_lifecycle_deadlines(managed_client):
    tc, _db, _identity = managed_client
    claim = _reserve(tc, "op-deadline-claim")
    resource = _ensure(tc, claim["claim_id"], "op-deadline-resource")
    now = datetime.now(UTC)
    activated = tc.post(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}/transitions",
        headers=_headers("op-deadline-active"),
        json={
            "action": "activate",
            "expected_revision": 1,
            "entitlement_revision": 1,
            "actor_ref": "actor_1",
            "term_expires_at": (now + timedelta(days=30)).isoformat(),
            "read_access_until": (now + timedelta(days=60)).isoformat(),
            "recovery_expires_at": (now + timedelta(days=90)).isoformat(),
        },
    ).json()

    fetched = tc.get(
        f"/api/v1/internal/managed-mail/resources/{resource['resource_id']}",
        headers=_headers(),
    )

    assert fetched.status_code == 200
    assert fetched.json()["term_expires_at"] == activated["term_expires_at"]
    assert fetched.json()["read_access_until"] == activated["read_access_until"]
    assert fetched.json()["recovery_expires_at"] == activated["recovery_expires_at"]
