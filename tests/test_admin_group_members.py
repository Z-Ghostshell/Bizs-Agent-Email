"""Tests for admin group member routes (site admin, no group membership required)."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_MEMBER,
    GROUP_ROLE_OWNER,
    MailGroup,
    MailGroupMember,
)
from hysp_mail.database.models.user import USER_ROLE_ADMIN, USER_ROLE_USER, User
from hysp_mail.routers.admin import (
    admin_add_group_member,
    admin_list_group_members,
    admin_remove_group_member,
)
from hysp_mail.routers.groups import MemberAdd, list_members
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


def _group_with_members(sess, owner: User, member: User, owner_role: str, member_role: str) -> MailGroup:
    g = MailGroup(
        id=generate_snowflake_id(),
        email="team@bizs.dev",
        name="Team",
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
            role=owner_role,
        ),
    )
    sess.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=member.id,
            role=member_role,
        ),
    )
    sess.commit()
    sess.refresh(g)
    return g


def test_admin_list_members_not_in_group_ok(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    member = _user(db_session, "member@bizs.dev")
    admin = _user(db_session, "admin@bizs.dev", role=USER_ROLE_ADMIN)
    g = _group_with_members(db_session, owner, member, GROUP_ROLE_OWNER, GROUP_ROLE_MEMBER)
    out = admin_list_group_members(group_id=str(g.id), db=db_session, current_user=admin)
    assert len(out) == 2
    emails = {m.email for m in out}
    assert emails == {owner.email, member.email}


def test_non_admin_forbidden(db_session):
    owner = _user(db_session, "owner2@bizs.dev")
    member = _user(db_session, "member2@bizs.dev")
    regular = _user(db_session, "regular@bizs.dev", role=USER_ROLE_USER)
    g = _group_with_members(db_session, owner, member, GROUP_ROLE_OWNER, GROUP_ROLE_MEMBER)
    with pytest.raises(HTTPException) as ei:
        admin_list_group_members(group_id=str(g.id), db=db_session, current_user=regular)
    assert ei.value.status_code == 403


def test_admin_add_member_not_in_group(db_session):
    owner = _user(db_session, "owner3@bizs.dev")
    mem = _user(db_session, "mem3@bizs.dev")
    admin = _user(db_session, "admin3@bizs.dev", role=USER_ROLE_ADMIN)
    new_user = _user(db_session, "newbie@bizs.dev")
    g = _group_with_members(db_session, owner, mem, GROUP_ROLE_OWNER, GROUP_ROLE_MEMBER)
    body = MemberAdd(email=new_user.email, role=GROUP_ROLE_MEMBER)
    out = admin_add_group_member(group_id=str(g.id), body=body, db=db_session, current_user=admin)
    assert out.email == new_user.email
    assert out.role == GROUP_ROLE_MEMBER
    listed = admin_list_group_members(group_id=str(g.id), db=db_session, current_user=admin)
    assert len(listed) == 3


def test_list_members_non_member_forbidden(db_session):
    owner = _user(db_session, "owner4@bizs.dev")
    member = _user(db_session, "member4@bizs.dev")
    outsider = _user(db_session, "outsider@bizs.dev")
    g = _group_with_members(db_session, owner, member, GROUP_ROLE_OWNER, GROUP_ROLE_MEMBER)
    with pytest.raises(HTTPException) as ei:
        list_members(group_id=str(g.id), db=db_session, user=outsider)
    assert ei.value.status_code == 403


def test_admin_cannot_remove_owner(db_session):
    owner = _user(db_session, "owner5@bizs.dev")
    member = _user(db_session, "member5@bizs.dev")
    admin = _user(db_session, "admin5@bizs.dev", role=USER_ROLE_ADMIN)
    g = _group_with_members(db_session, owner, member, GROUP_ROLE_OWNER, GROUP_ROLE_MEMBER)
    with pytest.raises(HTTPException) as ei:
        admin_remove_group_member(
            group_id=str(g.id),
            target_user_id=str(owner.id),
            db=db_session,
            current_user=admin,
        )
    assert ei.value.status_code == 403
