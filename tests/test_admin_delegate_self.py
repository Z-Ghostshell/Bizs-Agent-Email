"""Admin self-delegate: become delegate of a non-admin user mailbox."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.user import USER_ROLE_ADMIN, USER_ROLE_USER, User
from hysp_mail.routers.admin import admin_delegate_self, list_users
from hysp_mail.routers.delegations import list_impersonation_targets
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _user(sess, email: str, *, role: str = USER_ROLE_USER, is_active: bool = True) -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=is_active,
        role=role,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def test_admin_delegate_self_ok(db_session):
    admin = _user(db_session, "admin@bizs.dev", role=USER_ROLE_ADMIN)
    alice = _user(db_session, "alice@bizs.dev")
    out = admin_delegate_self(str(alice.id), db=db_session, current_user=admin)
    assert out.delegate_email == admin.email
    targets = list_impersonation_targets(db=db_session, user=admin)
    assert [t.email for t in targets] == [alice.email]
    listed = list_users(db=db_session, current_user=admin)
    alice_row = next(u for u in listed if u.id == str(alice.id))
    assert alice_row.i_am_delegate is True
    admin_row = next(u for u in listed if u.id == str(admin.id))
    assert admin_row.i_am_delegate is False


def test_admin_delegate_self_rejects_other_admin(db_session):
    admin = _user(db_session, "admin2@bizs.dev", role=USER_ROLE_ADMIN)
    other = _user(db_session, "other-admin@bizs.dev", role=USER_ROLE_ADMIN)
    with pytest.raises(HTTPException) as exc:
        admin_delegate_self(str(other.id), db=db_session, current_user=admin)
    assert exc.value.status_code == 400
    assert "user role" in str(exc.value.detail).lower()


def test_admin_delegate_self_rejects_self(db_session):
    admin = _user(db_session, "admin3@bizs.dev", role=USER_ROLE_ADMIN)
    with pytest.raises(HTTPException) as exc:
        admin_delegate_self(str(admin.id), db=db_session, current_user=admin)
    assert exc.value.status_code == 400


def test_admin_delegate_self_rejects_inactive(db_session):
    admin = _user(db_session, "admin4@bizs.dev", role=USER_ROLE_ADMIN)
    inactive = _user(db_session, "gone@bizs.dev", is_active=False)
    with pytest.raises(HTTPException) as exc:
        admin_delegate_self(str(inactive.id), db=db_session, current_user=admin)
    assert exc.value.status_code == 400


def test_admin_delegate_self_conflict(db_session):
    admin = _user(db_session, "admin5@bizs.dev", role=USER_ROLE_ADMIN)
    alice = _user(db_session, "alice2@bizs.dev")
    admin_delegate_self(str(alice.id), db=db_session, current_user=admin)
    with pytest.raises(HTTPException) as exc:
        admin_delegate_self(str(alice.id), db=db_session, current_user=admin)
    assert exc.value.status_code == 409


def test_non_admin_cannot_delegate_self(db_session):
    user = _user(db_session, "plain@bizs.dev")
    alice = _user(db_session, "alice3@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        admin_delegate_self(str(alice.id), db=db_session, current_user=user)
    assert exc.value.status_code == 403
