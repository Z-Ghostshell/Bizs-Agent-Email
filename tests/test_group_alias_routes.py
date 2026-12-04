"""Tests for group alias router (list/create/delete)."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_MANAGER,
    GROUP_ROLE_MEMBER,
    GROUP_ROLE_OWNER,
    GROUP_ROLE_VIEWER,
    MailGroup,
    MailGroupAlias,
    MailGroupMember,
)
from hysp_mail.database.models.user import User
from hysp_mail.routers.group_aliases import CreateGroupAliasRequest, create_group_alias, delete_group_alias, list_group_aliases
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


def test_list_aliases_viewer_ok(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    viewer = _user(db_session, "viewer@bizs.dev")
    g = _group_with_members(db_session, owner, viewer, GROUP_ROLE_OWNER, GROUP_ROLE_VIEWER)
    out = list_group_aliases(group_id=str(g.id), db=db_session, user=viewer)
    assert out == []


def test_create_alias_manager_ok(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    mgr = _user(db_session, "mgr@bizs.dev")
    g = _group_with_members(db_session, owner, mgr, GROUP_ROLE_MANAGER, GROUP_ROLE_MANAGER)
    body = CreateGroupAliasRequest(email="alias1@bizs.dev")
    out = create_group_alias(group_id=str(g.id), body=body, db=db_session, user=mgr)
    assert out.email == "alias1@bizs.dev"


def test_create_alias_member_forbidden(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    mem = _user(db_session, "mem@bizs.dev")
    g = _group_with_members(db_session, owner, mem, GROUP_ROLE_MANAGER, GROUP_ROLE_MEMBER)
    body = CreateGroupAliasRequest(email="alias1@bizs.dev")
    with pytest.raises(HTTPException) as ei:
        create_group_alias(group_id=str(g.id), body=body, db=db_session, user=mem)
    assert ei.value.status_code == 403


def test_delete_alias_owner_ok(db_session):
    owner = _user(db_session, "owner@bizs.dev")
    mem = _user(db_session, "mem@bizs.dev")
    g = _group_with_members(db_session, owner, mem, GROUP_ROLE_OWNER, GROUP_ROLE_MEMBER)

    body = CreateGroupAliasRequest(email="gone@bizs.dev")
    created = create_group_alias(group_id=str(g.id), body=body, db=db_session, user=owner)
    aid = created.id
    delete_group_alias(group_id=str(g.id), alias_id=aid, db=db_session, user=owner)
    assert db_session.query(MailGroupAlias).filter(MailGroupAlias.id == int(aid)).first() is None
