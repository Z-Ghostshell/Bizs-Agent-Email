"""Internal content isolation: independent issuer + service identity + current epoch."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.managed_content import sign_payload
from hysp_mail.auth.managed_service import hash_service_credential
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    EPOCH_ACTIVE,
    EPOCH_SEALED,
    RESOURCE_ACTIVE,
    RESOURCE_READ_ONLY,
    SUSPENSION_ALL,
    AddressClaim,
    AddressRegistry,
    ManagedMailCommand,
    ManagedMailEpoch,
    ManagedMailInboundReceipt,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.features.managed_mail.policy import CONTENT_READ_SCOPE, CONTENT_STATUS_SCOPE, READ_SCOPE

SERVICE_TOKEN = "bms_test_content_identity"
ASSERTION_KEY = "marketplace-independent-authority-key-for-tests"
CURSOR_KEY = "mail-owned-separate-cursor-signing-key-tests"
BASE = "/api/v1/internal/managed-mail/content/resources"
NOW = datetime.now(UTC)


@pytest.fixture
def content_client(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("MANAGED_CONTENT_ASSERTION_HMAC_KEY", ASSERTION_KEY)
    monkeypatch.setenv("MANAGED_CONTENT_CURSOR_HMAC_KEY", CURSOR_KEY)
    get_settings.cache_clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    db = maker()

    identity = PlatformServiceIdentity(
        id=1001,
        name="marketplace-content",
        credential_hash=hash_service_credential(SERVICE_TOKEN),
        credential_prefix=SERVICE_TOKEN[:12],
        scopes=[CONTENT_READ_SCOPE, CONTENT_STATUS_SCOPE],
        allowed_domain="bizs.app",
        environment="test",
        resource_prefix="mailbox_",
        is_active=True,
    )
    claim = AddressClaim(
        id=1002,
        service_identity_id=identity.id,
        normalized_address="robot@bizs.app",
        local_part="robot",
        domain="bizs.app",
        organization_ref="org_1",
        beneficiary_ref="person_1",
        status="approved",
        policy_version="v1",
        review_class="automatic",
    )
    registry = AddressRegistry(
        normalized_address=claim.normalized_address,
        state=ADDRESS_ASSIGNED,
        address_kind="managed",
        owner_kind="managed_mailbox",
        owner_ref="1003",
        source_ref="mailbox_1",
        service_identity_id=identity.id,
        organization_ref="org_1",
        beneficiary_ref="person_1",
        managed_resource_ref="mailbox_1",
        claim_id=claim.id,
        policy_version="v1",
    )
    resource = ManagedMailResource(
        id=1003,
        service_identity_id=identity.id,
        platform_resource_ref="mailbox_1",
        normalized_address=claim.normalized_address,
        provisioning_claim_id=claim.id,
        organization_ref="org_1",
        beneficiary_ref="person_1",
        lifecycle_state=RESOURCE_ACTIVE,
        current_epoch_id=1004,
        term_expires_at=NOW + timedelta(days=1),
        read_access_until=NOW + timedelta(days=30),
    )
    epoch = ManagedMailEpoch(id=1004, resource_id=resource.id, epoch_number=1, beneficiary_ref="person_1", state=EPOCH_ACTIVE, opened_at=NOW)
    db.add_all([identity, claim, registry, resource, epoch])
    db.flush()
    thread = EmailThread(
        id=1005,
        is_managed=True,
        managed_resource_id=resource.id,
        managed_epoch_id=epoch.id,
        subject="Only text",
        participants=["robot@bizs.app"],
        last_activity_at=NOW,
        message_count=3,
        status="active",
    )
    db.add(thread)
    db.flush()
    for n in range(3):
        receipt = ManagedMailInboundReceipt(
            id=1010 + n,
            resource_id=resource.id,
            epoch_id=epoch.id,
            normalized_address=registry.normalized_address,
            registry_revision=1,
            storage_backend="r2",
            bucket="test",
            object_key=f"managed/1003/1004/{n}.eml",
            expires_at=NOW + timedelta(days=1),
            status="indexed",
            indexed_at=NOW,
        )
        message = MailMessage(
            id=1020 + n,
            thread_id=thread.id,
            is_managed=True,
            managed_resource_id=resource.id,
            managed_epoch_id=epoch.id,
            managed_receipt_id=receipt.id,
            direction="inbound",
            from_address=f"from{n}@external.example",
            to_address=registry.normalized_address,
            subject="Only text",
            text_body=f"plain body {n}",
            html_body="<script>secret html</script>",
            attachment_meta=[{"filename": "secret.pdf"}],
            has_attachments=True,
            r2_object_key=receipt.object_key,
            r2_bucket=receipt.bucket,
            inbox_status="unread",
            occurred_at=NOW - timedelta(minutes=n),
        )
        db.add_all([receipt, message])
    db.commit()

    def override_get_db():
        yield db

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app), db, resource, registry, epoch, identity
    db.close()
    engine.dispose()
    get_settings.cache_clear()


def assertion(*, resource_id="1003", epoch_id="1004", operation="inbox.list/v1", scope="mail:read", **overrides):
    now = int(datetime.now(UTC).timestamp())
    payload = {
        "iss": "bizs-agent-marketplace",
        "aud": "hysp-mail:managed-content",
        "sub": "agent_1",
        "subject_kind": "agent",
        "beneficiary_ref": "person_1",
        "organization_ref": "org_1",
        "platform_resource_ref": "mailbox_1",
        "resource_id": resource_id,
        "epoch_id": epoch_id,
        "service_identity_id": "1001",
        "operation": operation,
        "scope": scope,
        "grant_revision": 1,
        "iat": now,
        "exp": now + 30,
    }
    payload.update(overrides)
    return sign_payload(payload, ASSERTION_KEY.encode())


def headers(*, token=None, credential=SERVICE_TOKEN, idempotency_key=None):
    result = {"Authorization": f"Bearer {credential}"}
    if token is not None:
        result["X-Marketplace-Assertion"] = token
    if idempotency_key is not None:
        result["Idempotency-Key"] = idempotency_key
    return result


def test_requires_independent_assertion_and_disabled_signing(content_client, monkeypatch):
    tc, _db, *_ = content_client
    path = f"{BASE}/1003/messages"
    assert tc.get(path, headers=headers()).status_code == 401
    assert tc.get(path, headers=headers(token=assertion(), credential="bms_wrong")).status_code == 401
    assert tc.get(path, headers=headers(token=assertion(), credential="bk_legacy")).status_code == 401
    assert tc.get(path, headers=headers(token=assertion()[:-1] + "x")).status_code == 401
    monkeypatch.delenv("MANAGED_CONTENT_ASSERTION_HMAC_KEY")
    get_settings.cache_clear()
    assert tc.get(path, headers=headers(token=assertion())).status_code == 503


@pytest.mark.parametrize(
    "overrides",
    [
        {"iss": "wrong"},
        {"aud": "wrong"},
        {"sub": ""},
        {"organization_ref": "org_2"},
        {"beneficiary_ref": "other"},
        {"platform_resource_ref": "mailbox_2"},
        {"resource_id": "9999"},
        {"epoch_id": "9999"},
        {"service_identity_id": "9999"},
        {"operation": "message.get/v1"},
        {"scope": CONTENT_STATUS_SCOPE},
        {"grant_revision": 0},
        {"iat": 0, "exp": 30},
        {"exp": int((NOW - timedelta(minutes=1)).timestamp())},
        {"subject_kind": "beneficiary", "sub": "agent_1"},
    ],
)
def test_bad_assertion_fails_without_content(content_client, overrides):
    tc, _db, *_ = content_client
    response = tc.get(f"{BASE}/1003/messages", headers=headers(token=assertion(**overrides)))
    assert response.status_code in {401, 404}, response.text
    assert "plain body" not in response.text


def test_assertion_expiring_behind_resource_lock_is_rejected(content_client, monkeypatch):
    tc, _db, *_ = content_client
    from hysp_mail.features.managed_mail import content

    original_assert = content.assert_current_service_identity
    called = False

    def check_after_wait(db, principal, scope):
        nonlocal called
        called = True
        return original_assert(db, principal, scope)

    # Simulate a request that passed signature verification before blocking on
    # the row lock; the short-lived grant expires while it waits.
    original_now = content.datetime

    class DelayedDateTime:
        @staticmethod
        def now(tz):
            return original_now.now(tz) + timedelta(minutes=2)

    monkeypatch.setattr(content, "datetime", DelayedDateTime)
    response = tc.get(f"{BASE}/1003/messages", headers=headers(token=assertion()))
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "assertion_expired"
    assert not called


def test_inbox_cursor_filters_and_plain_text_boundary(content_client):
    tc, _db, *_ = content_client
    first = tc.get(f"{BASE}/1003/messages?limit=1", headers=headers(token=assertion()))
    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "private, no-store"
    assert [row["id"] for row in first.json()["items"]] == ["1020"]
    assert "html_body" not in first.text and "secret.pdf" not in first.text and "object_key" not in first.text
    cursor = first.json()["next_cursor"]
    second = tc.get(f"{BASE}/1003/messages", params={"limit": 1, "cursor": cursor}, headers=headers(token=assertion()))
    assert second.status_code == 200
    assert [row["id"] for row in second.json()["items"]] == ["1021"]
    assert tc.get(f"{BASE}/1003/messages", params={"cursor": cursor, "status": "read"}, headers=headers(token=assertion())).status_code == 400
    assert tc.get(f"{BASE}/1003/messages", params={"cursor": cursor[:-2] + "xx"}, headers=headers(token=assertion())).status_code == 400
    assert tc.get(f"{BASE}/1003/messages", params={"cursor": cursor}, headers=headers(token=assertion(sub="another_agent"))).status_code == 400
    assert tc.get(f"{BASE}/1003/threads", params={"cursor": cursor}, headers=headers(token=assertion(operation="thread.list/v1"))).status_code == 400
    detail = tc.get(f"{BASE}/1003/messages/1020", headers=headers(token=assertion(operation="message.get/v1")))
    assert detail.status_code == 200, detail.text
    assert detail.json()["message"]["text_body"] == "plain body 0"
    assert "html_body" not in detail.text and "secret.pdf" not in detail.text


def test_thread_list_and_bounded_detail(content_client):
    tc, _db, *_ = content_client
    listed = tc.get(f"{BASE}/1003/threads", headers=headers(token=assertion(operation="thread.list/v1")))
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"][0]["id"] == "1005"
    detail_token = assertion(operation="thread.get/v1")
    detail = tc.get(f"{BASE}/1003/threads/1005", params={"limit": 1}, headers=headers(token=detail_token))
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["items"]) == 1
    assert detail.json()["items"][0]["text_body"] == "plain body 0"
    second = tc.get(
        f"{BASE}/1003/threads/1005",
        params={"limit": 1, "cursor": detail.json()["next_cursor"]},
        headers=headers(token=detail_token),
    )
    assert second.status_code == 200
    assert second.json()["items"][0]["id"] == "1021"
    assert tc.get(f"{BASE}/1003/threads/9999", headers=headers(token=detail_token)).status_code == 404
    assert tc.get(f"{BASE}/1003/messages/9999", headers=headers(token=assertion(operation="message.get/v1"))).status_code == 404


def test_mark_status_requires_scope_idempotency_and_current_epoch(content_client):
    tc, db, resource, _registry, epoch, identity = content_client
    path = f"{BASE}/1003/messages/1020"
    status_token = assertion(operation="message.mark/v1", scope="mail:status:write")
    assert tc.patch(path, json={"status": "read"}, headers=headers(token=assertion(), idempotency_key="op-1")).status_code == 401
    assert tc.patch(path, json={"status": "read"}, headers=headers(token=status_token)).status_code == 422
    identity.scopes = [CONTENT_READ_SCOPE]
    db.commit()
    assert tc.patch(path, json={"status": "read"}, headers=headers(token=status_token, idempotency_key="op-1")).status_code == 401
    identity.scopes = [CONTENT_READ_SCOPE, CONTENT_STATUS_SCOPE]
    db.commit()
    first = tc.patch(path, json={"status": "read"}, headers=headers(token=status_token, idempotency_key="op-1"))
    assert first.status_code == 200, first.text
    assert first.json() == {"message_id": "1020", "status": "read", "replayed": False}
    assert db.get(MailMessage, 1020).read_at is not None
    command = db.get(ManagedMailCommand, (identity.id, "op-1"))
    assert (command.resource_id, command.epoch_id) == (resource.id, epoch.id)
    identity.scopes = [CONTENT_READ_SCOPE, CONTENT_STATUS_SCOPE, READ_SCOPE]
    db.commit()
    assert tc.get("/api/v1/internal/managed-mail/operations/op-1", headers=headers()).status_code == 404
    assert (
        tc.patch(
            path,
            json={"status": "read"},
            headers=headers(token=assertion(operation="message.mark/v1", scope="mail:status:write", sub="agent_2"), idempotency_key="op-1"),
        ).status_code
        == 409
    )
    replay = tc.patch(path, json={"status": "read"}, headers=headers(token=status_token, idempotency_key="op-1"))
    assert replay.status_code == 200 and replay.json()["replayed"] is True
    conflict = tc.patch(path, json={"status": "archived"}, headers=headers(token=status_token, idempotency_key="op-1"))
    assert conflict.status_code == 409
    assert (
        tc.patch(f"{BASE}/1003/messages/9999", json={"status": "read"}, headers=headers(token=status_token, idempotency_key="op-2")).status_code
        == 404
    )
    epoch.state = EPOCH_SEALED
    db.commit()
    assert tc.patch(path, json={"status": "read"}, headers=headers(token=status_token, idempotency_key="op-1")).status_code == 404
    assert resource.current_epoch_id == epoch.id


def test_historical_unbound_mark_command_never_replays(content_client):
    tc, db, resource, _registry, epoch, identity = content_client
    path = f"{BASE}/1003/messages/1020"
    token = assertion(operation="message.mark/v1", scope="mail:status:write")
    # Simulates an old command after the column migration. The row may have
    # been written before the binding existed; neither target nor request hash
    # is admissible evidence of the holder's epoch.
    from hysp_mail.features.managed_mail.service import canonical_hash

    # Raw SQL bypasses the new-write constraint to model an already-present
    # pre-migration row. PostgreSQL NOT VALID likewise preserves this row.
    db.execute(
        text(
            """INSERT INTO managed_mail_commands
                   (service_identity_id, operation_id, command_kind, target_ref,
                    request_hash, resource_id, actor_ref, status,
                    response_status, response_json, completed_at)
               VALUES (:identity_id, 'old-mark', 'message.mark', '1020', :hash,
                       :resource_id, 'agent:agent_1', 'completed', 200,
                       '{"message_id": "1020", "status": "read"}', :completed_at)"""
        ),
        {
            "identity_id": identity.id,
            "resource_id": resource.id,
            "hash": canonical_hash(
                {
                    "resource_id": str(resource.id),
                    "epoch_id": str(epoch.id),
                    "message_id": "1020",
                    "status": "read",
                    "actor_ref": "agent:agent_1",
                }
            ),
            "completed_at": datetime.now(UTC),
        },
    )
    db.commit()
    result = tc.patch(path, json={"status": "read"}, headers=headers(token=token, idempotency_key="old-mark"))
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "operation_epoch_unbound"
    assert db.get(ManagedMailCommand, (identity.id, "old-mark")).epoch_id is None


def test_lifecycle_registry_and_identity_are_checked_each_call(content_client):
    tc, db, resource, registry, epoch, identity = content_client
    path = f"{BASE}/1003/messages"
    token = assertion()
    assert tc.get(path, headers=headers(token=token)).status_code == 200
    resource.lifecycle_state = RESOURCE_READ_ONLY
    db.commit()
    assert tc.get(path, headers=headers(token=token)).status_code == 200
    resource.safety_suspension_mode = SUSPENSION_ALL
    db.commit()
    assert tc.get(path, headers=headers(token=token)).status_code == 404
    resource.safety_suspension_mode = "none"
    registry.state = "recovery_hold"
    db.commit()
    assert tc.get(path, headers=headers(token=token)).status_code == 404
    registry.state = ADDRESS_ASSIGNED
    resource.read_access_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert tc.get(path, headers=headers(token=token)).status_code == 404
    resource.read_access_until = datetime.now(UTC) + timedelta(days=1)
    epoch.state = EPOCH_SEALED
    db.commit()
    assert tc.get(path, headers=headers(token=token)).status_code == 404
    epoch.state = EPOCH_ACTIVE
    identity.resource_prefix = "foreign_"
    db.commit()
    assert tc.get(path, headers=headers(token=token)).status_code == 404


def test_transfer_and_foreign_resource_are_concealed(content_client):
    tc, db, resource, registry, epoch, identity = content_client
    identity.resource_prefix = "mailbox_"
    db.commit()
    token = assertion()
    assert tc.get(f"{BASE}/1004/messages", headers=headers(token=token)).status_code == 404
    resource.current_epoch_id = 2004
    resource.beneficiary_ref = "person_2"
    registry.beneficiary_ref = "person_2"
    epoch.state = EPOCH_SEALED
    db.add(ManagedMailEpoch(id=2004, resource_id=resource.id, epoch_number=2, beneficiary_ref="person_2", state=EPOCH_ACTIVE, opened_at=NOW))
    db.commit()
    assert tc.get(f"{BASE}/1003/messages", headers=headers(token=token)).status_code == 404
    assert tc.get(f"{BASE}/1003/messages", headers=headers(token=assertion(epoch_id="2004", beneficiary_ref="person_2"))).status_code == 200
    assert (
        tc.get(
            f"{BASE}/1003/messages/1020", headers=headers(token=assertion(epoch_id="2004", beneficiary_ref="person_2", operation="message.get/v1"))
        ).status_code
        == 404
    )
