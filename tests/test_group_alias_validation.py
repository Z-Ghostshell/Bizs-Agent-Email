"""Tests for validate_new_group_alias_email and user alias vs group alias conflicts."""

from __future__ import annotations

import pytest
from fastapi import HTTPException, status
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mail_group import MailGroup, MailGroupAlias
from hysp_mail.database.models.user import User
from hysp_mail.features.aliases.validation import validate_new_alias_email, validate_new_group_alias_email
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _user(sess, email: str) -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _group(sess, owner: User, email: str) -> MailGroup:
    g = MailGroup(
        id=generate_snowflake_id(),
        email=email,
        name="G",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    sess.add(g)
    sess.commit()
    sess.refresh(g)
    return g


def test_validate_new_group_alias_ok(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    g = _group(db_session, owner, "team@bizs.dev")
    addr = validate_new_group_alias_email(db_session, g, "alias1@bizs.dev")
    assert addr == "alias1@bizs.dev"


def test_group_alias_rejects_primary_duplicate(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    g = _group(db_session, owner, "team@bizs.dev")
    with pytest.raises(HTTPException) as ei:
        validate_new_group_alias_email(db_session, g, "team@bizs.dev")
    assert ei.value.status_code == status.HTTP_400_BAD_REQUEST


def test_user_alias_same_domain_ok(db_session):
    u = _user(db_session, "alice@moe-team.com")
    addr = validate_new_alias_email(db_session, u, "support@moe-team.com")
    assert addr == "support@moe-team.com"


def test_user_alias_cross_domain_rejected(db_session):
    u = _user(db_session, "alice@moe-team.com")
    with pytest.raises(HTTPException) as ei:
        validate_new_alias_email(db_session, u, "support@bizs.dev")
    assert ei.value.status_code == status.HTTP_400_BAD_REQUEST


def test_group_alias_same_domain_ok(db_session):
    owner = _user(db_session, "owner@moe-team.com")
    g = _group(db_session, owner, "team@moe-team.com")
    addr = validate_new_group_alias_email(db_session, g, "sales@moe-team.com")
    assert addr == "sales@moe-team.com"


def test_group_alias_cross_domain_rejected(db_session):
    owner = _user(db_session, "owner@moe-team.com")
    g = _group(db_session, owner, "team@moe-team.com")
    with pytest.raises(HTTPException) as ei:
        validate_new_group_alias_email(db_session, g, "sales@bizs.dev")
    assert ei.value.status_code == status.HTTP_400_BAD_REQUEST


def test_user_alias_rejects_group_alias_conflict(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    g = _group(db_session, owner, "team@bizs.dev")
    db_session.add(
        MailGroupAlias(
            id=generate_snowflake_id(),
            group_id=g.id,
            email="shared@bizs.dev",
        ),
    )
    db_session.commit()
    u2 = _user(db_session, "bob@bizs.dev")
    with pytest.raises(HTTPException) as ei:
        validate_new_alias_email(db_session, u2, "shared@bizs.dev")
    assert ei.value.status_code == status.HTTP_409_CONFLICT
