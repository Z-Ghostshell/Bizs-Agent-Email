"""Tests for same-domain rules: group members and admin group creation."""

from __future__ import annotations

import pytest
from fastapi import HTTPException, status
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mail_group import GROUP_ROLE_MEMBER, GROUP_ROLE_OWNER, MailGroup, MailGroupMember
from hysp_mail.database.models.user import USER_ROLE_ADMIN, User
from hysp_mail.routers.admin import AdminGroupCreate, create_admin_group
from hysp_mail.routers.groups import MemberAdd, add_group_member_impl
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def _user(sess, email: str, *, role: str = "user") -> User:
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
    sess.flush()
    sess.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=owner.id,
            role=GROUP_ROLE_OWNER,
        ),
    )
    sess.commit()
    sess.refresh(g)
    return g


def test_add_member_same_domain_ok(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    g = _group(db_session, owner, "team@bizs.dev")
    newbie = _user(db_session, "newbie@bizs.dev")
    out = add_group_member_impl(
        db_session,
        g,
        MemberAdd(email=newbie.email, role=GROUP_ROLE_MEMBER),
        GROUP_ROLE_OWNER,
    )
    assert out.email == newbie.email


def test_add_member_cross_domain_rejected(db_session):
    owner = _user(db_session, "owner@moe-team.com")
    g = _group(db_session, owner, "team@moe-team.com")
    bizs_user = _user(db_session, "alice@bizs.dev")
    with pytest.raises(HTTPException) as ei:
        add_group_member_impl(
            db_session,
            g,
            MemberAdd(email=bizs_user.email, role=GROUP_ROLE_MEMBER),
            GROUP_ROLE_OWNER,
        )
    assert ei.value.status_code == status.HTTP_400_BAD_REQUEST


def test_add_member_resolves_unicode_domain(db_session):
    owner = _user(db_session, "owner@xn--bcher-kva.de")
    group = _group(db_session, owner, "team@xn--bcher-kva.de")
    member = _user(db_session, "member@xn--bcher-kva.de")

    out = add_group_member_impl(
        db_session,
        group,
        MemberAdd(email="member@bücher.de", role=GROUP_ROLE_MEMBER),
        GROUP_ROLE_OWNER,
    )

    assert out.email == member.email


def test_add_member_rejects_display_name_address(db_session):
    owner = _user(db_session, "owner-bare@bizs.dev")
    group = _group(db_session, owner, "team-bare@bizs.dev")

    with pytest.raises(HTTPException) as exc:
        add_group_member_impl(
            db_session,
            group,
            MemberAdd(email="Member <member@bizs.dev>", role=GROUP_ROLE_MEMBER),
            GROUP_ROLE_OWNER,
        )

    assert exc.value.status_code == status.HTTP_400_BAD_REQUEST
    assert exc.value.detail == "Invalid email address"


def test_add_member_rejects_non_ascii_local_part(db_session):
    owner = _user(db_session, "owner-ascii@bizs.dev")
    group = _group(db_session, owner, "team-ascii@bizs.dev")

    with pytest.raises(HTTPException) as exc:
        add_group_member_impl(
            db_session,
            group,
            MemberAdd(email="tést@bizs.dev", role=GROUP_ROLE_MEMBER),
            GROUP_ROLE_OWNER,
        )

    assert exc.value.status_code == status.HTTP_400_BAD_REQUEST
    assert exc.value.detail == "Invalid email address"


def test_create_admin_group_same_domain_ok(db_session):
    admin = _user(db_session, "admin@moe-team.com", role=USER_ROLE_ADMIN)
    out = create_admin_group(
        body=AdminGroupCreate(email="support", name="Support"),
        db=db_session,
        current_user=admin,
    )
    assert out.email == "support@moe-team.com"


def test_create_admin_group_cross_domain_rejected(db_session):
    admin = _user(db_session, "admin@bizs.dev", role=USER_ROLE_ADMIN)
    with pytest.raises(HTTPException) as ei:
        create_admin_group(
            body=AdminGroupCreate(email="team@moe-team.com", name="Team"),
            db=db_session,
            current_user=admin,
        )
    assert ei.value.status_code == status.HTTP_400_BAD_REQUEST
