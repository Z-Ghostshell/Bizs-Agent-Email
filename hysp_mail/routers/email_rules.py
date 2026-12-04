"""Smart email rules CRUD and execution logs."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import EmailStr
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from hysp_mail.auth.deps import get_current_user, get_effective_user, reject_impersonation_header
from hysp_mail.config.limits import DEFAULT_BODY_CONTEXT_CHARS
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.mail_group import GROUP_ROLE_MANAGER, GROUP_ROLE_OWNER, MailGroup, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.rule_execution_log import RuleExecutionLog
from hysp_mail.database.models.user import User
from hysp_mail.features.threads.visibility import legacy_message_filter
from hysp_mail.rules.observability.trace_display import format_match_trace_display
from hysp_mail.rules.workflow.engine import replay_rule_match_dry_run, truncate_llm_raw
from hysp_mail.schemas.email_rules import (
    EmailRuleCreate,
    EmailRuleOut,
    EmailRuleReorder,
    EmailRuleUpdate,
    LogOwnerFilter,
    RuleLogOut,
    RuleMatchReplayOut,
    RuleScope,
)
from hysp_mail.utils.snowflake import generate_snowflake_id

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/settings/email-rules", tags=["email-rules"])

_db_session = Depends(get_db)
_current_user = Depends(get_current_user)
_effective_user = Depends(get_effective_user)

_RULE_MANAGE_ROLES = {GROUP_ROLE_OWNER, GROUP_ROLE_MANAGER}


def _is_site_admin(user: User) -> bool:
    return user.role == "admin"


def _require_site_admin(user: User) -> None:
    if not _is_site_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")


def _normalize_optional_model(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _admin_only_fields_for_actor(data: dict, *, actor: User) -> dict:
    """Only site admins may set per-rule llm_model, ocr_model, vision_model, image_classify_model, or body_context_chars."""
    out = dict(data)
    if not _is_site_admin(actor):
        out.pop("llm_model", None)
        out.pop("ocr_model", None)
        out.pop("vision_model", None)
        out.pop("image_classify_model", None)
        out.pop("body_context_chars", None)
        return out
    if "llm_model" in out:
        out["llm_model"] = _normalize_optional_model(out.get("llm_model"))
    if "ocr_model" in out:
        out["ocr_model"] = _normalize_optional_model(out.get("ocr_model"))
    if "vision_model" in out:
        out["vision_model"] = _normalize_optional_model(out.get("vision_model"))
    if "image_classify_model" in out:
        out["image_classify_model"] = _normalize_optional_model(out.get("image_classify_model"))
    return out


def _rule_out(rule: EmailRule) -> EmailRuleOut:
    return EmailRuleOut(
        id=str(rule.id),
        name=rule.name,
        prompt=rule.prompt,
        action=rule.action,  # type: ignore[arg-type]
        forward_to=rule.forward_to,
        reply_prompt=rule.reply_prompt,
        sendto_prompt=rule.sendto_prompt,
        llm_model=rule.llm_model,
        ocr_model=rule.ocr_model,
        vision_model=rule.vision_model,
        image_classify_model=rule.image_classify_model,
        body_context_chars=rule.body_context_chars,
        position=rule.position,
        stop_on_match=rule.stop_on_match,
        is_enabled=rule.is_enabled,
        user_id=str(rule.user_id) if rule.user_id is not None else None,
        group_id=str(rule.group_id) if rule.group_id is not None else None,
        created_at=rule.created_at,
        updated_at=rule.updated_at,
    )


def _get_group_or_404(db: Session, group_id: str) -> MailGroup:
    try:
        gid = int(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group id") from None
    group = db.query(MailGroup).filter(MailGroup.id == gid).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    return group


def _manageable_groups(db: Session, user: User) -> list[MailGroup]:
    rows = (
        db.query(MailGroup)
        .join(MailGroupMember, MailGroupMember.group_id == MailGroup.id)
        .filter(
            MailGroupMember.user_id == user.id,
            MailGroupMember.role.in_(_RULE_MANAGE_ROLES),
        )
        .order_by(MailGroup.name.asc())
        .all()
    )
    return rows


def _require_group_manager(db: Session, group: MailGroup, user: User) -> None:
    member = db.query(MailGroupMember).filter(MailGroupMember.group_id == group.id, MailGroupMember.user_id == user.id).first()
    if not member or member.role not in _RULE_MANAGE_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient group role")


def _validate_action_fields(action: str, forward_to: str | EmailStr | None) -> None:
    if action in ("forward", "sendto") and not forward_to:
        raise HTTPException(
            status_code=400,
            detail="forward_to is required when action is forward or sendto",
        )


def _next_position(db: Session, *, user_id: int | None, group_id: int | None) -> int:
    q = db.query(EmailRule.position)
    if user_id is not None:
        q = q.filter(EmailRule.user_id == user_id)
    else:
        q = q.filter(EmailRule.group_id == group_id)
    row = q.order_by(EmailRule.position.desc()).first()
    if row is None:
        return 0
    return int(row[0]) + 1


def _apply_rule_positions(
    db: Session,
    rules_by_id: dict[str, EmailRule],
    ordered_ids: list[str],
) -> None:
    """Assign positions without violating unique (user_id/group_id, position)."""
    for pos, rid in enumerate(ordered_ids):
        rules_by_id[rid].position = -(pos + 1)
    db.flush()
    for pos, rid in enumerate(ordered_ids):
        rules_by_id[rid].position = pos


def _count_rules(db: Session, *, user_id: int | None, group_id: int | None) -> int:
    if user_id is not None:
        return db.query(EmailRule).filter(EmailRule.user_id == user_id).count()
    return db.query(EmailRule).filter(EmailRule.group_id == group_id).count()


def _get_rule_for_user(db: Session, rule_id: str, user: User) -> EmailRule:
    try:
        rid = int(rule_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid rule id") from None
    rule = db.query(EmailRule).filter(EmailRule.id == rid).first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rule not found")
    if rule.user_id is not None:
        if rule.user_id != user.id:
            raise HTTPException(status_code=404, detail="Rule not found")
        return rule
    if rule.group_id is not None:
        group = db.query(MailGroup).filter(MailGroup.id == rule.group_id).first()
        if not group:
            raise HTTPException(status_code=404, detail="Rule not found")
        _require_group_manager(db, group, user)
        return rule
    raise HTTPException(status_code=404, detail="Rule not found")


@router.get("", response_model=list[EmailRuleOut])
def list_rules(
    scope: RuleScope = Query(...),
    group_id: str | None = Query(default=None),
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[EmailRuleOut]:
    if scope == "personal":
        rows = db.query(EmailRule).filter(EmailRule.user_id == user.id).order_by(EmailRule.position.asc()).all()
    else:
        if not group_id:
            raise HTTPException(status_code=400, detail="group_id required for group scope")
        group = _get_group_or_404(db, group_id)
        _require_group_manager(db, group, user)
        rows = db.query(EmailRule).filter(EmailRule.group_id == group.id).order_by(EmailRule.position.asc()).all()
    return [_rule_out(r) for r in rows]


@router.post("", response_model=EmailRuleOut, status_code=status.HTTP_201_CREATED)
def create_rule(
    body: EmailRuleCreate,
    db: Session = _db_session,
    user: User = _effective_user,
    actor: User = _current_user,
) -> EmailRuleOut:
    settings = get_settings()
    _validate_action_fields(body.action, body.forward_to)

    user_id: int | None = None
    group_id: int | None = None

    if body.scope == "personal":
        user_id = user.id
        if _count_rules(db, user_id=user_id, group_id=None) >= settings.RULES_MAX_PER_USER:
            raise HTTPException(status_code=400, detail=f"Maximum {settings.RULES_MAX_PER_USER} rules per user")
    else:
        if not body.group_id:
            raise HTTPException(status_code=400, detail="group_id required for group scope")
        group = _get_group_or_404(db, body.group_id)
        _require_group_manager(db, group, user)
        group_id = group.id
        if _count_rules(db, user_id=None, group_id=group_id) >= settings.RULES_MAX_PER_GROUP:
            raise HTTPException(status_code=400, detail=f"Maximum {settings.RULES_MAX_PER_GROUP} rules per group")

    pos = _next_position(db, user_id=user_id, group_id=group_id)
    advanced_fields = _admin_only_fields_for_actor(
        {
            "llm_model": body.llm_model,
            "ocr_model": body.ocr_model,
            "vision_model": body.vision_model,
            "image_classify_model": body.image_classify_model,
            "body_context_chars": body.body_context_chars,
        },
        actor=actor,
    )
    body_context_chars = advanced_fields.get("body_context_chars", DEFAULT_BODY_CONTEXT_CHARS)
    rule = EmailRule(
        id=generate_snowflake_id(),
        user_id=user_id,
        group_id=group_id,
        name=body.name.strip(),
        prompt=body.prompt.strip(),
        action=body.action,
        forward_to=str(body.forward_to).lower() if body.forward_to else None,
        reply_prompt=body.reply_prompt.strip() if body.reply_prompt else None,
        sendto_prompt=body.sendto_prompt.strip() if body.sendto_prompt else None,
        llm_model=advanced_fields.get("llm_model"),
        ocr_model=advanced_fields.get("ocr_model"),
        vision_model=advanced_fields.get("vision_model"),
        image_classify_model=advanced_fields.get("image_classify_model"),
        body_context_chars=body_context_chars,
        position=pos,
        stop_on_match=body.stop_on_match,
        is_enabled=body.is_enabled,
    )
    db.add(rule)
    db.flush()
    db.commit()
    return _rule_out(rule)


@router.patch("/{rule_id}", response_model=EmailRuleOut)
def update_rule(
    rule_id: str,
    body: EmailRuleUpdate,
    db: Session = _db_session,
    user: User = _effective_user,
    actor: User = _current_user,
) -> EmailRuleOut:
    rule = _get_rule_for_user(db, rule_id, user)
    data = body.model_dump(exclude_unset=True)
    data = _admin_only_fields_for_actor(data, actor=actor)
    if "forward_to" in data and data["forward_to"] is not None:
        data["forward_to"] = str(data["forward_to"]).lower()
    if "name" in data:
        data["name"] = data["name"].strip()
    if "prompt" in data:
        data["prompt"] = data["prompt"].strip()
    if "reply_prompt" in data and data["reply_prompt"] is not None:
        data["reply_prompt"] = data["reply_prompt"].strip()
    if "sendto_prompt" in data and data["sendto_prompt"] is not None:
        data["sendto_prompt"] = data["sendto_prompt"].strip()

    action = data.get("action", rule.action)
    forward_to = data.get("forward_to", rule.forward_to)
    _validate_action_fields(action, forward_to)

    for key, val in data.items():
        setattr(rule, key, val)
    db.commit()
    return _rule_out(rule)


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(
    rule_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    rule = _get_rule_for_user(db, rule_id, user)
    db.delete(rule)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/reorder", response_model=list[EmailRuleOut])
def reorder_rules(
    body: EmailRuleReorder,
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[EmailRuleOut]:
    user_id: int | None = None
    group_id: int | None = None

    if body.scope == "personal":
        user_id = user.id
        existing = db.query(EmailRule).filter(EmailRule.user_id == user_id).all()
    else:
        if not body.group_id:
            raise HTTPException(status_code=400, detail="group_id required for group scope")
        group = _get_group_or_404(db, body.group_id)
        _require_group_manager(db, group, user)
        group_id = group.id
        existing = db.query(EmailRule).filter(EmailRule.group_id == group_id).all()

    existing_ids = {str(r.id) for r in existing}
    requested = set(body.rule_ids)
    if existing_ids != requested:
        raise HTTPException(status_code=400, detail="rule_ids must include every rule for this scope exactly once")

    by_id = {str(r.id): r for r in existing}
    _apply_rule_positions(db, by_id, body.rule_ids)
    db.commit()
    ordered = sorted(existing, key=lambda r: r.position)
    return [_rule_out(r) for r in ordered]


def _log_owner_clauses(
    db: Session,
    user: User,
    owner_filter: LogOwnerFilter,
    group_id: str | None,
) -> list:
    if owner_filter == "personal":
        return [
            and_(
                RuleExecutionLog.owner_type == "personal",
                RuleExecutionLog.owner_id == user.id,
            )
        ]

    if owner_filter == "group":
        if not group_id:
            raise HTTPException(status_code=400, detail="group_id required when owner_filter is group")
        group = _get_group_or_404(db, group_id)
        _require_group_manager(db, group, user)
        return [
            and_(
                RuleExecutionLog.owner_type == "group",
                RuleExecutionLog.owner_id == group.id,
            )
        ]

    # all — personal + groups the user can manage rules for
    clauses = [
        and_(
            RuleExecutionLog.owner_type == "personal",
            RuleExecutionLog.owner_id == user.id,
        )
    ]
    for group in _manageable_groups(db, user):
        clauses.append(
            and_(
                RuleExecutionLog.owner_type == "group",
                RuleExecutionLog.owner_id == group.id,
            )
        )
    return clauses


@router.get("/logs", response_model=list[RuleLogOut])
def list_rule_logs(
    owner_filter: LogOwnerFilter = Query(default="all"),
    group_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[RuleLogOut]:
    clauses = _log_owner_clauses(db, user, owner_filter, group_id)
    if not clauses:
        return []

    rows = (
        db.query(RuleExecutionLog, MailMessage.thread_id)
        .outerjoin(MailMessage, MailMessage.id == RuleExecutionLog.mail_message_id)
        .filter(or_(*clauses), or_(MailMessage.id.is_(None), and_(*legacy_message_filter())))
        .order_by(RuleExecutionLog.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    out: list[RuleLogOut] = []
    for log, thread_id in rows:
        out.append(
            RuleLogOut(
                id=str(log.id),
                rule_id=str(log.rule_id) if log.rule_id is not None else None,
                rule_name=log.rule_name,
                owner_type=log.owner_type,  # type: ignore[arg-type]
                owner_id=str(log.owner_id),
                mail_message_id=str(log.mail_message_id),
                thread_id=str(thread_id) if thread_id is not None else None,
                matched=log.matched,
                action_executed=log.action_executed,
                action_success=log.action_success,
                action_detail=log.action_detail,
                match_trace=format_match_trace_display(log.match_trace),
                elapsed_ms=log.elapsed_ms,
                created_at=log.created_at,
            )
        )
    return out


@router.post(
    "/logs/{log_id}/replay",
    response_model=RuleMatchReplayOut,
    dependencies=[Depends(reject_impersonation_header)],
)
def replay_rule_log_match(
    log_id: str,
    db: Session = _db_session,
    user: User = _current_user,
) -> RuleMatchReplayOut:
    """Dry-run: re-run LLM rule matching for a log entry (admin only, no log write, no action)."""
    _require_site_admin(user)

    try:
        lid = int(log_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid log id") from None

    log = db.query(RuleExecutionLog).filter(RuleExecutionLog.id == lid).first()
    if not log:
        raise HTTPException(status_code=404, detail="Log not found")

    if log.rule_id is None:
        raise HTTPException(status_code=409, detail="Rule no longer exists")

    rule = db.query(EmailRule).filter(EmailRule.id == log.rule_id).first()
    if not rule:
        raise HTTPException(status_code=409, detail="Rule no longer exists")

    inbound = db.query(MailMessage).filter(MailMessage.id == log.mail_message_id, *legacy_message_filter()).first()
    if not inbound:
        raise HTTPException(status_code=404, detail="Mail message not found")
    if inbound.direction != "inbound":
        raise HTTPException(status_code=400, detail="Only inbound messages can be replayed")

    try:
        parsed, match_trace, elapsed_ms = replay_rule_match_dry_run(db, rule=rule, inbound=inbound)
    except Exception as e:
        logger.exception("Rule match replay failed log_id=%s rule_id=%s", log_id, rule.id)
        raise HTTPException(status_code=502, detail=f"Match replay failed: {e}") from e

    return RuleMatchReplayOut(
        rule_id=str(rule.id),
        rule_name=rule.name,
        mail_message_id=str(inbound.id),
        matched=parsed.matches,
        reasoning=parsed.reasoning or "",
        reply_text=parsed.reply_text,
        sendto_text=parsed.sendto_text,
        sendto_subject=parsed.sendto_subject,
        llm_raw_response=truncate_llm_raw(parsed.model_dump_json()),
        match_trace=format_match_trace_display(match_trace),
        elapsed_ms=elapsed_ms,
    )
