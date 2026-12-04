"""Trusted-fixture tests for separate, single-use managed SSO credentials."""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.managed_service import ManagedServicePrincipal, hash_service_credential
from hysp_mail.auth.managed_webmail import SESSION_COOKIE, require_managed_webmail_session, safe_return_path
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.managed_mail import (
    EPOCH_ACTIVE,
    EPOCH_SEALED,
    RESOURCE_ACTIVE,
    RESOURCE_READ_ONLY,
    SUSPENSION_ALL,
    SUSPENSION_OUTBOUND,
    AddressClaim,
    AddressRegistry,
    ManagedMailEpoch,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.database.models.managed_sso import ManagedMailSSOExchange, ManagedMailWebSession
from hysp_mail.features.managed_mail.service import transition_resource
from hysp_mail.features.managed_mail.sso import _canonical_proof, revoke_resource_sessions
from hysp_mail.utils.snowflake import generate_snowflake_id

SERVICE_TOKEN = "bms_trusted_marketplace"
SIGNING_KEY = "mail-signing-secret-unique-abcdefghijklmnopqrstuvwxyz"
PROOF_KEY = "marketplace-redemption-unique-abcdefghijklmnopqrstuvwxyz"
AUDIENCE = "https://mail.bizs.app"
ISSUE_PATH = "/api/v1/internal/managed-mail/resources"
EXCHANGE_PATH = "/api/v1/managed-mail/sso/exchange"


@pytest.fixture
def sso_client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("MANAGED_SSO_ENABLED", "true")
    monkeypatch.setenv("MANAGED_SSO_SIGNING_KEY", SIGNING_KEY)
    monkeypatch.setenv("MANAGED_SSO_REDEMPTION_HMAC_KEY", PROOF_KEY)
    monkeypatch.setenv("MANAGED_SSO_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("MANAGED_SSO_RETURN_PATHS", "/managed-mail/inbox,/managed-mail/home")
    get_settings.cache_clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    db = maker()
    now = datetime.now(UTC)
    identity = PlatformServiceIdentity(
        id=generate_snowflake_id(),
        name="marketplace-trusted",
        credential_hash=hash_service_credential(SERVICE_TOKEN),
        credential_prefix=SERVICE_TOKEN[:12],
        scopes=["managed-mail:sso"],
        allowed_domain="bizs.app",
        environment="test",
        resource_prefix="mailbox_",
        is_active=True,
    )
    resource_id, epoch_id, claim_id = generate_snowflake_id(), generate_snowflake_id(), generate_snowflake_id()
    db.add(identity)
    db.flush()
    db.add(
        AddressClaim(
            id=claim_id,
            service_identity_id=identity.id,
            normalized_address="person@bizs.app",
            local_part="person",
            domain="bizs.app",
            organization_ref="org_1",
            beneficiary_ref="person_1",
            status="approved",
            policy_version="v1",
            review_class="ordinary",
        )
    )
    db.add(
        AddressRegistry(
            normalized_address="person@bizs.app",
            state="assigned",
            address_kind="managed",
            owner_kind="managed_mailbox",
            owner_ref=str(resource_id),
            source_ref="mailbox_1",
            managed_resource_ref="mailbox_1",
            service_identity_id=identity.id,
            organization_ref="org_1",
            beneficiary_ref="person_1",
            policy_version="v1",
        )
    )
    db.add(
        ManagedMailResource(
            id=resource_id,
            service_identity_id=identity.id,
            platform_resource_ref="mailbox_1",
            normalized_address="person@bizs.app",
            provisioning_claim_id=claim_id,
            organization_ref="org_1",
            beneficiary_ref="person_1",
            lifecycle_state=RESOURCE_ACTIVE,
            safety_suspension_mode="none",
            revision=1,
            current_epoch_id=epoch_id,
            term_expires_at=now + timedelta(days=1),
            read_access_until=now + timedelta(days=30),
            recovery_expires_at=now + timedelta(days=90),
        )
    )
    db.add(
        ManagedMailEpoch(
            id=epoch_id,
            resource_id=resource_id,
            epoch_number=1,
            beneficiary_ref="person_1",
            state=EPOCH_ACTIVE,
            opened_at=now,
        )
    )
    db.commit()

    def override_db():
        yield db

    app = create_app()
    app.dependency_overrides[get_db] = override_db

    @app.get("/api/v1/managed-mail/probe")
    def probe(principal=Depends(require_managed_webmail_session)):
        return {"resource_id": str(principal.resource_id), "epoch_id": str(principal.epoch_id), "restriction": principal.restriction}

    @app.post("/api/v1/managed-mail/probe")
    def mutation_probe(principal=Depends(require_managed_webmail_session)):
        return {"resource_id": str(principal.resource_id)}

    yield TestClient(app, base_url=AUDIENCE), db, identity, resource_id, epoch_id
    db.close()
    engine.dispose()
    get_settings.cache_clear()


def _issue(client: TestClient, resource_id: int, current_epoch_id: int, **overrides):
    return client.post(
        f"{ISSUE_PATH}/{resource_id}/sso-exchanges",
        headers={"Authorization": f"Bearer {SERVICE_TOKEN}"},
        json={"epoch_id": current_epoch_id, "subject": "person_1", "return_path": "/managed-mail/inbox", **overrides},
    )


def _redeem(client: TestClient, db, token: str, *, proof_key: str = PROOF_KEY, **overrides):
    exchange = db.query(ManagedMailSSOExchange).filter_by(token_hash=hashlib.sha256(token.encode()).hexdigest()).one()
    expiry = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=30)
    nonce = "uniqueMarketNonce1234"
    signature = hmac.new(proof_key.encode(), _canonical_proof(exchange, proof_expires_at=expiry, nonce=nonce), hashlib.sha256).hexdigest()
    return client.post(
        EXCHANGE_PATH,
        headers={"Origin": AUDIENCE},
        json={"token": token, "proof_expires_at": expiry.isoformat(), "nonce": nonce, "proof_signature": signature, **overrides},
    )


def test_hash_only_single_use_and_resource_scoped_session(sso_client):
    client, db, _, resource_id, epoch_id = sso_client
    issued = _issue(client, resource_id, epoch_id)
    assert issued.status_code == 201, issued.text
    token = issued.json()["exchange_token"]
    assert issued.headers["Cache-Control"] == "private, no-store"
    row = db.query(ManagedMailSSOExchange).one()
    assert token not in repr(row.__dict__)
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert (row.issuer, row.subject, row.resource_id, row.epoch_id, row.audience, row.return_path) == (
        "marketplace-trusted",
        "person_1",
        resource_id,
        epoch_id,
        AUDIENCE,
        "/managed-mail/inbox",
    )
    assert db.query(ManagedMailWebSession).count() == 0
    assert client.get("/api/v1/managed-mail/probe", headers={"Authorization": f"Bearer {token}"}).status_code == 401

    consumed = _redeem(client, db, token)
    assert consumed.status_code == 200, consumed.text
    assert consumed.json() == {"return_path": "/managed-mail/inbox"}
    assert "HttpOnly" in consumed.headers["set-cookie"]
    assert "Secure" in consumed.headers["set-cookie"]
    assert "SameSite=strict" in consumed.headers["set-cookie"]
    assert db.query(ManagedMailWebSession).count() == 1
    assert db.query(ManagedMailSSOExchange).one().consumed_at is not None
    assert _redeem(client, db, token).status_code == 401
    assert client.get("/api/v1/managed-mail/probe").json() == {"resource_id": str(resource_id), "epoch_id": str(epoch_id), "restriction": "none"}
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {client.cookies.get(SESSION_COOKIE)}"}).status_code == 401


def test_disabled_and_incomplete_configuration_never_issue_or_consume(sso_client, monkeypatch):
    client, db, _, resource_id, epoch_id = sso_client
    issued = _issue(client, resource_id, epoch_id).json()["exchange_token"]
    for name, configured, disabled in (
        ("MANAGED_SSO_ENABLED", "true", "false"),
        ("MANAGED_SSO_REDEMPTION_HMAC_KEY", PROOF_KEY, ""),
        ("MANAGED_SSO_AUDIENCE", AUDIENCE, "http://mail.bizs.app"),
        ("MANAGED_SSO_SIGNING_KEY", SIGNING_KEY, ""),
        ("MANAGED_SSO_RETURN_PATHS", "/managed-mail/inbox,/managed-mail/home", ""),
    ):
        monkeypatch.setenv(name, disabled)
        get_settings.cache_clear()
        assert _issue(client, resource_id, epoch_id).status_code == 503
        assert _redeem(client, db, issued).status_code == 503
        assert client.get("/api/v1/managed-mail/probe").status_code == 503
        monkeypatch.setenv(name, configured)
        get_settings.cache_clear()


def test_issuance_identity_and_path_scope(sso_client):
    client, db, identity, resource_id, epoch_id = sso_client
    for changes in (
        {"subject": "other_person"},
        {"epoch_id": epoch_id + 1},
        {"return_path": "//evil.test"},
        {"return_path": "/managed-mail/inbox%2f%2fevil"},
        {"return_path": "/admin"},
    ):
        assert _issue(client, resource_id, epoch_id, **changes).status_code in {404, 422}
    identity.scopes = ["managed-mail:resources"]
    db.commit()
    assert _issue(client, resource_id, epoch_id).status_code == 403
    assert db.query(ManagedMailSSOExchange).count() == 0
    assert safe_return_path("/managed-mail/inbox")
    assert not safe_return_path("/managed-mail/../admin")
    assert not safe_return_path("/managed-mail\\evil")


def test_exchange_requires_independent_proof_and_same_origin(sso_client):
    client, db, _, resource_id, epoch_id = sso_client
    token = _issue(client, resource_id, epoch_id).json()["exchange_token"]
    assert _redeem(client, db, token, proof_key="wrong-signing-key").status_code == 401
    assert (
        client.post(
            EXCHANGE_PATH,
            headers={"Origin": "https://evil.example"},
            json={
                "token": token,
                "proof_expires_at": (datetime.now(UTC) + timedelta(seconds=30)).isoformat(),
                "nonce": "uniqueMarketNonce1234",
                "proof_signature": "0" * 64,
            },
        ).status_code
        == 403
    )
    assert _redeem(client, db, token).status_code == 200


@pytest.mark.parametrize(
    "change",
    ["transfer", "deadline", "safety", "epoch_state", "revoke", "identity_revoke", "identity_rotation", "scope_revoke", "registry_change"],
)
def test_existing_session_rechecks_current_authority(sso_client, change):
    client, db, identity, resource_id, epoch_id = sso_client
    token = _issue(client, resource_id, epoch_id).json()["exchange_token"]
    assert _redeem(client, db, token).status_code == 200
    resource = db.get(ManagedMailResource, resource_id)
    epoch = db.get(ManagedMailEpoch, epoch_id)
    if change == "transfer":
        epoch.state = EPOCH_SEALED
        resource.current_epoch_id = generate_snowflake_id()
        resource.beneficiary_ref = "successor"
    elif change == "deadline":
        resource.read_access_until = datetime.now(UTC) - timedelta(seconds=1)
    elif change == "safety":
        resource.safety_suspension_mode = SUSPENSION_ALL
    elif change == "epoch_state":
        epoch.state = EPOCH_SEALED
    elif change == "revoke":
        revoke_resource_sessions(db, resource_id)
    elif change == "identity_revoke":
        identity.is_active = False
        identity.revoked_at = datetime.now(UTC)
    elif change == "identity_rotation":
        identity.revision += 1
    elif change == "scope_revoke":
        identity.scopes = []
    elif change == "registry_change":
        db.get(AddressRegistry, resource.normalized_address).state = "recovery_hold"
    db.commit()
    assert client.get("/api/v1/managed-mail/probe").status_code == 401


def test_pending_exchange_rechecks_lifecycle_and_replay(sso_client):
    client, db, _, resource_id, epoch_id = sso_client
    token = _issue(client, resource_id, epoch_id).json()["exchange_token"]
    resource = db.get(ManagedMailResource, resource_id)
    resource.safety_suspension_mode = SUSPENSION_ALL
    db.commit()
    assert _redeem(client, db, token).status_code == 401
    assert db.query(ManagedMailWebSession).count() == 0
    resource.safety_suspension_mode = "none"
    resource.lifecycle_state = RESOURCE_READ_ONLY
    resource.term_expires_at = datetime.now(UTC) - timedelta(days=1)
    db.commit()
    assert _redeem(client, db, token).status_code == 200
    assert client.get("/api/v1/managed-mail/probe").json()["restriction"] == SUSPENSION_OUTBOUND


def test_all_access_suspension_revokes_sessions_and_pending_exchanges(sso_client):
    client, db, identity, resource_id, epoch_id = sso_client
    active_token = _issue(client, resource_id, epoch_id).json()["exchange_token"]
    pending_token = _issue(client, resource_id, epoch_id).json()["exchange_token"]
    assert _redeem(client, db, active_token).status_code == 200
    principal = ManagedServicePrincipal(
        identity.id, identity.name, frozenset(identity.scopes), "bizs.app", identity.resource_prefix, identity.revision, identity.credential_hash
    )
    suspended = transition_resource(
        db,
        principal=principal,
        operation_id="sso-suspend",
        resource_id=resource_id,
        action="suspend",
        expected_revision=1,
        entitlement_revision=None,
        actor_ref="operator",
        reason_code="safety_review",
        beneficiary_ref=None,
        safety_suspension_mode="all",
        term_expires_at=None,
        read_access_until=None,
        recovery_expires_at=None,
        old_epoch_purge_at=None,
    )
    assert suspended.response["safety_suspension_mode"] == "all"
    assert db.get(ManagedMailResource, resource_id).sso_revocation_version == 2
    assert client.get("/api/v1/managed-mail/probe").status_code == 401
    assert _redeem(client, db, pending_token).status_code == 401
    transition_resource(
        db,
        principal=principal,
        operation_id="sso-unsuspend",
        resource_id=resource_id,
        action="unsuspend",
        expected_revision=2,
        entitlement_revision=None,
        actor_ref="operator",
        reason_code="safety_cleared",
        beneficiary_ref=None,
        safety_suspension_mode=None,
        term_expires_at=None,
        read_access_until=None,
        recovery_expires_at=None,
        old_epoch_purge_at=None,
    )
    assert client.get("/api/v1/managed-mail/probe").status_code == 401
    assert _redeem(client, db, pending_token).status_code == 401


def test_exchange_expiry_cookie_and_csrf_origin(sso_client):
    client, db, _, resource_id, epoch_id = sso_client
    token = _issue(client, resource_id, epoch_id).json()["exchange_token"]
    exchange = db.query(ManagedMailSSOExchange).one()
    exchange.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert _redeem(client, db, token).status_code == 401
    fresh = _issue(client, resource_id, epoch_id).json()["exchange_token"]
    assert _redeem(client, db, fresh).status_code == 200
    assert client.post("/api/v1/managed-mail/probe", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/v1/managed-mail/probe", headers={"Origin": AUDIENCE}).status_code == 200
    assert client.post("/api/v1/managed-mail/sso/logout", headers={"Origin": AUDIENCE}).status_code == 200
    assert client.get("/api/v1/managed-mail/probe").status_code == 401
