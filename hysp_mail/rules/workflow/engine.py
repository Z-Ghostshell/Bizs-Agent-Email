"""Workflow: evaluate ordered rules for a message, execute actions, write logs."""

from __future__ import annotations

import logging
import time
from typing import Any, Literal

from pydantic import BaseModel
from sqlalchemy.orm import Session

from hysp_mail.config.settings import get_settings
from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import MailGroup
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.rule_execution_log import RuleExecutionLog
from hysp_mail.database.models.user import User
from hysp_mail.features.mailing.reply import (
    send_group_rule_forward,
    send_group_rule_sendto,
    send_group_thread_reply,
    send_personal_rule_forward,
    send_personal_rule_sendto,
    send_personal_thread_reply,
)
from hysp_mail.features.threads.visibility import assert_legacy_message, assert_legacy_thread, legacy_message_filter, legacy_thread_filter
from hysp_mail.protocol.sanitize import sanitize_email_html
from hysp_mail.rules.agent.loop import evaluate_rule_match
from hysp_mail.rules.context.body import build_rule_body_context
from hysp_mail.rules.context.manifest import build_readable_assets
from hysp_mail.rules.defaults import (
    resolve_rule_image_classify_model,
    resolve_rule_llm_model,
    resolve_rule_ocr_model,
    resolve_rule_vision_model,
)
from hysp_mail.rules.models import RuleMatchResult
from hysp_mail.rules.observability.trace import format_match_action_detail
from hysp_mail.utils.snowflake import generate_snowflake_id

logger = logging.getLogger(__name__)

_LLM_RAW_MAX = 10_000


def _truncate_llm_raw(raw: str) -> str:
    if len(raw) <= _LLM_RAW_MAX:
        return raw
    return raw[:_LLM_RAW_MAX] + "…[truncated]"


def truncate_llm_raw(raw: str) -> str:
    """Public alias for router replay responses."""
    return _truncate_llm_raw(raw)


def _email_body_for_llm(msg: MailMessage) -> str:
    text = (msg.text_body or "").strip()
    if text:
        return text
    html = msg.html_body
    if html:
        return sanitize_email_html(html.strip())
    return ""


def _truncate_body_for_rule(body: str, limit: int) -> str:
    if len(body) <= limit:
        return body
    return body[:limit] + "\n[body truncated]"


def _resolve_sendto_subject(sendto_subject: str | None, inbound: MailMessage) -> str:
    if sendto_subject and sendto_subject.strip():
        return sendto_subject.strip()
    return (inbound.subject or "").strip() or "(no subject)"


def _has_successful_action(db: Session, mail_message_id: int, rule_id: int) -> bool:
    row = (
        db.query(RuleExecutionLog.id)
        .filter(
            RuleExecutionLog.mail_message_id == mail_message_id,
            RuleExecutionLog.rule_id == rule_id,
            RuleExecutionLog.action_success.is_(True),
        )
        .first()
    )
    return row is not None


def _write_log(
    db: Session,
    *,
    rule: EmailRule,
    owner_type: Literal["personal", "group"],
    owner_id: int,
    mail_message_id: int,
    matched: bool,
    action_executed: str | None,
    action_success: bool | None,
    action_detail: str | None,
    llm_raw_response: str | None,
    match_trace: dict[str, Any] | None,
    elapsed_ms: int | None,
) -> None:
    log = RuleExecutionLog(
        id=generate_snowflake_id(),
        rule_id=rule.id,
        rule_name=rule.name,
        owner_type=owner_type,
        owner_id=owner_id,
        mail_message_id=mail_message_id,
        matched=matched,
        action_executed=action_executed,
        action_success=action_success,
        action_detail=action_detail,
        llm_raw_response=llm_raw_response,
        match_trace=match_trace,
        elapsed_ms=elapsed_ms,
    )
    db.add(log)
    db.commit()


