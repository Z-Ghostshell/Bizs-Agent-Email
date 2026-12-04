"""Tests for scoped R2 backfill service and admin API."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.jwt_utils import create_access_token
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.mail_group import MailGroup
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import USER_ROLE_ADMIN, User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.maintenance.jobs.inbound_backfill import (
    collect_all_r2_eml_keys,
    collect_r2_keys_for_mailbox,
    collect_r2_keys_for_mailboxes,
    mailbox_addresses_for_user,
    plan_backfill_keys,
)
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


@pytest.fixture
def client(db_session):
    app = create_app()

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _admin(sess) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="admin@bizs.dev",
        name="Admin",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role=USER_ROLE_ADMIN,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _target_user(sess) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="hiram@bizs.dev",
        name="Hiram",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user.id)})}"}


def test_plan_backfill_keys_dry_run_counts(db_session):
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
    assert result["scanned"] == 2
    assert result["ingested"] == 1
    assert result["skipped"] == 1

    ow = plan_backfill_keys(db_session, [KEY_A, KEY_B], overwrite=True)
    assert ow["ingested"] == 2
    assert ow["overwritten"] == 1


@patch("hysp_mail.features.maintenance.jobs.inbound_backfill.list_object_keys")
def test_collect_r2_keys_for_mailbox_time_filter(mock_list, db_session):
    mock_list.side_effect = lambda _bucket, prefix: {
        "bizs.dev/hiram/": [KEY_A, KEY_B],
    }.get(prefix, [])

    since = datetime(2026, 3, 1, tzinfo=UTC)
    until = datetime(2026, 3, 31, 23, 59, 59, tzinfo=UTC)
    keys = collect_r2_keys_for_mailbox("bucket", "hiram@bizs.dev", since=since, until=until)
    assert keys == [KEY_A]


def test_mailbox_addresses_for_user_includes_aliases(db_session):
    user = _target_user(db_session)
    db_session.add(
        UserEmailAlias(
            id=generate_snowflake_id(),
            user_id=user.id,
            email="hiram@hysp.org",
            display_name=None,
        )
    )
    db_session.commit()
    addrs = mailbox_addresses_for_user(db_session, user)
    assert addrs == ["hiram@bizs.dev", "hiram@hysp.org"]


@patch("hysp_mail.features.maintenance.jobs.inbound_backfill.list_object_keys")
def test_collect_r2_keys_for_mailboxes_unions_prefixes(mock_list, db_session):
    mock_list.side_effect = lambda _bucket, prefix: {
        "bizs.dev/hiram/": [KEY_A],
        "hysp.org/hiram/": [KEY_B],
    }.get(prefix, [])

    keys = collect_r2_keys_for_mailboxes(
        "bucket",
        ["hiram@bizs.dev", "hiram@hysp.org"],
        since=None,
        until=None,
    )
    assert keys == [KEY_A, KEY_B]


def test_backfill_targets_lists_all_domains(client, db_session, monkeypatch):
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", "hysp.org")
    get_settings.cache_clear()
    admin = _admin(db_session)
    db_session.add(
        User(
            id=generate_snowflake_id(),
            email="extra@hysp.org",
            name="Extra",
            hashed_password=get_password_hash("x"),
            is_active=True,
            role="user",
        )
    )
    db_session.commit()

    r = client.get("/api/v1/admin/backfill/targets", headers=_auth(admin))
    assert r.status_code == 200
    body = r.json()
    assert "hysp.org" in body["supported_domains"]
    emails = [u["email"] for u in body["users"]]
    assert "extra@hysp.org" in emails
    assert "admin@bizs.dev" in emails
    get_settings.cache_clear()


def test_backfill_user_and_group_mutually_exclusive(client, db_session):
    admin = _admin(db_session)
    user = _target_user(db_session)
    headers = _auth(admin)

    r = client.post(
        "/api/v1/admin/backfill",
        headers=headers,
        params={"user_id": str(user.id), "group_id": "1", "dry_run": "true"},
    )
    assert r.status_code == 400


@patch("hysp_mail.routers.admin.run_backfill")
def test_backfill_scoped_dry_run_api(mock_run, client, db_session):
    admin = _admin(db_session)
    target = _target_user(db_session)
    mock_run.return_value = {
        "dry_run": True,
        "scanned": 3,
        "ingested": 2,
        "skipped": 1,
        "errors": 0,
        "overwritten": 0,
    }
    headers = _auth(admin)

    r = client.post(
        "/api/v1/admin/backfill",
        headers=headers,
        params={"user_id": str(target.id), "dry_run": "true"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["dry_run"] is True
    assert body["scanned"] == 3
    assert body["ingested"] == 2
    mock_run.assert_called_once()
    kwargs = mock_run.call_args.kwargs
    assert kwargs["mailbox_emails"] == ["hiram@bizs.dev"]
    assert kwargs["dry_run"] is True


@patch("hysp_mail.routers.admin.run_backfill")
def test_backfill_group_scoped(mock_run, client, db_session):
    admin = _admin(db_session)
    gid = generate_snowflake_id()
    db_session.add(
        MailGroup(
            id=gid,
            email="team@bizs.dev",
            name="Team",
            owner_id=admin.id,
            is_active=True,
        )
    )
    db_session.commit()
    mock_run.return_value = {
        "dry_run": True,
        "scanned": 1,
        "ingested": 1,
        "skipped": 0,
        "errors": 0,
        "overwritten": 0,
    }

    r = client.post(
        "/api/v1/admin/backfill",
        headers=_auth(admin),
        params={"group_id": str(gid), "dry_run": "true"},
    )
    assert r.status_code == 200
    assert mock_run.call_args.kwargs["mailbox_emails"] == ["team@bizs.dev"]


@patch("hysp_mail.features.maintenance.jobs.inbound_backfill.list_object_keys")
def test_collect_outbound_keys_for_mailbox(mock_list, db_session):
    from hysp_mail.features.maintenance.jobs.inbound_backfill import collect_outbound_keys_for_mailbox

    outbound_key = "outbound/bizs.dev/hiram/2026-07-04/r/1/x.eml"
    mock_list.return_value = [outbound_key]
    keys = collect_outbound_keys_for_mailbox("bucket", "hiram@bizs.dev", since=None, until=None)
    assert keys == [outbound_key]


def test_collect_all_r2_eml_keys_excludes_outbound():
    with patch("hysp_mail.features.maintenance.jobs.inbound_backfill.list_object_keys") as list_keys:
        list_keys.return_value = [
            KEY_A,
            "outbound/bizs.dev/hiram/2026-07-04/r/1/x.eml",
            "not-eml.txt",
        ]
        keys = collect_all_r2_eml_keys("bucket")
    assert keys == [KEY_A]
