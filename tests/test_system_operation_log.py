"""Tests for system outbound operation log recorder."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.database.connection import Base
from hysp_mail.database.models.system_outbound_operation_log import (
    OPERATION_AUTO_FORWARD,
    OPERATION_VERIFICATION,
    TRIGGER_SET_FORWARDING,
    SystemOutboundOperationLog,
)
from hysp_mail.features.mailing.archive import StoredOutboundEml
from hysp_mail.features.mailing.send import DeliverAndArchiveResult, OutboundEmail
from hysp_mail.features.maintenance.system_log import (
    SystemOutboundContext,
    deliver_system_outbound,
    record_system_outbound_log,
)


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


def _ctx(**kwargs) -> SystemOutboundContext:
    defaults = {
        "operation": OPERATION_VERIFICATION,
        "trigger": TRIGGER_SET_FORWARDING,
        "user_id": 1001,
        "user_email": "alice@bizs.dev",
        "destination_email": "bob@gmail.com",
    }
    defaults.update(kwargs)
    return SystemOutboundContext(**defaults)


def _delivered(*, with_storage: bool = True) -> DeliverAndArchiveResult:
    storage = None
    if with_storage:
        storage = StoredOutboundEml(bucket="b", object_key="outbound/_system/x.eml", raw_size=10)
    send = MagicMock(message_id="<m@test>", resend_id="r1")
    return DeliverAndArchiveResult(send=send, storage=storage, occurred_at=datetime.now(UTC))


def test_record_system_outbound_log_success(db_session):
    row = record_system_outbound_log(db_session, ctx=_ctx(), delivered=_delivered(), error=None)
    db_session.commit()
    saved = db_session.query(SystemOutboundOperationLog).filter(SystemOutboundOperationLog.id == row.id).one()
    assert saved.send_success is True
    assert saved.storage_success is True
    assert saved.r2_object_key == "outbound/_system/x.eml"


def test_record_system_outbound_log_send_failed(db_session):
    record_system_outbound_log(
        db_session,
        ctx=_ctx(),
        delivered=None,
        error=RuntimeError("resend down"),
    )
    db_session.commit()
    saved = db_session.query(SystemOutboundOperationLog).one()
    assert saved.send_success is False
    assert saved.storage_success is False
    assert "resend down" in (saved.error_detail or "")


def test_record_system_outbound_log_storage_missing(db_session):
    record_system_outbound_log(db_session, ctx=_ctx(), delivered=_delivered(with_storage=False), error=None)
    db_session.commit()
    saved = db_session.query(SystemOutboundOperationLog).one()
    assert saved.send_success is True
    assert saved.storage_success is False


@patch("hysp_mail.features.maintenance.system_log.deliver_and_archive")
def test_deliver_system_outbound_records_on_success(mock_deliver, db_session):
    mock_deliver.return_value = _delivered()
    deliver_system_outbound(
        db_session,
        OutboundEmail(from_addr="noreply@bizs.dev", to="bob@gmail.com", subject="Hi", text="x"),
        archive_kind="verification",
        ctx=_ctx(),
        system_domain="bizs.dev",
    )
    db_session.commit()
    row = db_session.query(SystemOutboundOperationLog).one()
    assert row.operation == OPERATION_VERIFICATION
    assert row.send_success is True


@patch("hysp_mail.features.maintenance.system_log.deliver_and_archive")
def test_deliver_system_outbound_records_on_failure(mock_deliver, db_session):
    mock_deliver.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError, match="boom"):
        deliver_system_outbound(
            db_session,
            OutboundEmail(from_addr="noreply@bizs.dev", to="bob@gmail.com", subject="Hi", text="x"),
            archive_kind="auto-forward",
            ctx=_ctx(operation=OPERATION_AUTO_FORWARD, trigger="inbound_personal"),
            system_domain="bizs.dev",
        )
    db_session.commit()
    row = db_session.query(SystemOutboundOperationLog).one()
    assert row.operation == OPERATION_AUTO_FORWARD
    assert row.send_success is False
