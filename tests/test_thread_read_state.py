"""Unread counts, thread unread flag, and mark-read / mark-unread."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.jwt_utils import create_access_token
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_OWNER,
    GROUP_ROLE_VIEWER,
    MailGroup,
    MailGroupMember,
)
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    sess = Session()
    yield sess
    sess.close()


@pytest.fixture
def client(db_session):
    app = create_app()

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _user(sess, email: str) -> User:
    u = User(
        id=generate_snowflake_id(),
        email=email,
        name=email.split("@")[0],
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _mailbox_for_alias(sess, user: User, address: str):
    alias = UserEmailAlias(id=generate_snowflake_id(), user_id=user.id, email=address)
    sess.add(alias)
    sess.flush()
    return get_or_create_mailbox_for_user(sess, address, user.id)


def _auth(user: User, *, impersonate_id: int | None = None) -> dict[str, str]:
    token = create_access_token({"sub": str(user.id)})
    headers = {"Authorization": f"Bearer {token}"}
    if impersonate_id is not None:
        headers["X-Impersonate-User-Id"] = str(impersonate_id)
    return headers


def _personal_thread(sess, user: User, mailbox_id: int, subject: str = "S") -> EmailThread:
    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        mailbox_id=mailbox_id,
        subject=subject,
        participants=[],
        message_count=1,
    )
    sess.add(t)
    sess.flush()
    return t


def _inbound(
    sess,
    *,
    thread: EmailThread,
    user_id: int | None,
    mailbox_id: int | None = None,
    group_id: int | None = None,
    inbox_status: str = "unread",
    to_address: str = "to@bizs.dev",
) -> MailMessage:
    m = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user_id,
        mailbox_id=mailbox_id if mailbox_id is not None else thread.mailbox_id,
        group_id=group_id,
        direction="inbound",
        from_address="ext@example.com",
        to_address=to_address,
        subject=thread.subject,
        text_body="hi",
        inbox_status=inbox_status,
        occurred_at=datetime.now(UTC),
    )
    sess.add(m)
    sess.flush()
    return m


def _outbound(sess, *, thread: EmailThread, user: User, mailbox_id: int) -> MailMessage:
    m = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        mailbox_id=mailbox_id,
        direction="outbound",
        from_address=user.email,
        to_address="ext@example.com",
        subject=thread.subject,
        text_body="out",
        occurred_at=datetime.now(UTC),
    )
    sess.add(m)
    sess.flush()
    return m


def test_outbound_default_unread_is_not_counted(client, db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb = get_or_create_mailbox_for_user(db_session, u.email, u.id)
    db_session.commit()
    t = _personal_thread(db_session, u, mb.id)
    _outbound(db_session, thread=t, user=u, mailbox_id=mb.id)
    db_session.commit()

    r = client.get("/api/v1/inbox/unread-counts", headers=_auth(u))
    assert r.status_code == 200
    body = r.json()
    assert body["inbox_total"] == 0
    assert body["by_mailbox"] == []

    threads = client.get("/api/v1/threads", headers=_auth(u)).json()
    assert threads[0]["unread"] is False


def test_personal_counts_split_by_mailbox(client, db_session):
    u = _user(db_session, "alice@bizs.dev")
    mb_primary = get_or_create_mailbox_for_user(db_session, u.email, u.id)
    mb_alias = _mailbox_for_alias(db_session, u, "alias@bizs.dev")
    db_session.commit()

    t1 = _personal_thread(db_session, u, mb_primary.id, "P")
    t2 = _personal_thread(db_session, u, mb_alias.id, "A")
    _inbound(db_session, thread=t1, user_id=u.id, mailbox_id=mb_primary.id, to_address=u.email)
    _inbound(db_session, thread=t2, user_id=u.id, mailbox_id=mb_alias.id, to_address="alias@bizs.dev")
    _inbound(db_session, thread=t2, user_id=u.id, mailbox_id=mb_alias.id, to_address="alias@bizs.dev")
    db_session.commit()

    r = client.get("/api/v1/inbox/unread-counts", headers=_auth(u))
    assert r.status_code == 200
    body = r.json()
    assert body["inbox_total"] == 3
    by_addr = {row["address"]: row["count"] for row in body["by_mailbox"]}
    assert by_addr["alice@bizs.dev"] == 1
    assert by_addr["alias@bizs.dev"] == 2

    threads = {row["subject"]: row for row in client.get("/api/v1/threads", headers=_auth(u)).json()}
    assert threads["P"]["unread"] is True
    assert threads["A"]["unread"] is True


def test_group_unread_is_shared_across_members(client, db_session):
    owner = _user(db_session, "owner@bizs.dev")
    member = _user(db_session, "mem@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="team@bizs.dev",
        name="Team",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    db_session.add(g)
    db_session.flush()
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=owner.id,
            role=GROUP_ROLE_OWNER,
        ),
    )
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=member.id,
            role=GROUP_ROLE_VIEWER,
        ),
    )
    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="G",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.flush()
    _inbound(db_session, thread=t, user_id=None, mailbox_id=None, group_id=g.id, to_address=g.email)
    db_session.commit()

    for who in (owner, member):
        counts = client.get("/api/v1/inbox/unread-counts", headers=_auth(who)).json()
        assert counts["inbox_total"] == 0
        assert counts["groups"] == [{"group_id": str(g.id), "unread_count": 1}]

    mark = client.post(
        f"/api/v1/groups/{g.id}/threads/{t.id}/read-state",
        headers=_auth(member),
        json={"unread": False},
    )
    assert mark.status_code == 204

    for who in (owner, member):
        counts = client.get("/api/v1/inbox/unread-counts", headers=_auth(who)).json()
        assert counts["groups"] == [{"group_id": str(g.id), "unread_count": 0}]
        listed = client.get(f"/api/v1/groups/{g.id}/threads", headers=_auth(who)).json()
        assert listed[0]["unread"] is False


def test_viewer_can_mark_unread_non_member_forbidden(client, db_session):
    owner = _user(db_session, "owner2@bizs.dev")
    viewer = _user(db_session, "view@bizs.dev")
    outsider = _user(db_session, "out@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="ops@bizs.dev",
        name="Ops",
        description=None,
        owner_id=owner.id,
        is_active=True,
    )
    db_session.add(g)
    db_session.flush()
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=owner.id,
            role=GROUP_ROLE_OWNER,
        ),
    )
    db_session.add(
        MailGroupMember(
            id=generate_snowflake_id(),
            group_id=g.id,
            user_id=viewer.id,
            role=GROUP_ROLE_VIEWER,
        ),
    )
    t = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=g.id,
        mailbox_id=None,
        subject="V",
        participants=[],
        message_count=1,
    )
    db_session.add(t)
    db_session.flush()
    msg = _inbound(
        db_session,
        thread=t,
        user_id=None,
        mailbox_id=None,
        group_id=g.id,
        inbox_status="read",
        to_address=g.email,
    )
    db_session.commit()

    forbidden = client.post(
        f"/api/v1/groups/{g.id}/threads/{t.id}/read-state",
        headers=_auth(outsider),
        json={"unread": True},
    )
    assert forbidden.status_code == 403

    ok = client.post(
        f"/api/v1/groups/{g.id}/threads/{t.id}/read-state",
        headers=_auth(viewer),
        json={"unread": True},
    )
    assert ok.status_code == 204
    db_session.refresh(msg)
    assert msg.inbox_status == "unread"


def test_mark_read_leaves_replied_mark_unread_skips_archived(client, db_session):
    u = _user(db_session, "alice3@bizs.dev")
    mb = get_or_create_mailbox_for_user(db_session, u.email, u.id)
    db_session.commit()
    t = _personal_thread(db_session, u, mb.id)
    unread = _inbound(db_session, thread=t, user_id=u.id, inbox_status="unread")
    replied = _inbound(db_session, thread=t, user_id=u.id, inbox_status="replied")
    archived = _inbound(db_session, thread=t, user_id=u.id, inbox_status="archived")
    db_session.commit()

    r = client.post(
        f"/api/v1/threads/{t.id}/read-state",
        headers=_auth(u),
        json={"unread": False},
    )
    assert r.status_code == 204
    db_session.refresh(unread)
    db_session.refresh(replied)
    db_session.refresh(archived)
    assert unread.inbox_status == "read"
    assert unread.read_at is not None
    assert replied.inbox_status == "replied"
    assert archived.inbox_status == "archived"

    r2 = client.post(
        f"/api/v1/threads/{t.id}/read-state",
        headers=_auth(u),
        json={"unread": True},
    )
    assert r2.status_code == 204
    db_session.refresh(unread)
    db_session.refresh(replied)
    db_session.refresh(archived)
    assert unread.inbox_status == "unread"
    assert unread.read_at is None
    assert replied.inbox_status == "unread"
    assert archived.inbox_status == "archived"


def test_impersonation_targets_unread_is_grantor_personal(client, db_session):
    alice = _user(db_session, "alice4@bizs.dev")
    bob = _user(db_session, "bob4@bizs.dev")
    db_session.add(
        AccountDelegation(
            id=generate_snowflake_id(),
            grantor_user_id=alice.id,
            delegate_user_id=bob.id,
        ),
    )
    mb_alice = get_or_create_mailbox_for_user(db_session, alice.email, alice.id)
    mb_bob = get_or_create_mailbox_for_user(db_session, bob.email, bob.id)
    db_session.commit()
    t_alice = _personal_thread(db_session, alice, mb_alice.id)
    t_bob = _personal_thread(db_session, bob, mb_bob.id)
    _inbound(db_session, thread=t_alice, user_id=alice.id)
    _inbound(db_session, thread=t_alice, user_id=alice.id)
    _inbound(db_session, thread=t_bob, user_id=bob.id)
    db_session.commit()

    targets = client.get("/api/v1/auth/impersonation-targets", headers=_auth(bob)).json()
    assert len(targets) == 1
    assert targets[0]["email"] == alice.email
    assert targets[0]["unread_count"] == 2

    as_bob = client.get("/api/v1/inbox/unread-counts", headers=_auth(bob)).json()
    assert as_bob["inbox_total"] == 1

    as_alice = client.get(
        "/api/v1/inbox/unread-counts",
        headers=_auth(bob, impersonate_id=alice.id),
    ).json()
    assert as_alice["inbox_total"] == 2