def _execute_action(
    db: Session,
    *,
    rule: EmailRule,
    inbound: MailMessage,
    owner_type: Literal["personal", "group"],
    user: User | None,
    group: MailGroup | None,
    reply_text: str = "",
    sendto_text: str | None = None,
    sendto_subject: str | None = None,
) -> tuple[bool, str]:
    assert_legacy_message(inbound)
    thread = db.query(EmailThread).filter(EmailThread.id == inbound.thread_id, *legacy_thread_filter()).first()
    if not thread:
        return False, "Thread not found"
    assert_legacy_thread(thread)

    prior = db.query(MailMessage).filter(MailMessage.thread_id == thread.id, *legacy_message_filter()).order_by(MailMessage.occurred_at.asc()).all()
    if not prior:
        return False, "Thread has no messages"

    try:
        if rule.action == "reply":
            if owner_type == "personal" and user is not None:
                out = send_personal_thread_reply(db, user=user, thread=thread, prior_desc=prior, text=reply_text, rule_name=rule.name)
            elif owner_type == "group" and group is not None:
                out = send_group_thread_reply(db, group=group, thread=thread, prior_desc=prior, text=reply_text, rule_name=rule.name)
            else:
                return False, "Invalid owner for reply"
            return True, f"reply sent outbound_message_id={out.id}"

        if rule.action == "forward":
            if not rule.forward_to:
                return False, "forward_to not set"
            if owner_type == "personal" and user is not None:
                out = send_personal_rule_forward(
                    db,
                    user=user,
                    thread=thread,
                    prior_desc=prior,
                    inbound=inbound,
                    forward_to=rule.forward_to,
                    rule_name=rule.name,
                )
            elif owner_type == "group" and group is not None:
                out = send_group_rule_forward(
                    db,
                    group=group,
                    thread=thread,
                    prior_desc=prior,
                    inbound=inbound,
                    forward_to=rule.forward_to,
                    rule_name=rule.name,
                )
            else:
                return False, "Invalid owner for forward"
            return True, f"forward sent outbound_message_id={out.id}"

        if rule.action == "sendto":
            if not rule.forward_to:
                return False, "forward_to not set"
            if not (sendto_text and sendto_text.strip()):
                return False, "sendto_text empty"
            subj = _resolve_sendto_subject(sendto_subject, inbound)
            body = sendto_text.strip()
            if owner_type == "personal" and user is not None:
                out = send_personal_rule_sendto(
                    db,
                    user=user,
                    thread=thread,
                    prior_desc=prior,
                    inbound=inbound,
                    sendto_to=rule.forward_to,
                    text=body,
                    subject=subj,
                    rule_name=rule.name,
                )
            elif owner_type == "group" and group is not None:
                out = send_group_rule_sendto(
                    db,
                    group=group,
                    thread=thread,
                    prior_desc=prior,
                    inbound=inbound,
                    sendto_to=rule.forward_to,
                    text=body,
                    subject=subj,
                    rule_name=rule.name,
                )
            else:
                return False, "Invalid owner for sendto"
            return True, f"sendto sent outbound_message_id={out.id}"

        if rule.action == "nop":
            return True, "nop (no outbound action)"

    except Exception as e:
        logger.exception("Rule action failed rule_id=%s message_id=%s", rule.id, inbound.id)
        return False, str(e)

    return False, f"unknown action {rule.action}"


def replay_rule_match_dry_run(
    db: Session,
    *,
    rule: EmailRule,
    inbound: MailMessage,
) -> tuple[RuleMatchResult, dict[str, Any] | None, int]:
    """Re-run LLM rule matching only (no log write, no action execution)."""
    assert_legacy_message(inbound)
    manifest = build_readable_assets(inbound)
    body_context, html_inline_note = build_rule_body_context(inbound, manifest)
    settings = get_settings()
    model_id = resolve_rule_llm_model(rule.llm_model)
    ocr_model = resolve_rule_ocr_model(rule.ocr_model)
    vision_model = resolve_rule_vision_model(rule.vision_model)
    image_classify_model = resolve_rule_image_classify_model(rule.image_classify_model)
    body = _truncate_body_for_rule(body_context, rule.body_context_chars)

    t0 = time.perf_counter()
    result, match_trace = evaluate_rule_match(
        rule,
        inbound,
        body,
        manifest=manifest,
        html_inline_note=html_inline_note,
        model_id=model_id,
        ocr_model=ocr_model,
        vision_model=vision_model,
        image_classify_model=image_classify_model,
        settings=settings,
        match_result_type=RuleMatchResult,
    )
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    if isinstance(result, RuleMatchResult):
        parsed = result
    elif isinstance(result, BaseModel):
        parsed = RuleMatchResult.model_validate(result.model_dump())
    else:
        parsed = RuleMatchResult.model_validate(result)

    return parsed, match_trace, elapsed_ms


