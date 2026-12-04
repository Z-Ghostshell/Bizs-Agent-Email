"""Convert internal match_trace JSON to API display DTO (plain-text blocks, no raw JSON)."""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from hysp_mail.schemas.email_rules import (
    MatchTraceDisplay,
    TraceDisplayBlock,
    TraceKvRow,
    TraceStepDisplay,
)

BlockKind = Literal["heading", "kv", "list", "preview"]

_MATCH_JSON_RE = re.compile(r'"matches"\s*:\s*(true|false)', re.I)
_REASONING_JSON_RE = re.compile(r'"reasoning"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _looks_like_match_json(text: str) -> bool:
    t = text.strip()
    return t.startswith("{") and '"matches"' in t


def _parse_match_json_loose(text: str | None) -> dict[str, Any] | None:
    """Parse RuleMatchResult-shaped JSON from content_preview (may be truncated)."""
    if not text or not text.strip():
        return None
    s = text.strip()
    if s.endswith("…"):
        s = s[:-1].strip()
    try:
        data = json.loads(s)
        if isinstance(data, dict) and "matches" in data:
            return data
    except json.JSONDecodeError:
        pass
    if not _looks_like_match_json(text):
        return None
    out: dict[str, Any] = {}
    m = _MATCH_JSON_RE.search(text)
    if m:
        out["matches"] = m.group(1).lower() == "true"
    r = _REASONING_JSON_RE.search(text)
    if r:
        out["reasoning"] = r.group(1)
    return out if "matches" in out else None


def _matched_label(matched: Any) -> str:
    if matched is True:
        return "yes"
    if matched is False:
        return "no"
    return "?"


def _matched_display(matched: Any) -> str:
    if matched is True:
        return "Yes"
    if matched is False:
        return "No"
    return "Unknown"


def _summary_from_match_dict(data: dict[str, Any]) -> str:
    label = _matched_label(data.get("matches"))
    reasoning = data.get("reasoning") or ""
    if reasoning:
        short = reasoning if len(reasoning) <= 120 else reasoning[:120] + "…"
        return f"matched={label} — {short}"
    return f"matched={label}"


def _blocks_from_match_dict(data: dict[str, Any]) -> list[TraceDisplayBlock]:
    blocks: list[TraceDisplayBlock] = []
    rows: list[TraceKvRow] = [
        TraceKvRow(label="Matched", value=_matched_display(data.get("matches"))),
    ]
    sendto_subj = data.get("sendto_subject")
    if sendto_subj:
        rows.append(TraceKvRow(label="Send-to subject", value=str(sendto_subj)))
    blocks.append(TraceDisplayBlock(kind="kv", rows=rows))

    reasoning = data.get("reasoning")
    if reasoning:
        blocks.append(TraceDisplayBlock(kind="preview", title="Reasoning", text=str(reasoning)))
    reply = data.get("reply_text")
    if reply:
        blocks.append(TraceDisplayBlock(kind="preview", title="Reply text", text=str(reply)))
    sendto = data.get("sendto_text")
    if sendto:
        blocks.append(TraceDisplayBlock(kind="preview", title="Send-to summary", text=str(sendto)))
    return blocks


def _format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _role_counts_text(role_counts: dict[str, Any] | None) -> str | None:
    if not role_counts:
        return None
    parts = [f"{role}×{count}" for role, count in sorted(role_counts.items())]
    return ", ".join(parts)


def _readable_asset_line(asset: dict[str, Any]) -> str:
    idx = asset.get("index", "?")
    kind = asset.get("kind", "?")
    filename = asset.get("filename") or "unnamed"
    ctype = asset.get("content_type") or "application/octet-stream"
    size = asset.get("size", 0)
    return f"[{idx}] {kind} — {filename} ({ctype}, {_format_bytes(int(size))})"


def _summary_llm_request(step: dict[str, Any]) -> str:
    if step.get("is_initial"):
        n_assets = step.get("readable_asset_count", 0)
        body = step.get("body_chars")
        parts = ["Initial request"]
        if body is not None:
            parts.append(f"body {body:,} chars")
        if n_assets:
            parts.append(f"{n_assets} asset(s)")
        tools = step.get("tools_enabled")
        if tools is False:
            parts.append("tools off")
        elif tools:
            reads = step.get("tool_reads_so_far", 0)
            parts.append(f"tools on ({reads} reads so far)")
        return " · ".join(parts)
    reads = step.get("tool_reads_so_far")
    ctx = step.get("message_count")
    parts = ["Continue request"]
    if ctx is not None:
        parts.append(f"{ctx} messages")
    if reads is not None:
        parts.append(f"{reads} reads so far")
    return " · ".join(parts)


def _blocks_llm_request(step: dict[str, Any]) -> list[TraceDisplayBlock]:
    blocks: list[TraceDisplayBlock] = []
    title = "Initial LLM request" if step.get("is_initial") else "Continue LLM request"
    blocks.append(TraceDisplayBlock(kind="heading", text=title))

    rows: list[TraceKvRow] = []
    if step.get("body_chars") is not None:
        rows.append(TraceKvRow(label="Body sent to LLM", value=f"{step['body_chars']:,} chars"))
    if step.get("tools_enabled") is not None:
        enabled = step["tools_enabled"]
        reads = step.get("tool_reads_so_far", 0)
        rows.append(
            TraceKvRow(
                label="Tools",
                value=f"enabled ({reads} read(s) so far)" if enabled else "disabled",
            )
        )
    if step.get("message_count") is not None:
        role_text = _role_counts_text(step.get("role_counts"))
        msg_val = str(step["message_count"])
        if role_text:
            msg_val = f"{msg_val} ({role_text})"
        rows.append(TraceKvRow(label="Messages in context", value=msg_val))
    if step.get("context_chars") is not None:
        rows.append(TraceKvRow(label="Context size", value=f"{step['context_chars']:,} chars"))
    if rows:
        blocks.append(TraceDisplayBlock(kind="kv", rows=rows))

    assets = step.get("readable_assets")
    if assets:
        blocks.append(
            TraceDisplayBlock(
                kind="list",
                title="Readable assets",
                items=[_readable_asset_line(a) for a in assets],
            )
        )
    return blocks


def _summary_llm_finish(step: dict[str, Any]) -> str:
    if step.get("finish_kind") == "tool_calls" or step.get("tool_call_count"):
        n = step.get("tool_call_count") or len(step.get("tool_calls") or [])
        names = ", ".join(tc.get("name", "?") for tc in (step.get("tool_calls") or []) if isinstance(tc, dict))
        return f"{n} tool call(s): {names or 'read_mail_attachment'}"
    preview = step.get("content_preview")
    match_data = _parse_match_json_loose(preview)
    if match_data is not None:
        return _summary_from_match_dict(match_data)
    if preview and not _looks_like_match_json(str(preview)):
        short = preview if len(preview) <= 120 else preview[:120] + "…"
        return short
    if step.get("content_chars") is not None:
        return f"Assistant message ({step['content_chars']:,} chars)"
    return "LLM response"


def _blocks_llm_finish(step: dict[str, Any]) -> list[TraceDisplayBlock]:
    blocks: list[TraceDisplayBlock] = [TraceDisplayBlock(kind="heading", text="LLM response")]
    tool_calls = step.get("tool_calls") or []
    if step.get("finish_kind") == "tool_calls" or tool_calls:
        items: list[str] = []
        for tc in tool_calls:
            if not isinstance(tc, dict):
                continue
            name = tc.get("name") or "tool"
            args_raw = tc.get("arguments")
            if args_raw:
                try:
                    args = json.loads(args_raw) if isinstance(args_raw, str) else args_raw
                    if isinstance(args, dict) and "index" in args:
                        items.append(f"{name}(index={args['index']})")
                    else:
                        items.append(name)
                except (json.JSONDecodeError, TypeError):
                    items.append(name)
            else:
                items.append(name)
        if items:
            blocks.append(TraceDisplayBlock(kind="list", title="Tool calls requested", items=items))
        return blocks

    preview = step.get("content_preview")
    match_data = _parse_match_json_loose(preview)
    if match_data is not None:
        blocks.extend(_blocks_from_match_dict(match_data))
        return blocks

    if preview and not _looks_like_match_json(str(preview)):
        blocks.append(TraceDisplayBlock(kind="preview", title="Assistant output", text=str(preview)))
    elif step.get("content_chars") is not None:
        blocks.append(
            TraceDisplayBlock(
                kind="kv",
                rows=[TraceKvRow(label="Output size", value=f"{step['content_chars']:,} chars")],
            )
        )
    return blocks


def _summary_tool_call(step: dict[str, Any]) -> str:
    tool = step.get("tool") or "tool"
    args = step.get("args") or {}
    if isinstance(args, dict) and args.get("index") is not None:
        return f"{tool}(index={args['index']})"
    return str(tool)


def _blocks_tool_call(step: dict[str, Any]) -> list[TraceDisplayBlock]:
    rows: list[TraceKvRow] = []
    if step.get("tool"):
        rows.append(TraceKvRow(label="Tool", value=str(step["tool"])))
    args = step.get("args") or {}
    if isinstance(args, dict) and args.get("index") is not None:
        rows.append(TraceKvRow(label="Asset index", value=str(args["index"])))
    return [
        TraceDisplayBlock(kind="heading", text="Tool call"),
        TraceDisplayBlock(kind="kv", rows=rows),
    ]


def _summary_tool_result(step: dict[str, Any]) -> str:
    parts: list[str] = []
    if step.get("index") is not None:
        parts.append(f"index={step['index']}")
    if step.get("filename"):
        parts.append(str(step["filename"]))
    if step.get("result_kind"):
        parts.append(str(step["result_kind"]))
    if step.get("content_chars") is not None:
        parts.append(f"{step['content_chars']} chars")
    if step.get("error"):
        parts.append(str(step["error"]))
    return " · ".join(parts) if parts else "tool result"


def _blocks_tool_result(step: dict[str, Any]) -> list[TraceDisplayBlock]:
    blocks: list[TraceDisplayBlock] = [TraceDisplayBlock(kind="heading", text="Tool result")]
    rows: list[TraceKvRow] = []
    if step.get("index") is not None:
        rows.append(TraceKvRow(label="Asset index", value=str(step["index"])))
    if step.get("asset_kind"):
        rows.append(TraceKvRow(label="Asset kind", value=str(step["asset_kind"])))
    if step.get("filename"):
        rows.append(TraceKvRow(label="Filename", value=str(step["filename"])))
    if step.get("content_type"):
        rows.append(TraceKvRow(label="Content type", value=str(step["content_type"])))
    if step.get("result_kind"):
        rows.append(TraceKvRow(label="Result kind", value=str(step["result_kind"])))
    image_kind = step.get("image_kind")
    if image_kind:
        route_target = "OCR" if image_kind == "document" else "vision"
        rows.append(TraceKvRow(label="Route", value=f"{image_kind} → {route_target}"))
    if step.get("image_classify_fallback"):
        rows.append(TraceKvRow(label="Classify fallback", value="yes"))
    if step.get("classify_elapsed_ms") is not None:
        rows.append(TraceKvRow(label="Classify time", value=f"{step['classify_elapsed_ms']} ms"))
    if step.get("vision_elapsed_ms") is not None:
        rows.append(TraceKvRow(label="Vision time", value=f"{step['vision_elapsed_ms']} ms"))
    if step.get("content_chars") is not None:
        rows.append(TraceKvRow(label="Content size", value=f"{step['content_chars']} chars"))
    if step.get("ocr_pages") is not None:
        total = step.get("ocr_pages_total")
        processed = step["ocr_pages"]
        if total is not None and total != processed:
            rows.append(TraceKvRow(label="OCR pages", value=f"{processed} / {total}"))
        else:
            rows.append(TraceKvRow(label="OCR pages", value=str(processed)))
    batches = step.get("ocr_batches")
    if batches is not None and int(batches) > 1:
        rows.append(TraceKvRow(label="OCR batches", value=str(batches)))
    if step.get("truncated"):
        rows.append(TraceKvRow(label="Truncated", value="yes"))
    if step.get("error"):
        rows.append(TraceKvRow(label="Error", value=str(step["error"])))
    if rows:
        blocks.append(TraceDisplayBlock(kind="kv", rows=rows))
    preview = step.get("content_preview")
    if preview:
        blocks.append(TraceDisplayBlock(kind="preview", title="Content preview", text=str(preview)))
    return blocks


def _summary_match_parse(step: dict[str, Any]) -> str:
    matched = step.get("matched")
    label = "yes" if matched is True else "no" if matched is False else "?"
    reasoning = step.get("reasoning") or ""
    if reasoning:
        short = reasoning if len(reasoning) <= 120 else reasoning[:120] + "…"
        return f"matched={label} — {short}"
    return f"matched={label}"


def _blocks_match_parse(step: dict[str, Any]) -> list[TraceDisplayBlock]:
    matched = step.get("matched")
    label = "Yes" if matched is True else "No" if matched is False else "Unknown"
    blocks: list[TraceDisplayBlock] = [
        TraceDisplayBlock(kind="heading", text="Match decision"),
        TraceDisplayBlock(kind="kv", rows=[TraceKvRow(label="Matched", value=label)]),
    ]
    reasoning = step.get("reasoning")
    if reasoning:
        blocks.append(TraceDisplayBlock(kind="preview", title="Reasoning", text=str(reasoning)))
    return blocks


def _summary_limit_hit(step: dict[str, Any]) -> str:
    return step.get("error") or "limit hit"


def _blocks_limit_hit(step: dict[str, Any]) -> list[TraceDisplayBlock]:
    err = step.get("error") or "limit hit"
    return [
        TraceDisplayBlock(kind="heading", text="Limit reached"),
        TraceDisplayBlock(kind="kv", rows=[TraceKvRow(label="Limit", value=str(err))]),
    ]


def _format_step(step: dict[str, Any]) -> TraceStepDisplay:
    step_type = step.get("type") or "unknown"
    formatters: dict[str, tuple[Any, Any]] = {
        "llm_request": (_summary_llm_request, _blocks_llm_request),
        "llm_finish": (_summary_llm_finish, _blocks_llm_finish),
        "tool_call": (_summary_tool_call, _blocks_tool_call),
        "tool_result": (_summary_tool_result, _blocks_tool_result),
        "match_parse": (_summary_match_parse, _blocks_match_parse),
        "limit_hit": (_summary_limit_hit, _blocks_limit_hit),
    }
    summary_fn, blocks_fn = formatters.get(step_type, (lambda s: str(step_type), lambda s: []))
    blocks = blocks_fn(step)
    elapsed = step.get("elapsed_ms")
    return TraceStepDisplay(
        seq=step.get("seq"),
        round=step.get("round"),
        type=step_type,
        summary=summary_fn(step),
        blocks=blocks,
        elapsed_ms=int(elapsed) if elapsed is not None else None,
    )


def format_match_trace_display(trace: dict[str, Any] | None) -> MatchTraceDisplay | None:
    """Build API-safe display model from stored match_trace JSON."""
    if not trace:
        return None
    steps_raw = trace.get("steps") or []
    steps = [_format_step(s) for s in steps_raw if isinstance(s, dict)]
    limits = trace.get("limits")
    return MatchTraceDisplay(
        attachments_enabled=bool(trace.get("attachments_enabled")),
        llm_model=trace.get("llm_model"),
        ocr_model=trace.get("ocr_model"),
        vision_model=trace.get("vision_model"),
        image_classify_model=trace.get("image_classify_model"),
        llm_rounds=int(trace.get("llm_rounds") or 0),
        tool_reads=int(trace.get("tool_reads") or 0),
        limits=limits if isinstance(limits, dict) else None,
        steps=steps,
    )
