"""Tests for admin operation audit log."""

from __future__ import annotations

import json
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
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.admin_operation_audit import AdminOperationAudit
from hysp_mail.database.models.user import USER_ROLE_ADMIN, USER_ROLE_USER, User
from hysp_mail.features.maintenance.audit import OPERATION_R2_BACKFILL, sanitize_audit_result
from hysp_mail.utils.snowflake import generate_snowflake_id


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


def _user(sess, *, role: str = USER_ROLE_ADMIN) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="admin@bizs.dev" if role == USER_ROLE_ADMIN else "user@bizs.dev",
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role=role,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _auth(user: User) -> dict[str, str]:
    token = create_access_token({"sub": str(user.id)})
    return {"Authorization": f"Bearer {token}"}


def _sample_backfill_result() -> dict:
    entries = [
        {
            "object_key": f"bizs.dev/hiram/2026-03-22/sender/1774180800000/{i}.eml",
            "direction": "inbound",
            "outcome": "would_skip",
            "stored_at_ms": 1774180800000,
            "mail_message_id": None,
            "error": None,
        }
        for i in range(3)
    ]
    return {
        "dry_run": True,
        "scanned": 3,
        "ingested": 0,
        "skipped": 3,
        "errors": 0,
        "overwritten": 0,
        "eml_total": 3,
        "eml_entries": entries,
        "sample": entries,
        "eml_entries_capped": False,
    }


@patch("hysp_mail.routers.admin.run_backfill")
def test_backfill_writes_audit(mock_run, client, db_session):
    admin = _user(db_session)
    mock_run.return_value = _sample_backfill_result()
    r = client.post("/api/v1/admin/backfill?dry_run=true", headers=_auth(admin))
    assert r.status_code == 200
    body = r.json()
    assert "eml_entries" not in body
    assert body["eml_total"] == 3
    assert len(body["sample"]) == 3

    row = db_session.query(AdminOperationAudit).one()
    assert row.operation == OPERATION_R2_BACKFILL
    assert row.actor_user_id == admin.id
    assert row.success is True
    assert row.result["scanned"] == 3
    assert len(row.result["eml_entries"]) == 3


def test_operation_audits_list_requires_admin(client, db_session):
    user = _user(db_session, role=USER_ROLE_USER)
    r = client.get("/api/v1/admin/operation-audits", headers=_auth(user))
    assert r.status_code == 403


@patch("hysp_mail.routers.admin.run_backfill")
def test_operation_audits_list_strips_eml_entries(mock_run, client, db_session):
    admin = _user(db_session)
    mock_run.return_value = _sample_backfill_result()
    client.post("/api/v1/admin/backfill?dry_run=true", headers=_auth(admin))
    r = client.get("/api/v1/admin/operation-audits", headers=_auth(admin))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["operation"] == OPERATION_R2_BACKFILL
    assert "eml_entries" not in (item["result"] or {})
    assert item["result"]["eml_total"] == 3
    assert len(item["result"]["sample"]) == 3


@patch("hysp_mail.routers.admin.run_backfill")
def test_operation_audit_result_download(mock_run, client, db_session):
    admin = _user(db_session)
    mock_run.return_value = _sample_backfill_result()
    client.post("/api/v1/admin/backfill?dry_run=true", headers=_auth(admin))
    row = db_session.query(AdminOperationAudit).one()

    r = client.get(
        f"/api/v1/admin/operation-audits/{row.id}/result/download",
        headers=_auth(admin),
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    data = json.loads(r.content)
    assert len(data["eml_entries"]) == 3


def test_sanitize_audit_result_non_backfill_unchanged():
    payload = {"matched": 1, "sample": [{"id": "x"}]}
    assert sanitize_audit_result("deleted_mail_blob_purge", payload) == payload
