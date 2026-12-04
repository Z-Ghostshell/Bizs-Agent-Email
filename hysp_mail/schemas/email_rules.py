from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from hysp_mail.config.limits import DEFAULT_BODY_CONTEXT_CHARS, MAX_MAIL_BODY_CHARS

RuleAction = Literal["nop", "reply", "forward", "sendto"]
RuleScope = Literal["personal", "group"]
LogOwnerFilter = Literal["all", "personal", "group"]


class EmailRuleOut(BaseModel):
    id: str
    name: str
    prompt: str
    action: RuleAction
    forward_to: str | None
    reply_prompt: str | None
    sendto_prompt: str | None
    llm_model: str | None
    ocr_model: str | None
    vision_model: str | None
    image_classify_model: str | None
    body_context_chars: int
    position: int
    stop_on_match: bool
    is_enabled: bool
    user_id: str | None
    group_id: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class EmailRuleCreate(BaseModel):
    scope: RuleScope
    group_id: str | None = None
    name: str = Field(..., min_length=1, max_length=200)
    prompt: str = Field(..., min_length=1)
    action: RuleAction = "nop"
    forward_to: EmailStr | None = None
    reply_prompt: str | None = None
    sendto_prompt: str | None = None
    llm_model: str | None = Field(default=None, max_length=100)
    ocr_model: str | None = Field(default=None, max_length=100)
    vision_model: str | None = Field(default=None, max_length=100)
    image_classify_model: str | None = Field(default=None, max_length=100)
    body_context_chars: int = Field(default=DEFAULT_BODY_CONTEXT_CHARS, ge=0, le=MAX_MAIL_BODY_CHARS)
    stop_on_match: bool = True
    is_enabled: bool = True

    @field_validator("forward_to", mode="before")
    @classmethod
    def _empty_forward_to_none(cls, v: object) -> object:
        if v == "":
            return None
        return v


class EmailRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    prompt: str | None = Field(default=None, min_length=1)
    action: RuleAction | None = None
    forward_to: EmailStr | None = None
    reply_prompt: str | None = None
    sendto_prompt: str | None = None
    llm_model: str | None = Field(default=None, max_length=100)
    ocr_model: str | None = Field(default=None, max_length=100)
    vision_model: str | None = Field(default=None, max_length=100)
    image_classify_model: str | None = Field(default=None, max_length=100)
    body_context_chars: int | None = Field(default=None, ge=0, le=MAX_MAIL_BODY_CHARS)
    stop_on_match: bool | None = None
    is_enabled: bool | None = None


class EmailRuleReorder(BaseModel):
    scope: RuleScope
    group_id: str | None = None
    rule_ids: list[str] = Field(..., min_length=1)


class TraceKvRow(BaseModel):
    label: str
    value: str


class TraceDisplayBlock(BaseModel):
    kind: Literal["heading", "kv", "list", "preview"]
    text: str | None = None
    title: str | None = None
    rows: list[TraceKvRow] | None = None
    items: list[str] | None = None


class TraceStepDisplay(BaseModel):
    seq: int | None = None
    round: int | None = None
    type: str
    summary: str
    blocks: list[TraceDisplayBlock] = Field(default_factory=list)
    elapsed_ms: int | None = None


class MatchTraceDisplay(BaseModel):
    attachments_enabled: bool = False
    llm_model: str | None = None
    ocr_model: str | None = None
    vision_model: str | None = None
    image_classify_model: str | None = None
    llm_rounds: int = 0
    tool_reads: int = 0
    limits: dict | None = None
    steps: list[TraceStepDisplay] = Field(default_factory=list)


class RuleMatchReplayOut(BaseModel):
    dry_run: Literal[True] = True
    rule_id: str
    rule_name: str
    mail_message_id: str
    matched: bool
    reasoning: str
    reply_text: str | None
    sendto_text: str | None
    sendto_subject: str | None
    llm_raw_response: str | None
    match_trace: MatchTraceDisplay | None
    elapsed_ms: int | None


class RuleLogOut(BaseModel):
    id: str
    rule_id: str | None
    rule_name: str
    owner_type: Literal["personal", "group"]
    owner_id: str
    mail_message_id: str
    thread_id: str | None
    matched: bool
    action_executed: str | None
    action_success: bool | None
    action_detail: str | None
    match_trace: MatchTraceDisplay | None = None
    elapsed_ms: int | None
    created_at: datetime

    model_config = {"from_attributes": True}
