"""Tests for admin system operation logs API."""

from __future__ import annotations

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
from hysp_mail.database.models.system_outbound_operation_log import (
    OPERATION_VERIFICATION,
    TRIGGER_SET_FORWARDING,
    SystemOutboundOperationLog,
)
from hysp_mail.database.models.user import USER_ROLE_ADMIN, USER_ROLE_USER, User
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
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user.id)})}"}


def _log_row(user: User) -> SystemOutboundOperationLog:
    return SystemOutboundOperationLog(
        id=generate_snowflake_id(),
        operation=OPERATION_VERIFICATION,
        trigger=TRIGGER_SET_FORWARDING,
        user_id=user.id,
        user_email=user.email,
        destination_email="dest@example.com",
        send_success=True,
        storage_success=True,
    )


def test_system_operation_logs_requires_admin(client, db_session):
    user = _user(db_session, role=USER_ROLE_USER)
    r = client.get("/api/v1/admin/system-operation-logs", headers=_auth(user))
    assert r.status_code == 403


def test_system_operation_logs_list(client, db_session):
    admin = _user(db_session)
    db_session.add(_log_row(admin))
    db_session.commit()
    r = client.get("/api/v1/admin/system-operation-logs", headers=_auth(admin))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1
    assert body["items"][0]["operation"] == OPERATION_VERIFICATION
    assert body["items"][0]["destination_email"] == "dest@example.com"


def test_system_operation_logs_filter_operation(client, db_session):
    admin = _user(db_session)
    db_session.add(_log_row(admin))
    db_session.commit()
    r = client.get(
        "/api/v1/admin/system-operation-logs?operation=auto_forward",
        headers=_auth(admin),
    )
    assert r.status_code == 200
    assert r.json()["total"] == 0
