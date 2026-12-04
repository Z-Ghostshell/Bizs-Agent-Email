"""Tests for deleted mail blob purge admin API."""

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
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.database.models.user import USER_ROLE_ADMIN, User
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


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user.id)})}"}


def test_purge_deleted_mail_dry_run(client, db_session):
    admin = _admin(db_session)
    db_session.add(
        DeletedMailMessage(
            id=generate_snowflake_id(),
            deletion_source="user_thread",
            original_message_id=generate_snowflake_id(),
            thread_id=generate_snowflake_id(),
            user_id=admin.id,
            mailbox_normalized_address="admin@bizs.dev",
            direction="inbound",
            from_address="x@y.com",
            to_address="admin@bizs.dev",
            subject="S",
            occurred_at=datetime.now(UTC),
            r2_bucket="b",
            r2_object_key="k.eml",
        ),
    )
    db_session.commit()

    r = client.post("/api/v1/admin/deleted-mail/purge?dry_run=true", headers=_auth(admin))
    assert r.status_code == 200
    body = r.json()
    assert body["dry_run"] is True
    assert body["matched"] == 1
    assert body["with_blob"] == 1


@patch("hysp_mail.features.maintenance.jobs.blob_purge.delete_object")
def test_purge_deleted_mail_apply(mock_delete, client, db_session):
    admin = _admin(db_session)
    row = DeletedMailMessage(
        id=generate_snowflake_id(),
        deletion_source="user_thread",
        original_message_id=generate_snowflake_id(),
        thread_id=generate_snowflake_id(),
        user_id=admin.id,
        mailbox_normalized_address="admin@bizs.dev",
        direction="inbound",
        from_address="x@y.com",
        to_address="admin@bizs.dev",
        subject="S",
        occurred_at=datetime.now(UTC),
        r2_bucket="b",
        r2_object_key="k.eml",
    )
    db_session.add(row)
    db_session.commit()

    r = client.post("/api/v1/admin/deleted-mail/purge?dry_run=false", headers=_auth(admin))
    assert r.status_code == 200
    assert r.json()["purged_keys"] == 1
    mock_delete.assert_called_once()
