"""Tests for mailbox holder clearing."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    OWNER_USER_ALIAS,
    OWNER_USER_PRIMARY,
    AddressRegistry,
)
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.address_registry import release_legacy_address
from hysp_mail.features.accounts.mailbox import (
    clear_mailbox_holder_if_unreferenced,
    get_or_create_mailbox_for_user,
    transfer_user_primary_address,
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


def test_clear_holder_when_address_unclaimed(db_session):
    u = _user(db_session, "alice@bizs.dev")
    alias = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=u.id,
        email="alias@bizs.dev",
    )
    db_session.add(alias)
    db_session.flush()
    mb = get_or_create_mailbox_for_user(db_session, alias.email, u.id)
    release_legacy_address(
        db_session,
        address=alias.email,
        owner_kind=OWNER_USER_ALIAS,
        owner_ref=u.id,
        source_ref=alias.id,
    )
    db_session.delete(alias)
    db_session.commit()
    assert mb.current_user_id == u.id

    clear_mailbox_holder_if_unreferenced(db_session, "alias@bizs.dev")
    db_session.commit()
    db_session.refresh(mb)
    assert mb.current_user_id is None


def test_clear_skips_when_primary_still_claims_address(db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb = get_or_create_mailbox_for_user(db_session, "alice@bizs.dev", u.id)
    db_session.commit()

    clear_mailbox_holder_if_unreferenced(db_session, "alice@bizs.dev")
    db_session.commit()
    db_session.refresh(mb)
    assert mb.current_user_id == u.id


def test_clear_holder_accepts_malformed_legacy_address(db_session):
    u = _user(db_session, "owner@bizs.dev")
    alias_id = generate_snowflake_id()
    mailbox = Mailbox(
        id=generate_snowflake_id(),
        normalized_address="legacy@localhost",
        current_user_id=u.id,
    )
    registry = AddressRegistry(
        normalized_address="legacy@localhost",
        state=ADDRESS_ASSIGNED,
        address_kind="legacy",
        owner_kind=OWNER_USER_ALIAS,
        owner_ref=str(u.id),
        source_ref=str(alias_id),
        revision=1,
        policy_version="legacy-v1",
    )
    db_session.add_all([mailbox, registry])
    db_session.flush()

    release_legacy_address(
        db_session,
        address=" Legacy@LOCALHOST ",
        owner_kind=OWNER_USER_ALIAS,
        owner_ref=u.id,
        source_ref=alias_id,
    )
    clear_mailbox_holder_if_unreferenced(db_session, " Legacy@LOCALHOST ")
    db_session.flush()

    assert mailbox.current_user_id is None


def test_missing_registry_repair_accepts_malformed_historical_primary(db_session):
    u = _user(db_session, "legacy@localhost")

    mailbox = get_or_create_mailbox_for_user(db_session, u.email, u.id)

    assert mailbox.normalized_address == "legacy@localhost"
    assert mailbox.current_user_id == u.id
    registry = db_session.get(AddressRegistry, "legacy@localhost")
    assert registry is not None
    assert registry.owner_kind == OWNER_USER_PRIMARY


def test_projection_accepts_unicode_domain_for_canonical_registry_key(db_session):
    u = _user(db_session, "owner-idna@bizs.dev")
    registry = AddressRegistry(
        normalized_address="user@xn--bcher-kva.de",
        state=ADDRESS_ASSIGNED,
        address_kind="legacy",
        owner_kind=OWNER_USER_ALIAS,
        owner_ref=str(u.id),
        source_ref=str(generate_snowflake_id()),
        revision=1,
        policy_version="legacy-v1",
    )
    db_session.add(registry)
    db_session.flush()

    mailbox = get_or_create_mailbox_for_user(
        db_session,
        "user@bücher.de",
        u.id,
    )

    assert mailbox.normalized_address == "user@xn--bcher-kva.de"
    assert mailbox.current_user_id == u.id


def test_transfer_primary_accepts_malformed_legacy_old_address(db_session):
    u = _user(db_session, "legacy@localhost")
    mailbox = Mailbox(
        id=generate_snowflake_id(),
        normalized_address="legacy@localhost",
        current_user_id=u.id,
    )
    registry = AddressRegistry(
        normalized_address="legacy@localhost",
        state=ADDRESS_ASSIGNED,
        address_kind="legacy",
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref=str(u.id),
        source_ref=str(u.id),
        revision=1,
        policy_version="legacy-v1",
    )
    db_session.add_all([mailbox, registry])
    db_session.commit()

    projection = transfer_user_primary_address(
        db_session,
        u,
        "replacement@bizs.dev",
    )
    db_session.commit()

    assert u.email == "replacement@bizs.dev"
    assert projection.normalized_address == "replacement@bizs.dev"
    assert db_session.get(AddressRegistry, "legacy@localhost") is None
    assert mailbox.current_user_id is None
