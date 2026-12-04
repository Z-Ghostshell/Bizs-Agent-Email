"""Tests for canonical cross-kind address ownership."""

from __future__ import annotations

from itertools import product

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.managed_mail import (
    ADDRESS_RETIRED,
    LEGACY_OWNER_KINDS,
    OWNER_GROUP_ALIAS,
    OWNER_GROUP_PRIMARY,
    OWNER_USER_ALIAS,
    OWNER_USER_PRIMARY,
    AddressRegistry,
)
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.address_registry import (
    AddressConflictError,
    claim_legacy_address,
    ensure_personal_mailbox_projection,
    release_legacy_address,
)
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    yield session
    session.close()


@pytest.mark.parametrize(("first_kind", "second_kind"), product(sorted(LEGACY_OWNER_KINDS), repeat=2))
def test_every_legacy_owner_kind_collides_with_a_different_owner(db_session, first_kind: str, second_kind: str) -> None:
    first = claim_legacy_address(
        db_session,
        address="Shared@bizs.dev",
        owner_kind=first_kind,
        owner_ref="owner-1",
        source_ref="source-1",
    )

    with pytest.raises(AddressConflictError):
        claim_legacy_address(
            db_session,
            address="shared@BIZS.DEV",
            owner_kind=second_kind,
            owner_ref="owner-2",
            source_ref="source-2",
        )

    assert db_session.get(AddressRegistry, "shared@bizs.dev") is first


def test_exact_claim_replay_is_idempotent(db_session) -> None:
    first = claim_legacy_address(
        db_session,
        address="owner@bizs.dev",
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref=123,
        source_ref=123,
    )
    replay = claim_legacy_address(
        db_session,
        address="OWNER@BIZS.DEV",
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref=123,
        source_ref=123,
    )

    assert replay is first
    assert db_session.query(AddressRegistry).count() == 1


def test_stale_release_cannot_delete_another_owner(db_session) -> None:
    claim_legacy_address(
        db_session,
        address="group@bizs.dev",
        owner_kind=OWNER_GROUP_PRIMARY,
        owner_ref=123,
        source_ref=123,
    )

    with pytest.raises(AddressConflictError):
        release_legacy_address(
            db_session,
            address="group@bizs.dev",
            owner_kind=OWNER_GROUP_ALIAS,
            owner_ref=123,
            source_ref=456,
        )

    assert db_session.get(AddressRegistry, "group@bizs.dev") is not None


def test_exact_owner_refs_cannot_release_retired_registry_row(db_session) -> None:
    row = AddressRegistry(
        normalized_address="retired@bizs.app",
        state=ADDRESS_RETIRED,
        address_kind="managed",
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref="123",
        source_ref="123",
        revision=1,
        policy_version="managed-mail-v1",
    )
    db_session.add(row)
    db_session.flush()

    with pytest.raises(AddressConflictError):
        release_legacy_address(
            db_session,
            address=row.normalized_address,
            owner_kind=OWNER_USER_PRIMARY,
            owner_ref=123,
            source_ref=123,
        )

    assert db_session.get(AddressRegistry, row.normalized_address) is row


def test_release_uses_same_idna_key_as_claim(db_session) -> None:
    claim_legacy_address(
        db_session,
        address="user@bücher.de",
        owner_kind=OWNER_USER_ALIAS,
        owner_ref=123,
        source_ref=456,
    )

    release_legacy_address(
        db_session,
        address="user@bücher.de",
        owner_kind=OWNER_USER_ALIAS,
        owner_ref=123,
        source_ref=456,
    )

    assert db_session.get(AddressRegistry, "user@xn--bcher-kva.de") is None


def test_release_accepts_migration_canonicalized_malformed_legacy_address(db_session) -> None:
    row = AddressRegistry(
        normalized_address="malformed-address",
        state="assigned",
        address_kind="legacy",
        owner_kind=OWNER_USER_ALIAS,
        owner_ref="123",
        source_ref="456",
        revision=1,
        policy_version="legacy-v1",
    )
    db_session.add(row)
    db_session.flush()

    release_legacy_address(
        db_session,
        address=" Malformed-Address ",
        owner_kind=OWNER_USER_ALIAS,
        owner_ref=123,
        source_ref=456,
    )

    assert db_session.get(AddressRegistry, "malformed-address") is None


def test_personal_mailbox_projection_never_transfers_holder(db_session) -> None:
    first_user = User(
        id=generate_snowflake_id(),
        email="first@bizs.dev",
        name="First",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    second_user = User(
        id=generate_snowflake_id(),
        email="second@bizs.dev",
        name="Second",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    db_session.add_all([first_user, second_user])
    db_session.flush()
    claim_legacy_address(
        db_session,
        address=first_user.email,
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref=first_user.id,
        source_ref=first_user.id,
    )
    mailbox = ensure_personal_mailbox_projection(
        db_session,
        address=first_user.email,
        user_id=first_user.id,
        owner_kinds={OWNER_USER_PRIMARY, OWNER_USER_ALIAS},
    )

    with pytest.raises(AddressConflictError):
        ensure_personal_mailbox_projection(
            db_session,
            address=first_user.email,
            user_id=second_user.id,
            owner_kinds={OWNER_USER_PRIMARY, OWNER_USER_ALIAS},
        )

    assert mailbox.current_user_id == first_user.id


def test_inactive_owner_keeps_address_occupied(db_session) -> None:
    user = User(
        id=generate_snowflake_id(),
        email="inactive@bizs.dev",
        name="Inactive",
        hashed_password=get_password_hash("x"),
        is_active=False,
    )
    db_session.add(user)
    db_session.flush()
    claim_legacy_address(
        db_session,
        address=user.email,
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref=user.id,
        source_ref=user.id,
    )

    with pytest.raises(AddressConflictError):
        claim_legacy_address(
            db_session,
            address=user.email,
            owner_kind=OWNER_GROUP_PRIMARY,
            owner_ref=456,
            source_ref=456,
        )
