"""Rule-eval message payload and handlers."""

from __future__ import annotations

import json
import logging
from typing import Literal

from hysp_mail.database.connection import get_db_session
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.threads.visibility import legacy_message_filter
from hysp_mail.rules.workflow.engine import evaluate_rules_for_message

logger = logging.getLogger(__name__)


def build_rule_eval_payload(
    *,
    mail_message_id: int,
    kind: Literal["personal", "group"],
    user_id: int | None,
    group_id: int | None,
) -> bytes:
    payload: dict[str, str | None] = {
        "mailMessageId": str(mail_message_id),
        "kind": kind,
        "userId": str(user_id) if user_id is not None else None,
        "groupId": str(group_id) if group_id is not None else None,
    }
    return json.dumps(payload).encode("utf-8")


def handle_rule_eval_body(body: bytes) -> bool:
    """Parse rule-eval job JSON and run evaluate_rules_for_message. True=ack, False=retry."""
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        logger.warning("Invalid JSON in rule-eval message")
        return True

    raw_id = data.get("mailMessageId")
    if raw_id is None:
        logger.warning("Rule-eval message missing mailMessageId")
        return True

    try:
        mail_message_id = int(raw_id)
    except (TypeError, ValueError):
        logger.warning("Invalid mailMessageId in rule-eval message: %s", raw_id)
        return True

    try:
        with get_db_session() as db:
            evaluate_rules_for_message(db, mail_message_id)
    except Exception:
        logger.exception("Rule eval failed for mail_message_id=%s", mail_message_id)
        return False
    return True


def maybe_publish_rule_eval_after_ingest(mail_message_id: int) -> None:
    """After inbound ingest, publish rule-eval if message has an owner."""
    from hysp_mail.processor.rule_eval_publish import publish_rule_eval

    with get_db_session() as db:
        msg = db.query(MailMessage).filter(MailMessage.id == mail_message_id, *legacy_message_filter()).first()
    if msg is None:
        return
    if msg.user_id is not None:
        publish_rule_eval(
            mail_message_id=mail_message_id,
            kind="personal",
            user_id=msg.user_id,
            group_id=None,
        )
    elif msg.group_id is not None:
        publish_rule_eval(
            mail_message_id=mail_message_id,
            kind="group",
            user_id=None,
            group_id=msg.group_id,
        )
