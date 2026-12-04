"""Tests for rule-eval publish (ingestion path does not publish from simulate)."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.database.connection import Base
from hysp_mail.database.models.user import User
from hysp_mail.processor.ingestion import _process_inbound_message
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    yield sess
    sess.close()


def test_simulate_inbound_does_not_publish(db_session):
    u = User(
        id=generate_snowflake_id(),
        email="z@bizs.dev",
        name="Z",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="user",
    )
    db_session.add(u)
    db_session.commit()

    with patch("hysp_mail.processor.rule_eval_publish.publish_rule_eval") as pub:
        result = _process_inbound_message(
            {
                "envelopeTo": "z@bizs.dev",
                "envelopeFrom": "a@b.com",
                "subject": "Hi",
                "messageId": "<t1@test>",
            },
            db_session,
            skip_forward=True,
        )
        assert result.mail_message_id is not None
        pub.assert_not_called()
