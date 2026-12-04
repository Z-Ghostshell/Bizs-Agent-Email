"""Tests for _resolve_recipient (personal vs alias vs group)."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401 — register all models for create_all
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mail_group import MailGroup, MailGroupAlias
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.processor.ingestion import _resolve_recipient
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _add_user(sess, email: str) -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name="Test",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def test_primary_email_wins(db_session):
    u = _add_user(db_session, "alice@bizs.dev")
    kind, user, group = _resolve_recipient(db_session, "alice@bizs.dev")
    assert kind == "personal"
    assert user and user.id == u.id
    assert group is None


def test_alias_resolves_to_owner(db_session):
    u = _add_user(db_session, "alice@bizs.dev")
    alias = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=u.id,
        email="alias1@bizs.dev",
    )
    db_session.add(alias)
    db_session.commit()

    kind, user, group = _resolve_recipient(db_session, "alias1@bizs.dev")
    assert kind == "personal"
    assert user and user.id == u.id
    assert group is None


def test_inactive_user_alias_not_matched(db_session):
    u = User(
        id=generate_snowflake_id(),
        email="alice@bizs.dev",
        name="Test",
        hashed_password=get_password_hash("x"),
        is_active=False,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    alias = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=u.id,
        email="gone@bizs.dev",
    )
    db_session.add(alias)
    db_session.commit()

    kind, user, group = _resolve_recipient(db_session, "gone@bizs.dev")
    assert kind is None
    assert user is None
    assert group is None


def test_group_after_alias(db_session):
    owner = _add_user(db_session, "owner@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="support@bizs.dev",
        name="Support",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    db_session.add(g)
    db_session.commit()

    kind, user, group = _resolve_recipient(db_session, "support@bizs.dev")
    assert kind == "group"
    assert user is None
    assert group and group.email == "support@bizs.dev"


def test_group_alias_resolves_to_same_group(db_session):
    owner = _add_user(db_session, "owner@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="support@bizs.dev",
        name="Support",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    db_session.add(g)
    db_session.flush()
    db_session.add(
        MailGroupAlias(
            id=generate_snowflake_id(),
            group_id=g.id,
            email="help@bizs.dev",
        ),
    )
    db_session.commit()

    kind, user, group = _resolve_recipient(db_session, "help@bizs.dev")
    assert kind == "group"
    assert user is None
    assert group and group.id == g.id
