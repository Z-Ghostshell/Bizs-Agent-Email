"""Tests for external inbox API and mailbox provisioning."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.managed_mail import ADDRESS_ASSIGNED, OWNER_USER_ALIAS, OWNER_USER_PRIMARY, AddressRegistry
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_api_key import UserApiKey
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.address_registry import claim_legacy_address
from hysp_mail.features.accounts.mailbox import sync_mailbox_for_user_primary
from hysp_mail.features.aliases.validation import MAX_ALIASES_PER_USER
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "test-admin-key")
    monkeypatch.setenv("EXT_PROVISION_API_KEY", "test-provision-key")
    get_settings.cache_clear()

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()

    def override_get_db():
        try:
            yield session
        finally:
            pass

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app), session
    session.close()
    get_settings.cache_clear()


def test_claim_rejects_display_name_address(client):
    tc, db = client

    response = tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={
            "external_ref": "display-name",
            "address": "Support <support@bizs.dev>",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid email address"
    assert db.query(User).filter(User.external_ref == "display-name").first() is None


def test_claim_rejects_non_ascii_local_part(client):
    tc, db = client

    response = tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={
            "external_ref": "unicode-local",
            "address": "tést@bizs.dev",
        },
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid email address"
    assert db.query(User).filter(User.external_ref == "unicode-local").first() is None


def test_claim_and_list_inbox(client):
    tc, db = client
    resp = tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={
            "external_ref": "acme_slug",
            "address": "acme@bizs.dev",
            "display_name": "Acme",
        },
    )
    assert resp.status_code == 200
    api_key = resp.json()["api_key"]
    assert api_key.startswith("bk_")

    list_resp = tc.get(
        "/api/v1/ext/inbox/",
        headers={"X-API-Key": api_key},
    )
    assert list_resp.status_code == 200
    assert list_resp.json()["emails"] == []


def test_login_blocked_without_password(client):
    tc, db = client
    tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={"external_ref": "biz1", "address": "biz1@bizs.dev"},
    )
    login = tc.post("/api/v1/auth/login", json={"email": "biz1@bizs.dev", "password": "any"})
    assert login.status_code == 401


def test_login_resolves_unicode_domain(client):
    tc, db = client
    password = "secret12"
    db.add(
        User(
            id=generate_snowflake_id(),
            email="user@xn--bcher-kva.de",
            name="User",
            hashed_password=get_password_hash(password),
            is_active=True,
        )
    )
    db.commit()

    login = tc.post(
        "/api/v1/auth/login",
        json={"email": "user@bücher.de", "password": password},
    )

    assert login.status_code == 200
    assert login.json()["user"]["email"] == "user@xn--bcher-kva.de"


def test_login_preserves_malformed_historical_ascii_account(client):
    tc, db = client
    password = "secret12"
    db.add(
        User(
            id=generate_snowflake_id(),
            email="legacy@localhost",
            name="Legacy",
            hashed_password=get_password_hash(password),
            is_active=True,
        )
    )
    db.commit()

    login = tc.post(
        "/api/v1/auth/login",
        json={"email": " Legacy@LOCALHOST ", "password": password},
    )

    assert login.status_code == 200
    assert login.json()["user"]["email"] == "legacy@localhost"


def test_login_rejects_display_name_address(client):
    tc, _db = client

    login = tc.post(
        "/api/v1/auth/login",
        json={
            "email": "User <user@example.com>",
            "password": "secret12",
        },
    )

    assert login.status_code == 401
    assert login.json()["detail"] == "Invalid email or password"


def test_login_rejects_non_ascii_local_part(client):
    tc, _db = client

    login = tc.post(
        "/api/v1/auth/login",
        json={"email": "tést@bizs.dev", "password": "secret12"},
    )

    assert login.status_code == 401
    assert login.json()["detail"] == "Invalid email or password"


def test_assign_password_and_change(client):
    tc, db = client
    tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={"external_ref": "biz2", "address": "biz2@bizs.dev"},
    )
    pw_resp = tc.post(
        "/api/v1/ext/mailbox/biz2/password",
        headers={"X-Api-Key": "test-provision-key"},
    )
    assert pw_resp.status_code == 200
    password = pw_resp.json()["password"]

    login = tc.post("/api/v1/auth/login", json={"email": "biz2@bizs.dev", "password": password})
    assert login.status_code == 200
    token = login.json()["access_token"]

    change = tc.post(
        "/api/v1/auth/change-password",
        headers={"Authorization": f"Bearer {token}"},
        json={"current_password": password, "new_password": "newsecret1"},
    )
    assert change.status_code == 200


def test_get_mailbox_unprovisioned(client):
    tc, _db = client
    resp = tc.get(
        "/api/v1/ext/mailbox/unknown_slug",
        headers={"X-Api-Key": "test-provision-key"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provisioned"] is False
    assert data["address"] is None
    assert data["api_keys"] == []


def test_get_mailbox_provisioned(client):
    tc, _db = client
    tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={"external_ref": "biz3", "address": "biz3@bizs.dev"},
    )
    resp = tc.get(
        "/api/v1/ext/mailbox/biz3",
        headers={"X-Api-Key": "test-provision-key"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["provisioned"] is True
    assert data["address"] == "biz3@bizs.dev"
    assert data["status"] == "active"
    assert data["password_set"] is False
    assert len(data["api_keys"]) == 1
    assert data["api_keys"][0]["key_prefix"].startswith("bk_")


def test_existing_claim_transfers_registry_and_clears_old_projection(client):
    tc, db = client
    first = tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={"external_ref": "move-me", "address": "old@bizs.dev"},
    )
    assert first.status_code == 200
    second = tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={"external_ref": "move-me", "address": "new@bizs.dev"},
    )
    assert second.status_code == 200

    user = db.query(User).filter(User.external_ref == "move-me").one()
    assert user.email == "new@bizs.dev"
    assert db.get(AddressRegistry, "old@bizs.dev") is None
    registry = db.get(AddressRegistry, "new@bizs.dev")
    assert registry is not None
    assert registry.state == ADDRESS_ASSIGNED
    assert registry.owner_kind == OWNER_USER_PRIMARY
    assert registry.owner_ref == str(user.id)
    old_projection = db.query(Mailbox).filter(Mailbox.normalized_address == "old@bizs.dev").one()
    assert old_projection.current_user_id is None


def test_patch_rejects_non_ascii_local_part_without_changing_address(client):
    tc, db = client
    _claim(tc, "strict-patch", "strict-patch@bizs.dev")

    response = tc.patch(
        "/api/v1/ext/mailbox/strict-patch",
        headers={"X-Api-Key": "test-provision-key"},
        json={"address": "tést@bizs.dev"},
    )

    assert response.status_code == 400
    user = db.query(User).filter(User.external_ref == "strict-patch").one()
    assert user.email == "strict-patch@bizs.dev"


def test_patch_address_conflict_rolls_back_current_address(client):
    tc, db = client
    _claim(tc, "first-owner", "first@bizs.dev")
    _claim(tc, "second-owner", "second@bizs.dev")
    before_keys = db.query(UserApiKey).filter(UserApiKey.user_id == db.query(User.id).filter(User.external_ref == "first-owner").scalar()).count()

    response = tc.patch(
        "/api/v1/ext/mailbox/first-owner",
        headers={"X-Api-Key": "test-provision-key"},
        json={"address": "second@bizs.dev"},
    )

    assert response.status_code == 409
    first_user = db.query(User).filter(User.external_ref == "first-owner").one()
    assert first_user.email == "first@bizs.dev"
    assert db.get(AddressRegistry, "first@bizs.dev") is not None
    assert db.query(UserApiKey).filter(UserApiKey.user_id == first_user.id).count() == before_keys


def test_alias_batch_conflict_rolls_back_all_new_aliases(client):
    tc, db = client
    _claim(tc, "alias-owner", "owner@bizs.dev")
    other = User(
        id=generate_snowflake_id(),
        email="other@bizs.dev",
        name="Other",
        hashed_password=None,
        is_active=True,
    )
    db.add(other)
    db.flush()
    sync_mailbox_for_user_primary(db, other)
    existing = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=other.id,
        email="taken@bizs.dev",
    )
    db.add(existing)
    db.flush()
    claim_legacy_address(
        db,
        address=existing.email,
        owner_kind=OWNER_USER_ALIAS,
        owner_ref=other.id,
        source_ref=existing.id,
    )
    db.commit()

    response = tc.post(
        "/api/v1/ext/mailbox/alias-owner/aliases",
        headers={"X-Api-Key": "test-provision-key"},
        json={"aliases": [{"address": "fresh@bizs.dev"}, {"address": "taken@bizs.dev"}]},
    )

    assert response.status_code == 409
    assert db.query(UserEmailAlias).filter(UserEmailAlias.email == "fresh@bizs.dev").first() is None
    assert db.get(AddressRegistry, "fresh@bizs.dev") is None


def test_alias_batch_enforces_shared_domain_and_display_name_policy(client):
    tc, db = client
    _claim(tc, "alias-policy-owner", "owner-policy@bizs.dev")

    wrong_domain = tc.post(
        "/api/v1/ext/mailbox/alias-policy-owner/aliases",
        headers={"X-Api-Key": "test-provision-key"},
        json={"aliases": [{"address": "alias@example.com"}]},
    )
    assert wrong_domain.status_code == 400
    assert "same domain" in wrong_domain.json()["detail"]

    invalid_name = tc.post(
        "/api/v1/ext/mailbox/alias-policy-owner/aliases",
        headers={"X-Api-Key": "test-provision-key"},
        json={"aliases": [{"address": "alias-policy@bizs.dev", "display_name": "Unsafe\nName"}]},
    )
    assert invalid_name.status_code == 400
    assert "invalid characters" in invalid_name.json()["detail"]
    assert db.query(UserEmailAlias).filter(UserEmailAlias.email == "alias-policy@bizs.dev").first() is None


def test_alias_batch_enforces_aggregate_alias_limit(client):
    tc, db = client
    _claim(tc, "alias-limit-owner", "owner-limit@bizs.dev")
    user = db.query(User).filter(User.external_ref == "alias-limit-owner").one()
    for index in range(MAX_ALIASES_PER_USER):
        row = UserEmailAlias(
            id=generate_snowflake_id(),
            user_id=user.id,
            email=f"existing-{index}@bizs.dev",
        )
        claim_legacy_address(
            db,
            address=row.email,
            owner_kind=OWNER_USER_ALIAS,
            owner_ref=user.id,
            source_ref=row.id,
        )
        db.add(row)
    db.commit()

    response = tc.post(
        "/api/v1/ext/mailbox/alias-limit-owner/aliases",
        headers={"X-Api-Key": "test-provision-key"},
        json={"aliases": [{"address": "one-too-many@bizs.dev"}]},
    )

    assert response.status_code == 400
    assert "at most" in response.json()["detail"]
    assert db.query(UserEmailAlias).filter(UserEmailAlias.email == "one-too-many@bizs.dev").first() is None
    assert db.get(AddressRegistry, "one-too-many@bizs.dev") is None


EML_WITH_ATTACHMENT = b"""From: planner@hotel.com
To: marketing-demo@example.com
Subject: Group RFP
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="bnd"

