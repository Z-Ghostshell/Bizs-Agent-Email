"""Tests for personal email alias router (list/create/update/delete)."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.user import USER_ROLE_ADMIN, USER_ROLE_USER, User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.routers.aliases import (
    CreateAliasRequest,
    UpdateAliasRequest,
    create_alias,
    delete_alias,
    list_aliases,
    update_alias,
)
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _user(sess, email: str, *, role: str = USER_ROLE_USER) -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role=role,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def test_list_aliases_any_user_ok(db_session) -> None:
    user = _user(db_session, "alice@bizs.dev")
    row = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=user.id,
        email="support@bizs.dev",
    )
    db_session.add(row)
    db_session.commit()

    out = list_aliases(db=db_session, user=user)
    assert len(out) == 1
    assert out[0].email == "support@bizs.dev"


def test_create_alias_admin_ok(db_session) -> None:
    admin = _user(db_session, "admin@bizs.dev", role=USER_ROLE_ADMIN)
    out = create_alias(
        body=CreateAliasRequest(email="support@bizs.dev"),
        db=db_session,
        user=admin,
    )
    assert out.email == "support@bizs.dev"


def test_create_alias_regular_user_forbidden(db_session) -> None:
    user = _user(db_session, "alice@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        create_alias(
            body=CreateAliasRequest(email="support@bizs.dev"),
            db=db_session,
            user=user,
        )
    assert exc.value.status_code == 403


def test_update_alias_regular_user_forbidden(db_session) -> None:
    admin = _user(db_session, "admin@bizs.dev", role=USER_ROLE_ADMIN)
    row = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=admin.id,
        email="support@bizs.dev",
    )
    db_session.add(row)
    db_session.commit()

    user = _user(db_session, "alice@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        update_alias(
            alias_id=str(row.id),
            body=UpdateAliasRequest(display_name="Support"),
            db=db_session,
            user=user,
        )
    assert exc.value.status_code == 403


def test_delete_alias_regular_user_forbidden(db_session) -> None:
    admin = _user(db_session, "admin@bizs.dev", role=USER_ROLE_ADMIN)
    row = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=admin.id,
        email="support@bizs.dev",
    )
    db_session.add(row)
    db_session.commit()

    user = _user(db_session, "alice@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        delete_alias(alias_id=str(row.id), db=db_session, user=user)
    assert exc.value.status_code == 403
