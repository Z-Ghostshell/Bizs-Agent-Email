"""Legacy mail endpoints and helpers must not read or mutate managed epoch content."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.api_key import create_user_api_key
from hysp_mail.auth.jwt_utils import create_access_token
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import GROUP_ROLE_OWNER, MailGroup, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.rule_execution_log import RuleExecutionLog
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.ext_inbox.service import send_reply, update_inbound_status
from hysp_mail.features.mailing.reply import send_personal_rule_forward, send_personal_thread_reply
from hysp_mail.features.maintenance.jobs.orphans import prune_orphan_personal_threads
from hysp_mail.features.threads.attachments import fetch_message_attachment, fetch_message_inline_image
from hysp_mail.features.threads.delete import delete_thread_messages_and_row
from hysp_mail.features.threads.preview import latest_preview_by_thread_id
from hysp_mail.features.threads.read_state import set_thread_unread, unread_thread_ids
from hysp_mail.features.threads.visibility import assert_legacy_message, assert_legacy_thread
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def mail_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    user = User(id=generate_snowflake_id(), email="legacy@bizs.dev", name="Legacy", is_active=True, role="admin")
    session.add(user)
    session.flush()
    mailbox = get_or_create_mailbox_for_user(session, user.email, user.id)
    legacy_thread = EmailThread(id=generate_snowflake_id(), user_id=user.id, mailbox_id=mailbox.id, subject="legacy", participants=[])
    managed_thread = EmailThread(
        id=generate_snowflake_id(),
        is_managed=True,
        managed_resource_id=generate_snowflake_id(),
        managed_epoch_id=generate_snowflake_id(),
        subject="private epoch",
        participants=[],
    )
    session.add_all((legacy_thread, managed_thread))
    session.flush()
    legacy_msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=legacy_thread.id,
        user_id=user.id,
        mailbox_id=mailbox.id,
        direction="inbound",
        from_address="sender@example.com",
        to_address=user.email,
        subject="legacy",
        text_body="public message",
        occurred_at=datetime.now(UTC),
    )
    managed_msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=managed_thread.id,
        is_managed=True,
        managed_resource_id=managed_thread.managed_resource_id,
        managed_epoch_id=managed_thread.managed_epoch_id,
        managed_receipt_id=generate_snowflake_id(),
        direction="inbound",
        from_address="sender@example.com",
        to_address="private@bizs.app",
        subject="private epoch",
        text_body="managed secret",
        r2_bucket="managed-bucket",
        r2_object_key="managed/key.eml",
        occurred_at=datetime.now(UTC),
    )
    session.add_all((legacy_msg, managed_msg))
    session.commit()
    yield session, user, legacy_thread, legacy_msg, managed_thread, managed_msg
    session.close()
    engine.dispose()


@pytest.fixture
def client(mail_db):
    db = mail_db[0]
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _jwt(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user.id)})}"}


def _key(db, user: User) -> dict[str, str]:
    plaintext = create_user_api_key(db, user.id)
    db.commit()
    return {"X-API-Key": plaintext}


def test_legacy_jwt_and_bk_routes_conceal_managed_content(client, mail_db):
    db, user, legacy_thread, legacy_msg, managed_thread, managed_msg = mail_db
    jwt, bk = _jwt(user), _key(db, user)
    with (
        patch("hysp_mail.features.threads.attachments.fetch_eml") as fetch_eml,
        patch("hysp_mail.features.ext_inbox.service.fetch_eml") as ext_fetch_eml,
        patch("hysp_mail.routers.mail.deliver_and_archive") as send,
    ):
        assert [row["subject"] for row in client.get("/api/v1/threads", headers=jwt).json()] == ["legacy"]
        assert client.get(f"/api/v1/threads/{managed_thread.id}/messages", headers=jwt).status_code == 404
        assert client.get(f"/api/v1/threads/{managed_thread.id}/messages/{managed_msg.id}/attachments/0", headers=jwt).status_code == 404
        assert client.get(f"/api/v1/threads/{managed_thread.id}/messages/{managed_msg.id}/inline/cid", headers=jwt).status_code == 404
        assert client.post(f"/api/v1/threads/{managed_thread.id}/read-state", json={"unread": False}, headers=jwt).status_code == 404
        assert client.post(f"/api/v1/threads/{managed_thread.id}/reply", json={"text": "no"}, headers=jwt).status_code == 404
        assert client.delete(f"/api/v1/threads/{managed_thread.id}", headers=jwt).status_code == 404
        assert [row["id"] for row in client.get("/api/v1/ext/inbox/threads", headers=bk).json()["threads"]] == [str(legacy_thread.id)]
        assert client.get(f"/api/v1/ext/inbox/threads/{managed_thread.id}", headers=bk).status_code == 404
        assert client.get("/api/v1/ext/inbox/", headers=bk).json()["emails"][0]["id"] == str(legacy_msg.id)
        assert client.get(f"/api/v1/ext/inbox/{managed_msg.id}", headers=bk).status_code == 404
        assert client.get(f"/api/v1/ext/inbox/{managed_msg.id}/attachments/0", headers=bk).status_code == 404
        assert client.patch(f"/api/v1/ext/inbox/{managed_msg.id}", json={"status": "read"}, headers=bk).status_code == 404
        assert client.post(f"/api/v1/ext/inbox/{managed_msg.id}/reply", json={"text_body": "no"}, headers=bk).status_code == 404
        fetch_eml.assert_not_called()
        ext_fetch_eml.assert_not_called()
        send.assert_not_called()
    assert db.get(EmailThread, managed_thread.id) is not None
    assert db.get(MailMessage, managed_msg.id).inbox_status == "unread"


def test_delegation_does_not_expose_managed_threads(client, mail_db):
    db, user, legacy_thread, _, managed_thread, _ = mail_db
    delegate = User(id=generate_snowflake_id(), email="delegate@bizs.dev", name="Delegate", is_active=True)
    db.add(delegate)
    db.flush()
    db.add(AccountDelegation(id=generate_snowflake_id(), grantor_user_id=user.id, delegate_user_id=delegate.id))
    db.commit()

    headers = {**_jwt(delegate), "X-Impersonate-User-Id": str(user.id)}
    assert [row["id"] for row in client.get("/api/v1/threads", headers=headers).json()] == [str(legacy_thread.id)]
    assert client.get(f"/api/v1/threads/{managed_thread.id}/messages", headers=headers).status_code == 404
    assert client.post(f"/api/v1/threads/{managed_thread.id}/reply", json={"text": "no"}, headers=headers).status_code == 404


def test_group_routes_conceal_managed_thread_and_message(client, mail_db):
    db, user, _, _, managed_thread, managed_msg = mail_db
    group = MailGroup(id=generate_snowflake_id(), email="team@bizs.dev", name="Team", owner_id=user.id, is_active=True)
    db.add(group)
    db.flush()
    db.add(MailGroupMember(id=generate_snowflake_id(), group_id=group.id, user_id=user.id, role=GROUP_ROLE_OWNER))
    db.commit()
    headers = _jwt(user)
    base = f"/api/v1/groups/{group.id}/threads"

    with patch("hysp_mail.features.threads.attachments.fetch_eml") as fetch, patch("hysp_mail.routers.groups.deliver_and_archive") as send:
        assert client.get(base, headers=headers).json() == []
        assert client.get(f"{base}/{managed_thread.id}/messages", headers=headers).status_code == 404
        assert client.get(f"{base}/{managed_thread.id}/messages/{managed_msg.id}/attachments/0", headers=headers).status_code == 404
        assert client.get(f"{base}/{managed_thread.id}/messages/{managed_msg.id}/inline/cid", headers=headers).status_code == 404
        assert client.post(f"{base}/{managed_thread.id}/read-state", json={"unread": False}, headers=headers).status_code == 404
        assert client.post(f"{base}/{managed_thread.id}/reply", json={"text": "no"}, headers=headers).status_code == 404
        assert client.delete(f"{base}/{managed_thread.id}", headers=headers).status_code == 404
        fetch.assert_not_called()
        send.assert_not_called()
    assert db.get(EmailThread, managed_thread.id) is not None
    assert db.get(MailMessage, managed_msg.id) is not None


def test_rule_replay_admin_and_log_list_conceal_managed_content(client, mail_db):
    db, user, _, _, managed_thread, managed_msg = mail_db
    rule = EmailRule(id=generate_snowflake_id(), user_id=user.id, name="Legacy rule", prompt="test", action="nop")
    db.add(rule)
    db.flush()
    log = RuleExecutionLog(
        id=generate_snowflake_id(),
        rule_id=rule.id,
        rule_name=rule.name,
        owner_type="personal",
        owner_id=user.id,
        mail_message_id=managed_msg.id,
        matched=False,
    )
    db.add(log)
    db.commit()

    with patch("hysp_mail.routers.email_rules.replay_rule_match_dry_run") as replay:
        response = client.get("/api/v1/settings/email-rules/logs?owner_filter=personal", headers=_jwt(user))
        assert response.status_code == 200
        assert response.json() == []
        assert client.post(f"/api/v1/settings/email-rules/logs/{log.id}/replay", headers=_jwt(user)).status_code == 404
        replay.assert_not_called()
    assert db.get(EmailThread, managed_thread.id) is not None


def test_legacy_bulk_helpers_never_include_managed_rows(mail_db):
    db, user, legacy_thread, legacy_msg, managed_thread, managed_msg = mail_db
    ids = [legacy_thread.id, managed_thread.id]
    assert latest_preview_by_thread_id(db, ids) == {legacy_thread.id: "public message"}
    assert unread_thread_ids(db, ids) == {legacy_thread.id}
    set_thread_unread(db, managed_thread.id, unread=False)
    db.flush()
    assert managed_msg.inbox_status == "unread"
    with pytest.raises(HTTPException) as exc:
        delete_thread_messages_and_row(db, managed_thread.id, source="user_thread", deleted_by_user_id=user.id)
    assert exc.value.status_code == 404
    assert db.get(MailMessage, managed_msg.id) is not None

    report = prune_orphan_personal_threads(db, dry_run=False)
    assert str(managed_thread.id) not in report["sample_thread_ids"]
    assert db.get(EmailThread, managed_thread.id) is not None
    assert db.get(MailMessage, managed_msg.id) is not None


def test_legacy_helpers_refuse_managed_objects_before_fetch_or_send(mail_db):
    db, user, legacy_thread, legacy_msg, managed_thread, managed_msg = mail_db
    with (
        patch("hysp_mail.features.threads.attachments.fetch_eml") as fetch,
        patch("hysp_mail.features.ext_inbox.service.deliver_and_archive") as ext_send,
        patch("hysp_mail.features.mailing.reply.deliver_and_archive") as rule_send,
    ):
        for call in (
            lambda: fetch_message_attachment(managed_msg, 0),
            lambda: fetch_message_inline_image(managed_msg, "cid"),
            lambda: update_inbound_status(db, managed_msg, "read"),
            lambda: send_reply(db, user, managed_msg, "no", None, "agent:test"),
            lambda: send_personal_thread_reply(db, user=user, thread=managed_thread, prior_desc=[managed_msg], text="no"),
            lambda: send_personal_rule_forward(
                db, user=user, thread=legacy_thread, prior_desc=[legacy_msg], inbound=managed_msg, forward_to="other@example.com", rule_name="no"
            ),
        ):
            with pytest.raises(HTTPException) as exc:
                call()
            assert exc.value.status_code == 404
        fetch.assert_not_called()
        ext_send.assert_not_called()
        rule_send.assert_not_called()
    assert db.get(MailMessage, managed_msg.id).inbox_status == "unread"


def test_inconsistent_markers_fail_closed_even_with_legacy_identity():
    thread = EmailThread(id=1, is_managed=False, managed_resource_id=2, managed_epoch_id=3)
    message = MailMessage(id=4, is_managed=False, managed_resource_id=None, managed_epoch_id=None, managed_receipt_id=5)
    with pytest.raises(HTTPException) as exc:
        assert_legacy_thread(thread)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        assert_legacy_message(message)
    assert exc.value.status_code == 404
