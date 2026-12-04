"""Tests for forwarding verification outbound archive."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.system_outbound_operation_log import (
    OPERATION_VERIFICATION,
    TRIGGER_SET_FORWARDING,
    SystemOutboundOperationLog,
)
from hysp_mail.database.models.user import User
from hysp_mail.routers.forwarding import _send_verification_email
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


def _user(sess) -> User:
    u = User(
        id=generate_snowflake_id(),
        email="alice@bizs.dev",
        name="Alice",
        hashed_password=get_password_hash("x"),
        is_active=True,
    )
    sess.add(u)
    sess.commit()
    return u


def test_verification_email_uses_system_archive(db_session):
    user = _user(db_session)
    with patch("hysp_mail.routers.forwarding.deliver_system_outbound") as ds:
        ds.return_value = MagicMock()
        _send_verification_email(
            db_session,
            from_addr="noreply@bizs.dev",
            to_addr="user@ext.com",
            code="123456",
            user=user,
            domain="bizs.dev",
            trigger=TRIGGER_SET_FORWARDING,
        )
    ds.assert_called_once()
    assert ds.call_args.kwargs["archive_kind"] == "verification"
    assert ds.call_args.kwargs["system_domain"] == "bizs.dev"
    email = ds.call_args.args[1]
    assert email.to == "user@ext.com"
    assert "123456" in email.subject
    ctx = ds.call_args.kwargs["ctx"]
    assert ctx.operation == OPERATION_VERIFICATION
    assert ctx.trigger == TRIGGER_SET_FORWARDING


@patch("hysp_mail.routers.forwarding.deliver_system_outbound")
def test_verification_email_writes_log(mock_deliver, db_session):
    user = _user(db_session)
    mock_deliver.side_effect = lambda db, email, **kwargs: __import__(
        "hysp_mail.features.maintenance.system_log", fromlist=["record_system_outbound_log"]
    ).record_system_outbound_log(
        db,
        ctx=kwargs["ctx"],
        delivered=MagicMock(
            send=MagicMock(message_id="<x>", resend_id="r"),
            storage=MagicMock(bucket="b", object_key="k"),
        ),
        error=None,
    )
    _send_verification_email(
        db_session,
        from_addr="noreply@bizs.dev",
        to_addr="user@ext.com",
        code="123456",
        user=user,
        domain="bizs.dev",
        trigger=TRIGGER_SET_FORWARDING,
    )
    db_session.commit()
    row = db_session.query(SystemOutboundOperationLog).one()
    assert row.user_email == "alice@bizs.dev"
    assert row.destination_email == "user@ext.com"
