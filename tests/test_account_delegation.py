"""Tests for account delegation and impersonation effective user."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.deps import get_effective_user, reject_impersonation_header
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.threads.visibility import visible_personal_threads_query
from hysp_mail.routers.aliases import list_aliases
from hysp_mail.routers.delegations import (
    MAX_DELEGATES_PER_GRANTOR,
    create_delegation,
    delete_delegation,
    list_delegations,
    list_impersonation_targets,
)
from hysp_mail.schemas.delegations import CreateDelegationRequest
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


def _delegate(sess, grantor: User, delegate: User) -> AccountDelegation:
    row = AccountDelegation(
        id=generate_snowflake_id(),
        grantor_user_id=grantor.id,
        delegate_user_id=delegate.id,
    )
    sess.add(row)
    sess.commit()
    sess.refresh(row)
    return row


def test_create_and_list_delegation(db_session):
    alice = _user(db_session, "alice@bizs.dev")
    bob = _user(db_session, "bob@hysp.org")
    out = create_delegation(CreateDelegationRequest(email=bob.email), db=db_session, user=alice)
    assert out.delegate_email == bob.email
    listed = list_delegations(db=db_session, user=alice)
    assert len(listed) == 1
    assert listed[0].delegate_email == bob.email


def test_self_delegation_rejected(db_session):
    alice = _user(db_session, "alice@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        create_delegation(CreateDelegationRequest(email=alice.email), db=db_session, user=alice)
    assert exc.value.status_code == 400


def test_unknown_delegate_rejected(db_session):
    alice = _user(db_session, "alice2@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        create_delegation(CreateDelegationRequest(email="nobody@bizs.dev"), db=db_session, user=alice)
    assert exc.value.status_code == 404


def test_delegation_resolves_unicode_domain(db_session):
    alice = _user(db_session, "alice-idna@bizs.dev")
    bob = _user(db_session, "bob@xn--bcher-kva.de")

    out = create_delegation(CreateDelegationRequest(email="bob@bücher.de"), db=db_session, user=alice)

    assert out.delegate_email == bob.email


def test_delegation_rejects_display_name_address(db_session):
    alice = _user(db_session, "alice-bare@bizs.dev")

    with pytest.raises(HTTPException) as exc:
        create_delegation(
            CreateDelegationRequest(email="Bob <bob@bizs.dev>"),
            db=db_session,
            user=alice,
        )

    assert exc.value.status_code == 400
    assert exc.value.detail == "Invalid email address"


def test_delegation_rejects_non_ascii_local_part(db_session):
    alice = _user(db_session, "alice-ascii@bizs.dev")

    with pytest.raises(HTTPException) as exc:
        create_delegation(CreateDelegationRequest(email="tést@bizs.dev"), db=db_session, user=alice)

    assert exc.value.status_code == 400
    assert exc.value.detail == "Invalid email address"


def test_max_delegates_cap(db_session):
    grantor = _user(db_session, "grantor@bizs.dev")
    for i in range(MAX_DELEGATES_PER_GRANTOR):
        d = _user(db_session, f"delegate{i}@bizs.dev")
        create_delegation(CreateDelegationRequest(email=d.email), db=db_session, user=grantor)
    extra = _user(db_session, "extra@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        create_delegation(CreateDelegationRequest(email=extra.email), db=db_session, user=grantor)
    assert exc.value.status_code == 400


def test_delete_delegation(db_session):
    alice = _user(db_session, "alice3@bizs.dev")
    bob = _user(db_session, "bob3@bizs.dev")
    row = create_delegation(CreateDelegationRequest(email=bob.email), db=db_session, user=alice)
    delete_delegation(row.id, db=db_session, user=alice)
    assert list_delegations(db=db_session, user=alice) == []


def test_impersonation_targets(db_session):
    alice = _user(db_session, "alice4@bizs.dev")
    bob = _user(db_session, "bob4@bizs.dev")
    _delegate(db_session, alice, bob)
    targets = list_impersonation_targets(db=db_session, user=bob)
    assert len(targets) == 1
    assert targets[0].email == alice.email


def test_get_effective_user_with_delegation(db_session):
    alice = _user(db_session, "alice5@bizs.dev")
    bob = _user(db_session, "bob5@bizs.dev")
    _delegate(db_session, alice, bob)
    effective = get_effective_user(current=bob, impersonate_id=alice.id, db=db_session)
    assert effective.id == alice.id


def test_get_effective_user_without_delegation_forbidden(db_session):
    alice = _user(db_session, "alice6@bizs.dev")
    bob = _user(db_session, "bob6@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        get_effective_user(current=bob, impersonate_id=alice.id, db=db_session)
    assert exc.value.status_code == 403


def test_impersonation_sees_grantor_personal_threads(db_session):
    from hysp_mail.database.models.email_thread import EmailThread

    alice = _user(db_session, "alice7@bizs.dev")
    bob = _user(db_session, "bob7@bizs.dev")
    _delegate(db_session, alice, bob)
    mb = get_or_create_mailbox_for_user(db_session, alice.email, alice.id)
    db_session.commit()
    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=alice.id,
        group_id=None,
        mailbox_id=mb.id,
        subject="S",
        participants=[],
        message_count=0,
    )
    db_session.add(t)
    db_session.commit()

    assert visible_personal_threads_query(db_session, bob).count() == 0
    effective = get_effective_user(current=bob, impersonate_id=alice.id, db=db_session)
    assert visible_personal_threads_query(db_session, effective).count() == 1


def test_reject_impersonation_header_on_admin(db_session):
    alice = _user(db_session, "alice8@bizs.dev")
    with pytest.raises(HTTPException) as exc:
        reject_impersonation_header(impersonate_id=alice.id)
    assert exc.value.status_code == 403


def test_delegate_lists_grantor_aliases(db_session):
    alice = _user(db_session, "alice-alias@bizs.dev")
    bob = _user(db_session, "bob-alias@bizs.dev")
    _delegate(db_session, alice, bob)
    alias = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=alice.id,
        email="sales@bizs.dev",
    )
    db_session.add(alias)
    db_session.commit()

    assert list_aliases(db=db_session, user=bob) == []
    effective = get_effective_user(current=bob, impersonate_id=alice.id, db=db_session)
    grantor_aliases = list_aliases(db=db_session, user=effective)
    assert len(grantor_aliases) == 1
    assert grantor_aliases[0].email == "sales@bizs.dev"


def test_cross_domain_delegate_ok(db_session):
    alice = _user(db_session, "alice@bizs.dev")
    bob = _user(db_session, "bob@other.org")
    out = create_delegation(CreateDelegationRequest(email=bob.email), db=db_session, user=alice)
    assert out.delegate_email == bob.email
