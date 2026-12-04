"""Manual API keys stay separate from provision keys, and unread-summary covers aliases."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.api_key import create_user_api_key, rotate_user_api_keys
from hysp_mail.auth.jwt_utils import create_access_token
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import GROUP_ROLE_OWNER, MailGroup, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_api_key import SOURCE_MANUAL, SOURCE_PROVISION, UserApiKey
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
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
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()

    def override_get_db():
        yield session

    app = create_app()
    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        yield tc, session
    session.close()
    get_settings.cache_clear()


def _user(sess, email: str, *, external_ref: str | None = None) -> User:
    user = User(
        id=generate_snowflake_id(),
        email=email,
        name=email.split("@")[0],
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
        external_ref=external_ref,
    )
    sess.add(user)
    sess.commit()
    sess.refresh(user)
    return user


def _auth(user: User, *, impersonate_id: int | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {create_access_token({'sub': str(user.id)})}"}
    if impersonate_id is not None:
        headers["X-Impersonate-User-Id"] = str(impersonate_id)
    return headers


def _personal_thread(sess, user: User, mailbox_id: int, subject: str) -> EmailThread:
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        mailbox_id=mailbox_id,
        subject=subject,
        participants=[],
        message_count=1,
    )
    sess.add(thread)
    sess.flush()
    return thread


def _inbound(sess, *, thread: EmailThread, user_id: int, mailbox_id: int, to_address: str) -> None:
    sess.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=thread.id,
            user_id=user_id,
            mailbox_id=mailbox_id,
            direction="inbound",
            from_address="ext@example.com",
            to_address=to_address,
            subject=thread.subject,
            text_body="hi",
            inbox_status="unread",
            occurred_at=datetime.now(UTC),
        )
    )
    sess.flush()


def test_manual_key_crud_and_impersonation_rejected(client):
    tc, db = client
    user = _user(db, "owner@bizs.dev")

    created = tc.post("/api/v1/settings/api-keys", headers=_auth(user), json={"name": "  Menu bar  "})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "Menu bar"
    assert body["api_key"].startswith("bk_")
    assert body["scopes"] == ["email:read"]
    listed = tc.get("/api/v1/settings/api-keys", headers=_auth(user)).json()[0]
    assert listed["api_key"] == body["api_key"]

    row = db.query(UserApiKey).filter(UserApiKey.id == int(body["id"])).one()
    assert row.source == SOURCE_MANUAL

    denied = tc.post(
        "/api/v1/settings/api-keys",
        headers=_auth(user, impersonate_id=999),
        json={"name": "nope"},
    )
    assert denied.status_code == 403

    revoked = tc.delete(f"/api/v1/settings/api-keys/{body['id']}", headers=_auth(user))
    assert revoked.status_code == 204
    assert tc.get("/api/v1/settings/api-keys", headers=_auth(user)).json() == []
    assert tc.get("/api/v1/ext/inbox/whoami", headers={"X-API-Key": body["api_key"]}).status_code == 401


def test_rotate_keeps_manual_keys_and_mailbox_hides_them(client):
    tc, db = client
    user = _user(db, "agent@bizs.dev", external_ref="agent-ref")
    provision = create_user_api_key(db, user.id, name="Default", source=SOURCE_PROVISION)
    manual = create_user_api_key(db, user.id, name="Menu", source=SOURCE_MANUAL)
    db.commit()

    rotated = rotate_user_api_keys(db, user.id)
    db.commit()

    rows = db.query(UserApiKey).filter(UserApiKey.user_id == user.id, UserApiKey.is_active.is_(True)).all()
    by_source = {row.source: row for row in rows}
    assert set(by_source) == {SOURCE_PROVISION, SOURCE_MANUAL}
    assert by_source[SOURCE_MANUAL].key_prefix == manual[:12]
    assert by_source[SOURCE_MANUAL].key_secret == manual
    assert by_source[SOURCE_PROVISION].key_prefix == rotated[:12]
    assert by_source[SOURCE_PROVISION].key_secret is None
    assert by_source[SOURCE_PROVISION].key_prefix != provision[:12]

    details = tc.get("/api/v1/ext/mailbox/agent-ref", headers={"X-Api-Key": "test-provision-key"})
    assert details.status_code == 200, details.text
    prefixes = [item["key_prefix"] for item in details.json()["api_keys"]]
    assert prefixes == [rotated[:12]]
    assert manual not in details.text

    assert tc.get("/api/v1/ext/inbox/whoami", headers={"X-API-Key": manual}).status_code == 200
    send = tc.post(
        "/api/v1/ext/inbox/send",
        headers={"X-API-Key": manual},
        json={"to": "other@example.com", "subject": "hi", "text_body": "no"},
    )
    assert send.status_code == 403


def test_manual_key_can_send_includes_write_scope(client):
    tc, db = client
    user = _user(db, "sender@bizs.dev")
    headers = _auth(user)

    created = tc.post(
        "/api/v1/settings/api-keys",
        headers=headers,
        json={"name": "Send from agent", "can_send": True},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["scopes"] == ["email:read", "email:write"]

    who = tc.get("/api/v1/ext/inbox/whoami", headers={"X-API-Key": body["api_key"]})
    assert who.status_code == 200, who.text
    assert who.json()["scopes"] == ["email:read", "email:write"]
    assert who.json()["address"] == "sender@bizs.dev"

    readonly = tc.post("/api/v1/settings/api-keys", headers=headers, json={"name": "Menu"})
    assert readonly.status_code == 201, readonly.text
    assert readonly.json()["scopes"] == ["email:read"]
    denied = tc.post(
        "/api/v1/ext/inbox/send",
        headers={"X-API-Key": readonly.json()["api_key"]},
        json={"to": "other@example.com", "subject": "hi", "text_body": "no"},
    )
    assert denied.status_code == 403


def test_manual_key_cap(client):
    tc, db = client
    user = _user(db, "capped@bizs.dev")
    headers = _auth(user)
    for i in range(10):
        response = tc.post("/api/v1/settings/api-keys", headers=headers, json={"name": f"k{i}"})
        assert response.status_code == 201, response.text
    overflow = tc.post("/api/v1/settings/api-keys", headers=headers, json={"name": "overflow"})
    assert overflow.status_code == 400


def test_unread_summary_includes_alias_and_impersonation_not_groups(client):
    tc, db = client
    user = _user(db, "alice@bizs.dev")
    boss = _user(db, "boss@bizs.dev")
    primary = get_or_create_mailbox_for_user(db, user.email, user.id)
    alias = UserEmailAlias(id=generate_snowflake_id(), user_id=user.id, email="alias@bizs.dev")
    db.add(alias)
    db.flush()
    alias_box = get_or_create_mailbox_for_user(db, "alias@bizs.dev", user.id)
    boss_box = get_or_create_mailbox_for_user(db, boss.email, boss.id)
    db.add(UserEmailAlias(id=generate_snowflake_id(), user_id=boss.id, email="boss.alias@other.dev"))
    db.flush()
    boss_alias_box = get_or_create_mailbox_for_user(db, "boss.alias@other.dev", boss.id)
    db.add(
        AccountDelegation(
            id=generate_snowflake_id(),
            grantor_user_id=boss.id,
            delegate_user_id=user.id,
        )
    )
    group = MailGroup(
        id=generate_snowflake_id(),
        email="team@bizs.dev",
        name="Team",
        description=None,
        owner_id=user.id,
        is_active=True,
    )
    db.add(group)
    db.flush()
    db.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=group.id,
            user_id=user.id,
            role=GROUP_ROLE_OWNER,
        )
    )
    group_thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=group.id,
        mailbox_id=None,
        subject="Group",
        participants=[],
        message_count=1,
    )
    db.add(group_thread)
    db.flush()
    db.add(
        MailMessage(
            id=generate_snowflake_id(),
            thread_id=group_thread.id,
            user_id=None,
            group_id=group.id,
            direction="inbound",
            from_address="ext@example.com",
            to_address="team@bizs.dev",
            subject="Group",
            text_body="group",
            inbox_status="unread",
            occurred_at=datetime.now(UTC),
        )
    )

    own = _personal_thread(db, user, primary.id, "Own")
    aliased = _personal_thread(db, user, alias_box.id, "Alias")
    boss_thread = _personal_thread(db, boss, boss_box.id, "Boss")
    boss_alias_thread = _personal_thread(db, boss, boss_alias_box.id, "Boss alias")
    _inbound(db, thread=own, user_id=user.id, mailbox_id=primary.id, to_address=user.email)
    _inbound(db, thread=aliased, user_id=user.id, mailbox_id=alias_box.id, to_address="alias@bizs.dev")
    _inbound(db, thread=aliased, user_id=user.id, mailbox_id=alias_box.id, to_address="alias@bizs.dev")
    _inbound(db, thread=boss_thread, user_id=boss.id, mailbox_id=boss_box.id, to_address=boss.email)
    _inbound(
        db,
        thread=boss_alias_thread,
        user_id=boss.id,
        mailbox_id=boss_alias_box.id,
        to_address="boss.alias@other.dev",
    )
    db.commit()

    manual = create_user_api_key(db, user.id, name="Menu", source=SOURCE_MANUAL)
    db.commit()

    summary = tc.get("/api/v1/ext/inbox/unread-summary", headers={"X-API-Key": manual})
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["address"] == "alice@bizs.dev"
    assert body["personal"]["total"] == 3
    by_addr = {row["address"]: row["count"] for row in body["personal"]["by_mailbox"]}
    assert by_addr["alice@bizs.dev"] == 1
    assert by_addr["alias@bizs.dev"] == 2
    assert body["impersonation"] == [
        {
            "email": "boss@bizs.dev",
            "name": "boss",
            "unread_count": 2,
            "by_mailbox": [
                {"address": "boss.alias@other.dev", "count": 1},
                {"address": "boss@bizs.dev", "count": 1},
            ],
        }
    ]
    assert body["total"] == 5
