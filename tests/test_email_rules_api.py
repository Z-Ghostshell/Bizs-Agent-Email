"""Tests for smart email rules API."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.app import create_app
from hysp_mail.auth.jwt_utils import create_access_token
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.config.limits import DEFAULT_BODY_CONTEXT_CHARS, MAX_MAIL_BODY_CHARS
from hysp_mail.database.connection import Base, get_db
from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.mail_group import GROUP_ROLE_OWNER, MailGroup, MailGroupMember
from hysp_mail.database.models.rule_execution_log import RuleExecutionLog
from hysp_mail.database.models.user import User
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
        name="U",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _auth(user: User) -> dict[str, str]:
    token = create_access_token({"sub": str(user.id)})
    return {"Authorization": f"Bearer {token}"}


def test_create_and_list_personal_rule(client, db_session):
    user = _user(db_session, "u@bizs.dev")
    headers = _auth(user)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "Invoices",
            "prompt": "Vendor payment requests",
            "action": "nop",
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["name"] == "Invoices"
    assert body["action"] == "nop"
    assert body["body_context_chars"] == DEFAULT_BODY_CONTEXT_CHARS

    r2 = client.get("/api/v1/settings/email-rules?scope=personal", headers=headers)
    assert r2.status_code == 200
    assert len(r2.json()) == 1


def test_non_admin_cannot_set_body_context_chars(client, db_session):
    user = _user(db_session, "ctx@bizs.dev")
    headers = _auth(user)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "Long mail",
            "prompt": "important",
            "action": "forward",
            "forward_to": "fengyu05@gmail.com",
            "body_context_chars": 10_000,
        },
    )
    assert r.status_code == 201
    assert r.json()["body_context_chars"] == DEFAULT_BODY_CONTEXT_CHARS


def test_admin_can_set_custom_body_context_chars(client, db_session):
    admin = User(
        id=generate_snowflake_id(),
        email="admin-ctx@bizs.dev",
        name="Admin",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="admin",
    )
    db_session.add(admin)
    db_session.commit()
    headers = _auth(admin)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "Long mail",
            "prompt": "important",
            "action": "nop",
            "body_context_chars": 500_000,
        },
    )
    assert r.status_code == 201
    assert r.json()["body_context_chars"] == 500_000


def test_body_context_chars_rejects_over_max(client, db_session):
    admin = User(
        id=generate_snowflake_id(),
        email="ctx2-admin@bizs.dev",
        name="Admin",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="admin",
    )
    db_session.add(admin)
    db_session.commit()
    headers = _auth(admin)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "Too long",
            "prompt": "test",
            "action": "nop",
            "body_context_chars": MAX_MAIL_BODY_CHARS + 1,
        },
    )
    assert r.status_code == 422


def test_forward_requires_forward_to(client, db_session):
    user = _user(db_session, "u2@bizs.dev")
    headers = _auth(user)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "F",
            "prompt": "test",
            "action": "forward",
        },
    )
    assert r.status_code == 400


def test_sendto_requires_forward_to(client, db_session):
    user = _user(db_session, "u3@bizs.dev")
    headers = _auth(user)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "S",
            "prompt": "test",
            "action": "sendto",
        },
    )
    assert r.status_code == 400


def test_create_sendto_with_prompt(client, db_session):
    user = _user(db_session, "u4@bizs.dev")
    headers = _auth(user)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "Notify",
            "prompt": "from xxx and empty body",
            "action": "sendto",
            "forward_to": "notify@ext.com",
            "sendto_prompt": "Line: Receive, include subject",
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["action"] == "sendto"
    assert body["forward_to"] == "notify@ext.com"
    assert body["sendto_prompt"] == "Line: Receive, include subject"


def test_list_logs_all_and_personal(client, db_session):
    from hysp_mail.database.models.rule_execution_log import RuleExecutionLog

    user = _user(db_session, "loguser@bizs.dev")
    headers = _auth(user)

    log_p = RuleExecutionLog(
        id=generate_snowflake_id(),
        rule_id=None,
        rule_name="P",
        owner_type="personal",
        owner_id=user.id,
        mail_message_id=generate_snowflake_id(),
        matched=True,
        action_executed="nop",
        action_success=True,
        match_trace={
            "attachments_enabled": True,
            "llm_rounds": 2,
            "tool_reads": 1,
            "steps": [{"seq": 1, "type": "tool_call", "round": 1}],
        },
    )
    db_session.add(log_p)
    db_session.commit()

    r = client.get("/api/v1/settings/email-rules/logs?owner_filter=all", headers=headers)
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) >= 1
    traced = next(row for row in rows if row["rule_name"] == "P")
    assert traced["match_trace"]["llm_rounds"] == 2
    assert traced["match_trace"]["tool_reads"] == 1
    step = traced["match_trace"]["steps"][0]
    assert "summary" in step
    assert "blocks" in step
    assert "tool_calls" not in step

    r2 = client.get(
        "/api/v1/settings/email-rules/logs?owner_filter=personal",
        headers=headers,
    )
    assert r2.status_code == 200
    assert all(row["owner_type"] == "personal" for row in r2.json())


def test_reorder_personal_rules_swap(client, db_session):
    user = _user(db_session, "reorder@bizs.dev")
    headers = _auth(user)

    r1 = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "First",
            "prompt": "one",
            "action": "nop",
        },
    )
    r2 = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "Second",
            "prompt": "two",
            "action": "nop",
        },
    )
    assert r1.status_code == 201
    assert r2.status_code == 201
    id1 = r1.json()["id"]
    id2 = r2.json()["id"]

    r = client.put(
        "/api/v1/settings/email-rules/reorder",
        headers=headers,
        json={"scope": "personal", "rule_ids": [id2, id1]},
    )
    assert r.status_code == 200
    names = [row["name"] for row in r.json()]
    assert names == ["Second", "First"]


def test_group_rule_requires_manager(client, db_session):
    owner = _user(db_session, "owner@bizs.dev")
    viewer = _user(db_session, "view@bizs.dev")
    g = MailGroup(
        id=generate_snowflake_id(),
        email="g@bizs.dev",
        name="G",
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
            role="viewer",
        ),
    )
    db_session.commit()

    rule = EmailRule(
        id=generate_snowflake_id(),
        group_id=g.id,
        name="R",
        prompt="p",
        action="nop",
        position=0,
    )
    db_session.add(rule)
    db_session.commit()

    r = client.get(
        f"/api/v1/settings/email-rules?scope=group&group_id={g.id}",
        headers=_auth(viewer),
    )
    assert r.status_code == 403


def test_non_admin_cannot_set_model_overrides(client, db_session):
    user = _user(db_session, "models@bizs.dev")
    headers = _auth(user)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "M",
            "prompt": "test",
            "action": "nop",
            "llm_model": "custom-llm",
            "ocr_model": "custom-ocr",
            "vision_model": "custom-vision",
            "image_classify_model": "custom-classify",
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["llm_model"] is None
    assert body["ocr_model"] is None
    assert body["vision_model"] is None
    assert body["image_classify_model"] is None


def test_admin_can_set_model_overrides(client, db_session):
    admin = User(
        id=generate_snowflake_id(),
        email="admin@bizs.dev",
        name="Admin",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="admin",
    )
    db_session.add(admin)
    db_session.commit()
    headers = _auth(admin)

    r = client.post(
        "/api/v1/settings/email-rules",
        headers=headers,
        json={
            "scope": "personal",
            "name": "Admin rule",
            "prompt": "test",
            "action": "nop",
            "llm_model": "gpt-custom",
            "ocr_model": "ocr-custom",
            "vision_model": "vision-custom",
            "image_classify_model": "classify-custom",
        },
    )
    assert r.status_code == 201
    body = r.json()
    assert body["llm_model"] == "gpt-custom"
    assert body["ocr_model"] == "ocr-custom"
    assert body["vision_model"] == "vision-custom"
    assert body["image_classify_model"] == "classify-custom"


def _admin(sess) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="admin-replay@bizs.dev",
        name="Admin",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="admin",
    )
    sess.add(u)
    sess.commit()
    sess.refresh(u)
    return u


def _replay_fixtures(sess):
    from datetime import UTC, datetime

    from hysp_mail.database.models.email_thread import EmailThread
    from hysp_mail.database.models.mail_message import MailMessage
    from hysp_mail.database.models.rule_execution_log import RuleExecutionLog

    user = _user(sess, "replay-owner@bizs.dev")
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user.id,
        group_id=None,
        subject="Replay",
        participants=["sender@ext.com", user.email],
        message_count=1,
    )
    sess.add(thread)
    sess.flush()
    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user.id,
        group_id=None,
        direction="inbound",
        from_address="sender@ext.com",
        to_address=user.email,
        subject="Replay",
        text_body="invoice please",
        occurred_at=datetime.now(UTC),
    )
    sess.add(inbound)
    sess.flush()
    rule = EmailRule(
        id=generate_snowflake_id(),
        user_id=user.id,
        name="Invoice rule",
        prompt="invoice",
        action="nop",
        position=0,
        is_enabled=True,
    )
    sess.add(rule)
    sess.flush()
    log = RuleExecutionLog(
        id=generate_snowflake_id(),
        rule_id=rule.id,
        rule_name=rule.name,
        owner_type="personal",
        owner_id=user.id,
        mail_message_id=inbound.id,
        matched=False,
        action_executed=None,
        action_success=None,
        action_detail="no match",
    )
    sess.add(log)
    sess.commit()
    return user, inbound, rule, log


@patch("hysp_mail.rules.workflow.engine.evaluate_rule_match")
def test_admin_replay_log_match_dry_run(mock_eval, client, db_session):
    from hysp_mail.rules.models import RuleMatchResult

    _, _, rule, log = _replay_fixtures(db_session)
    admin = _admin(db_session)
    mock_eval.return_value = (
        RuleMatchResult(matches=True, reasoning="found invoice"),
        {"attachments_enabled": False, "llm_rounds": 1, "tool_reads": 0, "steps": []},
    )

    before = db_session.query(RuleExecutionLog).count()

    r = client.post(
        f"/api/v1/settings/email-rules/logs/{log.id}/replay",
        headers=_auth(admin),
        json={},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["dry_run"] is True
    assert body["matched"] is True
    assert body["reasoning"] == "found invoice"
    assert body["rule_id"] == str(rule.id)
    assert body["match_trace"]["llm_rounds"] == 1

    after = db_session.query(RuleExecutionLog).count()
    assert after == before


def test_replay_log_match_forbidden_for_non_admin(client, db_session):
    user, _, _, log = _replay_fixtures(db_session)

    r = client.post(
        f"/api/v1/settings/email-rules/logs/{log.id}/replay",
        headers=_auth(user),
        json={},
    )
    assert r.status_code == 403


def test_replay_log_match_rejects_impersonation(client, db_session):
    from hysp_mail.database.models.account_delegation import AccountDelegation

    grantor, _, _, log = _replay_fixtures(db_session)
    delegate = _user(db_session, "delegate-replay@bizs.dev")
    db_session.add(
        AccountDelegation(
            id=generate_snowflake_id(),
            grantor_user_id=grantor.id,
            delegate_user_id=delegate.id,
        )
    )
    db_session.commit()

    r = client.post(
        f"/api/v1/settings/email-rules/logs/{log.id}/replay",
        headers={
            **_auth(delegate),
            "X-Impersonate-User-Id": str(grantor.id),
        },
        json={},
    )
    assert r.status_code == 403


def test_replay_log_match_rule_deleted(client, db_session):
    user, inbound, _rule, _ = _replay_fixtures(db_session)
    admin = _admin(db_session)
    log = RuleExecutionLog(
        id=generate_snowflake_id(),
        rule_id=None,
        rule_name="gone",
        owner_type="personal",
        owner_id=user.id,
        mail_message_id=inbound.id,
        matched=True,
        action_executed="nop",
        action_success=True,
    )
    db_session.add(log)
    db_session.commit()

    r = client.post(
        f"/api/v1/settings/email-rules/logs/{log.id}/replay",
        headers=_auth(admin),
        json={},
    )
    assert r.status_code == 409
