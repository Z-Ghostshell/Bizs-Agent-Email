"""Collect per-step metadata for smart rule matching (stored in rule_execution_logs.match_trace)."""

from __future__ import annotations

from typing import Any, Literal

from hysp_mail.rules.context.manifest import ReadableAssetManifest

MatchTraceStepType = Literal[
    "llm_request",
    "llm_finish",
    "tool_call",
    "tool_result",
    "match_parse",
    "limit_hit",
]


def role_counts(messages: list[dict[str, Any]]) -> dict[str, int]:
    """Count chat messages by role."""
    counts: dict[str, int] = {}
    for msg in messages:
        role = str(msg.get("role") or "unknown")
        counts[role] = counts.get(role, 0) + 1
    return counts


def context_chars(messages: list[dict[str, Any]]) -> int:
    """Sum string content lengths in the message list (metadata only)."""
    total = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total += len(content)
    return total


def readable_assets_summary(manifest: ReadableAssetManifest) -> list[dict[str, Any]]:
    """Serializable readable asset metadata for match_trace."""
    return [
        {
            "index": a.index,
            "kind": a.kind,
            "filename": a.filename,
            "content_type": a.content_type,
            "size": a.size,
        }
        for a in manifest.assets
    ]


def llm_request_step_fields(
    *,
    messages: list[dict[str, Any]],
    round_num: int,
    body_chars: int,
    manifest: ReadableAssetManifest,
    tools_enabled: bool | None = None,
    tool_reads_so_far: int | None = None,
) -> dict[str, Any]:
    """Build metadata fields for an llm_request trace step."""
    fields: dict[str, Any] = {
        "type": "llm_request",
        "round": round_num,
        "is_initial": round_num == 1,
        "message_count": len(messages),
        "role_counts": role_counts(messages),
        "context_chars": context_chars(messages),
    }
    if round_num == 1:
        fields["body_chars"] = body_chars
        fields["readable_asset_count"] = len(manifest.assets)
        if manifest.assets:
            fields["readable_assets"] = readable_assets_summary(manifest)
    if tools_enabled is not None:
        fields["tools_enabled"] = tools_enabled
    if tool_reads_so_far is not None:
        fields["tool_reads_so_far"] = tool_reads_so_far
    return fields


class MatchTraceBuilder:
    def __init__(
        self,
        *,
        llm_model: str,
        attachments_enabled: bool,
        ocr_model: str | None,
        vision_model: str | None = None,
        image_classify_model: str | None = None,
        max_reads: int,
        max_rounds: int,
    ) -> None:
        self._llm_model = llm_model
        self._attachments_enabled = attachments_enabled
        self._ocr_model = ocr_model
        self._vision_model = vision_model
        self._image_classify_model = image_classify_model
        self._max_reads = max_reads
        self._max_rounds = max_rounds
        self._seq = 0
        self._steps: list[dict[str, Any]] = []

    def add_step(self, **fields: Any) -> None:
        self._seq += 1
        step: dict[str, Any] = {"seq": self._seq, **fields}
        self._steps.append(step)

    def finish(self, *, llm_rounds: int, tool_reads: int, limit_hit: str | None = None) -> dict[str, Any]:
        return {
            "attachments_enabled": self._attachments_enabled,
            "llm_model": self._llm_model,
            "ocr_model": self._ocr_model,
            "vision_model": self._vision_model,
            "image_classify_model": self._image_classify_model,
            "llm_rounds": llm_rounds,
            "tool_reads": tool_reads,
            "steps": self._steps,
            "limits": {
                "max_reads": self._max_reads,
                "max_rounds": self._max_rounds,
                "hit": limit_hit,
            },
        }


def format_match_action_detail(trace: dict[str, Any] | None, reasoning: str | None) -> str | None:
    """Human-readable prefix for action_detail."""
    parts: list[str] = []
    if trace and trace.get("attachments_enabled"):
        rounds = trace.get("llm_rounds", 0)
        reads = trace.get("tool_reads", 0)
        parts.append(f"matching: {rounds} rounds, {reads} reads")
        hit = (trace.get("limits") or {}).get("hit")
        if hit:
            parts.append(f"limit: {hit}")
    if reasoning:
        parts.append(reasoning)
    if not parts:
        return reasoning
    return "; ".join(parts)
