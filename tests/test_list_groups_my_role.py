"""Tests for GET /api/v1/groups list including my_role."""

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
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_MANAGER,
    GROUP_ROLE_MEMBER,
    GROUP_ROLE_OWNER,
    MailGroup,
    MailGroupMember,
)
from hysp_mail.database.models.user import User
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


def _user(sess, email: str) -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name=email.split("@")[0],
        hashed_password=get_password_hash("pass"),
        is_active=True,
        role="user",
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _auth(user: User) -> dict[str, str]:
    token = create_access_token({"sub": str(user.id)})
    return {"Authorization": f"Bearer {token}"}


def test_list_groups_includes_my_role(client, db_session):
    owner = _user(db_session, "owner@bizs.dev")
    member = _user(db_session, "mem@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="team@bizs.dev",
        name="Team",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    db_session.add(g)
    db_session.flush()
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=owner.id,
            role=GROUP_ROLE_OWNER,
        ),
    )
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=member.id,
            role=GROUP_ROLE_MEMBER,
        ),
    )
    db_session.commit()

    r_owner = client.get("/api/v1/groups", headers=_auth(owner))
    assert r_owner.status_code == 200
    assert r_owner.json()[0]["my_role"] == GROUP_ROLE_OWNER

    r_member = client.get("/api/v1/groups", headers=_auth(member))
    assert r_member.status_code == 200
    assert r_member.json()[0]["my_role"] == GROUP_ROLE_MEMBER


def test_get_group_includes_my_role(client, db_session):
    owner = _user(db_session, "owner2@bizs.dev")
    mgr = _user(db_session, "mgr@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="ops@bizs.dev",
        name="Ops",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    db_session.add(g)
    db_session.flush()
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=owner.id,
            role=GROUP_ROLE_OWNER,
        ),
    )
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=mgr.id,
            role=GROUP_ROLE_MANAGER,
        ),
    )
    db_session.commit()

    r = client.get(f"/api/v1/groups/{g.id}", headers=_auth(mgr))
    assert r.status_code == 200
    assert r.json()["my_role"] == GROUP_ROLE_MANAGER
