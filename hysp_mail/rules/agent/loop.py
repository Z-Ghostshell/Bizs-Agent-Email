"""Agent loop: multi-round LLM + read_mail_attachment tool for one rule evaluation."""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from pydantic import BaseModel

from hysp_llm_router_client import call_llm, get_hysp_openai_client
from hysp_llm_router_client.json_parsing import parse_json_response
from hysp_mail.config.settings import Settings
from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.prompts.loader import render_rule_match_system
from hysp_mail.rules.capabilities.read_attachment import (
    READ_MAIL_ATTACHMENT_TOOL,
    attachment_tools_enabled,
    execute_read_mail_attachment,
)
from hysp_mail.rules.context.manifest import ReadableAssetManifest
from hysp_mail.rules.context.prompt_input import build_rule_user_message
from hysp_mail.rules.observability.trace import MatchTraceBuilder, llm_request_step_fields

logger = logging.getLogger(__name__)


def _assistant_message_dict(msg: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"role": "assistant", "content": msg.content}
    if msg.tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                },
            }
            for tc in msg.tool_calls
        ]
    return out


def _parse_match_from_content(content: str | None, schema: type[BaseModel]) -> BaseModel | None:
    if not content or not content.strip():
        return None
    try:
        data = parse_json_response(content, schema_model=schema)
        return schema.model_validate(data)
    except Exception:
        return None


def _content_preview(text: str | None, *, limit: int = 500) -> str | None:
    if not text or not text.strip():
        return None
    s = text.strip()
    if len(s) <= limit:
        return s
    return s[:limit] + "…"