--bnd
Content-Type: text/plain; charset=utf-8

Please see attached RFP.
--bnd
Content-Disposition: attachment; filename="group-rfp.pdf"
Content-Type: application/pdf

%PDF-1.4 demo
--bnd--
"""


def test_get_inbound_attachment(client, monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import patch

    from hysp_mail.database.models.email_thread import EmailThread
    from hysp_mail.database.models.mail_message import MailMessage
    from hysp_mail.database.models.user import User
    from hysp_mail.utils.snowflake import generate_snowflake_id

    tc, db = client
    resp = tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={
            "external_ref": "demo_inbox",
            "address": "marketing-demo@example.com",
        },
    )
    api_key = resp.json()["api_key"]
    user = db.query(User).filter(User.external_ref == "demo_inbox").one()
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        subject="Group RFP",
        participants=[],
        message_count=1,
    )
    db.add(thread)
    db.flush()
    email_id = generate_snowflake_id()
    inbound = MailMessage(
        id=email_id,
        thread_id=thread.id,
        user_id=user.id,
        direction="inbound",
        from_address="planner@hotel.com",
        to_address="marketing-demo@example.com",
        subject="Group RFP",
        text_body="Please see attached RFP.",
        has_attachments=True,
        attachment_meta=[{"filename": "group-rfp.pdf", "content_type": "application/pdf", "size": 12}],
        r2_bucket="inbound-mail",
        r2_object_key="demo/group-rfp.eml",
        inbox_status="unread",
        occurred_at=datetime.now(UTC),
    )
    db.add(inbound)
    db.commit()

    with patch("hysp_mail.features.ext_inbox.service.fetch_eml", return_value=EML_WITH_ATTACHMENT):
        att_resp = tc.get(
            f"/api/v1/ext/inbox/{email_id}/attachments/0",
            headers={"X-API-Key": api_key},
        )
    assert att_resp.status_code == 200
    data = att_resp.json()
    assert data["filename"] == "group-rfp.pdf"
    assert data["content_type"] == "application/pdf"
    assert "content_base64" in data


def test_login_exchange_token(client):
    tc, _db = client
    tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={"external_ref": "biz-token", "address": "biz-token@bizs.dev"},
    )
    mint = tc.post(
        "/api/v1/ext/mailbox/biz-token/login-token",
        headers={"X-Api-Key": "test-provision-key"},
    )
    assert mint.status_code == 200
    token = mint.json()["token"]
    assert token

    exchange = tc.post("/api/v1/auth/exchange-token", json={"token": token})
    assert exchange.status_code == 200
    assert exchange.json()["access_token"]
    assert exchange.json()["user"]["email"] == "biz-token@bizs.dev"

    reuse = tc.post("/api/v1/auth/exchange-token", json={"token": token})
    assert reuse.status_code == 401


def _claim(tc, external_ref: str, address: str) -> str:
    resp = tc.post(
        "/api/v1/ext/mailbox/claim",
        headers={"X-Api-Key": "test-provision-key"},
        json={"external_ref": external_ref, "address": address, "display_name": "Who"},
    )
    assert resp.status_code == 200
    return resp.json()["api_key"]


def test_whoami_reports_address_and_scopes(client):
    tc, _db = client
    api_key = _claim(tc, "whoami_biz", "whoami@bizs.dev")

    resp = tc.get("/api/v1/ext/inbox/whoami", headers={"X-API-Key": api_key})
    assert resp.status_code == 200
    body = resp.json()
    assert body["address"] == "whoami@bizs.dev"
    assert body["external_ref"] == "whoami_biz"
    assert set(body["scopes"]) == {"email:read", "email:write"}
    # A prefix is enough for a UI hint; the key itself must never come back.
    assert body["key_prefix"] == api_key[:12]
    assert api_key not in resp.text


def test_whoami_rejects_bad_key(client):
    tc, _db = client
    assert tc.get("/api/v1/ext/inbox/whoami", headers={"X-API-Key": "bk_nope"}).status_code == 401
    assert tc.get("/api/v1/ext/inbox/whoami").status_code == 401


def test_whoami_is_not_shadowed_by_email_id_route(client):
    tc, _db = client
    api_key = _claim(tc, "shadow_biz", "shadow@bizs.dev")

    # /whoami must be declared above /{email_id}, whose int converter would
    # otherwise 422 on the literal segment.
    resp = tc.get("/api/v1/ext/inbox/whoami", headers={"X-API-Key": api_key})
    assert resp.status_code == 200, resp.text


def test_whoami_works_for_a_read_only_key(client):
    tc, db = client
    from hysp_mail.database.models.user_api_key import UserApiKey

    api_key = _claim(tc, "readonly_biz", "readonly@bizs.dev")
    row = db.query(UserApiKey).filter(UserApiKey.key_prefix == api_key[:12]).one()
    row.scopes = ["email:read"]
    db.commit()

    # The point of the endpoint: a read-only key must still identify itself, so
    # a caller can refuse it at setup time instead of discovering the gap on the
    # first send. Requiring email:write here would defeat that.
    resp = tc.get("/api/v1/ext/inbox/whoami", headers={"X-API-Key": api_key})
    assert resp.status_code == 200
    assert resp.json()["scopes"] == ["email:read"]