def evaluate_rules_for_message(db: Session, mail_message_id: int) -> None:
    """Evaluate all enabled rules for an inbound message. Raises on unrecoverable DB errors."""
    inbound = db.query(MailMessage).filter(MailMessage.id == mail_message_id, *legacy_message_filter()).first()
    if not inbound:
        logger.warning("Rule eval: mail_message %s not found", mail_message_id)
        return
    if inbound.direction != "inbound":
        logger.info("Rule eval: skip non-inbound message %s", mail_message_id)
        return

    owner_type: Literal["personal", "group"]
    owner_id: int
    user: User | None = None
    group: MailGroup | None = None

    if inbound.user_id is not None:
        owner_type = "personal"
        owner_id = inbound.user_id
        user = db.query(User).filter(User.id == inbound.user_id).first()
        if not user:
            logger.warning("Rule eval: user %s not found", inbound.user_id)
            return
        rules_q = db.query(EmailRule).filter(EmailRule.user_id == user.id, EmailRule.is_enabled.is_(True))
    elif inbound.group_id is not None:
        owner_type = "group"
        owner_id = inbound.group_id
        group = db.query(MailGroup).filter(MailGroup.id == inbound.group_id).first()
        if not group:
            logger.warning("Rule eval: group %s not found", inbound.group_id)
            return
        rules_q = db.query(EmailRule).filter(EmailRule.group_id == group.id, EmailRule.is_enabled.is_(True))
    else:
        logger.warning("Rule eval: message %s has no user_id or group_id", mail_message_id)
        return

    rules = rules_q.order_by(EmailRule.position.asc()).all()
    if not rules:
        return

    assert_legacy_message(inbound)
    manifest = build_readable_assets(inbound)
    body_context, html_inline_note = build_rule_body_context(inbound, manifest)
    settings = get_settings()

    for rule in rules:
        if _has_successful_action(db, inbound.id, rule.id):
            logger.info("Rule eval: skip rule %s (already succeeded) for message %s", rule.id, inbound.id)
            continue

        model_id = resolve_rule_llm_model(rule.llm_model)
        ocr_model = resolve_rule_ocr_model(rule.ocr_model)
        vision_model = resolve_rule_vision_model(rule.vision_model)
        image_classify_model = resolve_rule_image_classify_model(rule.image_classify_model)
        body = _truncate_body_for_rule(body_context, rule.body_context_chars)

        matched = False
        reasoning = ""
        reply_text: str | None = None
        sendto_text: str | None = None
        sendto_subject: str | None = None
        llm_raw: str | None = None
        match_trace: dict[str, Any] | None = None
        elapsed_ms: int | None = None
        action_executed: str | None = None
        action_success: bool | None = None
        action_detail: str | None = None

        try:
            t0 = time.perf_counter()
            result, match_trace = evaluate_rule_match(
                rule,
                inbound,
                body,
                manifest=manifest,
                html_inline_note=html_inline_note,
                model_id=model_id,
                ocr_model=ocr_model,
                vision_model=vision_model,
                image_classify_model=image_classify_model,
                settings=settings,
                match_result_type=RuleMatchResult,
            )
            elapsed_ms = int((time.perf_counter() - t0) * 1000)

            if isinstance(result, RuleMatchResult):
                parsed = result
            elif isinstance(result, BaseModel):
                parsed = RuleMatchResult.model_validate(result.model_dump())
            else:
                parsed = RuleMatchResult.model_validate(result)

            matched = parsed.matches
            reasoning = parsed.reasoning or ""
            reply_text = parsed.reply_text
            sendto_text = parsed.sendto_text
            sendto_subject = parsed.sendto_subject
            llm_raw = _truncate_llm_raw(parsed.model_dump_json())
        except Exception as e:
            logger.exception("Rule eval LLM failed rule_id=%s message_id=%s", rule.id, inbound.id)
            action_detail = f"LLM error: {e}"
            _write_log(
                db,
                rule=rule,
                owner_type=owner_type,
                owner_id=owner_id,
                mail_message_id=inbound.id,
                matched=False,
                action_executed=None,
                action_success=False,
                action_detail=action_detail,
                llm_raw_response=str(e)[:_LLM_RAW_MAX],
                match_trace=match_trace,
                elapsed_ms=elapsed_ms,
            )
            continue

        if matched:
            action_executed = rule.action
            if rule.action == "nop":
                action_success, action_detail = True, reasoning or "matched (nop)"
            elif rule.action == "reply":
                if not (reply_text and reply_text.strip()):
                    action_success, action_detail = False, "matched but reply_text empty"
                else:
                    action_success, detail = _execute_action(
                        db,
                        rule=rule,
                        inbound=inbound,
                        owner_type=owner_type,
                        user=user,
                        group=group,
                        reply_text=reply_text.strip(),
                    )
                    action_detail = f"{reasoning}; {detail}" if reasoning else detail
            elif rule.action == "forward":
                action_success, detail = _execute_action(
                    db,
                    rule=rule,
                    inbound=inbound,
                    owner_type=owner_type,
                    user=user,
                    group=group,
                )
                action_detail = f"{reasoning}; {detail}" if reasoning else detail
            elif rule.action == "sendto":
                if not (sendto_text and sendto_text.strip()):
                    action_success, action_detail = False, "matched but sendto_text empty"
                else:
                    action_success, detail = _execute_action(
                        db,
                        rule=rule,
                        inbound=inbound,
                        owner_type=owner_type,
                        user=user,
                        group=group,
                        sendto_text=sendto_text,
                        sendto_subject=sendto_subject,
                    )
                    action_detail = f"{reasoning}; {detail}" if reasoning else detail
            else:
                action_success, action_detail = False, f"unknown action {rule.action}"
        else:
            action_executed = None
            action_success = None
            action_detail = reasoning or "no match"

        action_detail = format_match_action_detail(match_trace, action_detail)

        _write_log(
            db,
            rule=rule,
            owner_type=owner_type,
            owner_id=owner_id,
            mail_message_id=inbound.id,
            matched=matched,
            action_executed=action_executed,
            action_success=action_success,
            action_detail=action_detail,
            llm_raw_response=llm_raw,
            match_trace=match_trace,
            elapsed_ms=elapsed_ms,
        )

        if matched and rule.stop_on_match:
            break