def evaluate_rule_match(
    rule: EmailRule,
    inbound: MailMessage,
    body: str,
    *,
    manifest: ReadableAssetManifest,
    html_inline_note: str | None = None,
    model_id: str,
    ocr_model: str,
    vision_model: str,
    image_classify_model: str,
    settings: Settings,
    match_result_type: type[BaseModel],
) -> tuple[BaseModel, dict[str, Any]]:
    """Run one rule matching evaluation; returns (RuleMatchResult, match_trace dict)."""
    user_msg = build_rule_user_message(
        rule,
        inbound,
        body,
        manifest=manifest,
        html_inline_note=html_inline_note,
    )
    system_msg = render_rule_match_system()
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": user_msg},
    ]

    tools_on = attachment_tools_enabled(manifest)
    trace = MatchTraceBuilder(
        llm_model=model_id,
        attachments_enabled=tools_on,
        ocr_model=ocr_model if tools_on else None,
        vision_model=vision_model if tools_on else None,
        image_classify_model=image_classify_model if tools_on else None,
        max_reads=settings.RULES_TOOL_MAX_READS,
        max_rounds=settings.RULES_TOOL_MAX_ROUNDS,
    )

    if not tools_on:
        trace.add_step(
            **llm_request_step_fields(
                messages=messages,
                round_num=1,
                body_chars=len(body),
                manifest=manifest,
                tools_enabled=False,
                tool_reads_so_far=0,
            )
        )
        result = call_llm(
            model_id=model_id,
            messages=messages,
            temperature=0.1,
            max_output_tokens=settings.RULES_MATCH_MAX_OUTPUT_TOKENS,
            structured_output=match_result_type,
        )
        if isinstance(result, match_result_type):
            parsed = result
        elif isinstance(result, BaseModel):
            parsed = match_result_type.model_validate(result.model_dump())
        else:
            parsed = match_result_type.model_validate(result)
        trace.add_step(
            type="match_parse",
            round=1,
            matched=parsed.matches,
            reasoning=_content_preview(parsed.reasoning),
        )
        return parsed, trace.finish(llm_rounds=1, tool_reads=0)

    client = get_hysp_openai_client()
    tools = [READ_MAIL_ATTACHMENT_TOOL]
    tool_reads = 0
    llm_rounds = 0
    parsed: BaseModel | None = None
    limit_hit: str | None = None
    deadline = time.monotonic() + settings.RULES_MATCH_TIMEOUT_S

    while llm_rounds < settings.RULES_TOOL_MAX_ROUNDS:
        if time.monotonic() > deadline:
            limit_hit = "match_timeout"
            trace.add_step(type="limit_hit", round=llm_rounds or 1, error="match_timeout")
            break

        llm_rounds += 1
        allow_tools = tool_reads < settings.RULES_TOOL_MAX_READS
        trace.add_step(
            **llm_request_step_fields(
                messages=messages,
                round_num=llm_rounds,
                body_chars=len(body),
                manifest=manifest,
                tools_enabled=allow_tools,
                tool_reads_so_far=tool_reads,
            )
        )

        create_kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": 0.1,
            "max_completion_tokens": settings.RULES_MATCH_MAX_OUTPUT_TOKENS,
        }
        if allow_tools:
            create_kwargs["tools"] = tools
            create_kwargs["tool_choice"] = "auto"

        response = client.chat.completions.create(**create_kwargs)
        msg = response.choices[0].message

        if msg.tool_calls:
            messages.append(_assistant_message_dict(msg))
            trace.add_step(
                type="llm_finish",
                round=llm_rounds,
                finish_kind="tool_calls",
                tool_call_count=len(msg.tool_calls),
                tool_calls=[
                    {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    }
                    for tc in msg.tool_calls
                ],
            )
            for tc in msg.tool_calls:
                if tc.function.name != "read_mail_attachment":
                    tool_content = json.dumps({"error": "unknown tool"})
                    trace.add_step(
                        type="tool_result",
                        round=llm_rounds,
                        tool=tc.function.name,
                        error="unknown tool",
                    )
                elif tool_reads >= settings.RULES_TOOL_MAX_READS:
                    limit_hit = "max_reads"
                    trace.add_step(type="limit_hit", round=llm_rounds, error="max_reads")
                    tool_content = json.dumps({"error": "read limit exceeded"})
                else:
                    try:
                        args = json.loads(tc.function.arguments or "{}")
                        index = int(args["index"])
                    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                        index = -1
                    trace.add_step(
                        type="tool_call",
                        round=llm_rounds,
                        tool="read_mail_attachment",
                        args={"index": index},
                    )
                    summary, tool_content = execute_read_mail_attachment(
                        tc.function.arguments or "{}",
                        inbound=inbound,
                        manifest=manifest,
                        ocr_model=ocr_model,
                        vision_model=vision_model,
                        image_classify_model=image_classify_model,
                        rule_prompt=rule.prompt,
                        settings=settings,
                    )
                    tool_reads += 1
                    trace.add_step(
                        type="tool_result",
                        round=llm_rounds,
                        tool="read_mail_attachment",
                        index=summary.get("index"),
                        filename=summary.get("filename"),
                        content_type=summary.get("content_type"),
                        result_kind=summary.get("result_kind"),
                        content_chars=summary.get("content_chars"),
                        content_preview=summary.get("content_preview"),
                        truncated=summary.get("truncated"),
                        ocr_pages=summary.get("ocr_pages"),
                        ocr_pages_total=summary.get("ocr_pages_total"),
                        ocr_batches=summary.get("ocr_batches"),
                        elapsed_ms=summary.get("elapsed_ms"),
                        error=summary.get("error"),
                        asset_kind=summary.get("asset_kind"),
                        image_kind=summary.get("image_kind"),
                        image_route_reasoning=summary.get("image_route_reasoning"),
                        image_classify_fallback=summary.get("image_classify_fallback"),
                        classify_elapsed_ms=summary.get("classify_elapsed_ms"),
                        vision_elapsed_ms=summary.get("vision_elapsed_ms"),
                        ocr_elapsed_ms=summary.get("ocr_elapsed_ms"),
                    )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": tool_content,
                    }
                )
            continue

        content = msg.content or ""
        trace.add_step(
            type="llm_finish",
            round=llm_rounds,
            finish_kind="message",
            content_chars=len(content),
            content_preview=_content_preview(content),
        )
        parsed = _parse_match_from_content(msg.content, match_result_type)
        if parsed is not None:
            trace.add_step(
                type="match_parse",
                round=llm_rounds,
                matched=parsed.matches,
                reasoning=_content_preview(parsed.reasoning),
            )
            break

    if parsed is None:
        if llm_rounds >= settings.RULES_TOOL_MAX_ROUNDS and limit_hit is None:
            limit_hit = "max_rounds"
            trace.add_step(type="limit_hit", round=llm_rounds, error="max_rounds")
        llm_rounds += 1
        trace.add_step(
            **llm_request_step_fields(
                messages=messages,
                round_num=llm_rounds,
                body_chars=len(body),
                manifest=manifest,
                tools_enabled=False,
                tool_reads_so_far=tool_reads,
            )
        )
        try:
            final = client.chat.completions.parse(
                model=model_id,
                messages=messages,
                response_format=match_result_type,
                temperature=0.1,
                max_completion_tokens=settings.RULES_MATCH_MAX_OUTPUT_TOKENS,
            )
            if final.choices and final.choices[0].message.parsed is not None:
                parsed = final.choices[0].message.parsed
            else:
                content = final.choices[0].message.content if final.choices else None
                parsed = _parse_match_from_content(content, match_result_type)
        except Exception:
            logger.exception("Rule match finalize parse failed")
            final_resp = client.chat.completions.create(
                model=model_id,
                messages=messages,
                temperature=0.1,
                max_completion_tokens=settings.RULES_MATCH_MAX_OUTPUT_TOKENS,
            )
            content = final_resp.choices[0].message.content if final_resp.choices else None
            parsed = _parse_match_from_content(content, match_result_type)

        if parsed is None:
            raise ValueError("Could not parse rule match result after tool loop")
        trace.add_step(
            type="match_parse",
            round=llm_rounds,
            matched=parsed.matches,
            reasoning=_content_preview(parsed.reasoning),
        )

    return parsed, trace.finish(llm_rounds=llm_rounds, tool_reads=tool_reads, limit_hit=limit_hit)
