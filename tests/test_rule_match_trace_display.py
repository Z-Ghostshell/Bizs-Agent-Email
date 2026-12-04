"""Tests for match_trace display DTO formatting."""

from __future__ import annotations

import json

from hysp_mail.rules.observability.trace_display import format_match_trace_display


def test_format_llm_request_initial():
    trace = {
        "attachments_enabled": True,
        "llm_rounds": 1,
        "tool_reads": 0,
        "llm_model": "gpt-test",
        "steps": [
            {
                "seq": 1,
                "type": "llm_request",
                "round": 1,
                "is_initial": True,
                "body_chars": 1240,
                "readable_asset_count": 1,
                "readable_assets": [
                    {
                        "index": 0,
                        "kind": "file",
                        "filename": "invoice.pdf",
                        "content_type": "application/pdf",
                        "size": 4096,
                    }
                ],
                "tools_enabled": True,
                "tool_reads_so_far": 0,
                "message_count": 2,
                "role_counts": {"system": 1, "user": 1},
                "context_chars": 15000,
            }
        ],
    }
    display = format_match_trace_display(trace)
    assert display is not None
    step = display.steps[0]
    assert "Initial request" in step.summary
    assert "1,240" in step.summary
    assert step.type == "llm_request"
    kinds = [b.kind for b in step.blocks]
    assert "heading" in kinds
    assert "kv" in kinds
    assert "list" in kinds
    asset_block = next(b for b in step.blocks if b.kind == "list")
    assert asset_block.items is not None
    assert "invoice.pdf" in asset_block.items[0]


def test_format_tool_result_preview_escapes_as_plain_text():
    xss = "<script>alert(1)</script>"
    trace = {
        "attachments_enabled": True,
        "llm_rounds": 2,
        "tool_reads": 1,
        "steps": [
            {
                "seq": 3,
                "type": "tool_result",
                "round": 1,
                "index": 0,
                "filename": xss,
                "content_preview": xss,
                "result_kind": "ocr_text",
                "content_chars": 10,
            }
        ],
    }
    display = format_match_trace_display(trace)
    step = display.steps[0]
    preview = next(b for b in step.blocks if b.kind == "preview")
    assert preview.text == xss
    kv = next(b for b in step.blocks if b.kind == "kv")
    filename_row = next(r for r in (kv.rows or []) if r.label == "Filename")
    assert filename_row.value == xss


def test_format_llm_finish_tool_calls_not_raw_json():
    trace = {
        "attachments_enabled": True,
        "llm_rounds": 1,
        "tool_reads": 0,
        "steps": [
            {
                "seq": 2,
                "type": "llm_finish",
                "round": 1,
                "finish_kind": "tool_calls",
                "tool_call_count": 1,
                "tool_calls": [{"name": "read_mail_attachment", "arguments": '{"index":0}'}],
            }
        ],
    }
    display = format_match_trace_display(trace)
    step = display.steps[0]
    assert "read_mail_attachment" in step.summary
    assert "tool_calls" not in step.summary.lower() or "read_mail_attachment" in step.summary
    lst = next(b for b in step.blocks if b.kind == "list")
    assert lst.items is not None
    assert "read_mail_attachment(index=0)" in lst.items[0]
    # No raw JSON blob in blocks
    for block in step.blocks:
        if block.kind == "preview":
            assert block.text is not None
            assert '"index"' not in block.text or "read_mail_attachment" in block.text


def test_format_llm_finish_message_match_json_not_raw():
    reasoning = "收件人是 hiram@bizs.dev，符合规则。"
    sendto = "这封邮件与人工智能技术相关。"
    content = json.dumps(
        {
            "matches": True,
            "reasoning": reasoning,
            "reply_text": None,
            "sendto_text": sendto,
            "sendto_subject": "Receive: Fwd: 资料文件",
        },
        ensure_ascii=False,
    )
    trace = {
        "attachments_enabled": True,
        "llm_rounds": 2,
        "tool_reads": 1,
        "steps": [
            {
                "seq": 6,
                "type": "llm_finish",
                "round": 2,
                "finish_kind": "message",
                "content_chars": len(content),
                "content_preview": content,
            }
        ],
    }
    display = format_match_trace_display(trace)
    step = display.steps[0]
    assert "matched=yes" in step.summary
    assert reasoning[:40] in step.summary
    assert '"matches"' not in step.summary
    kv = next(b for b in step.blocks if b.kind == "kv")
    matched_row = next(r for r in (kv.rows or []) if r.label == "Matched")
    assert matched_row.value == "Yes"
    reasoning_block = next(b for b in step.blocks if b.kind == "preview" and b.title == "Reasoning")
    assert reasoning_block.text == reasoning
    sendto_block = next(b for b in step.blocks if b.kind == "preview" and b.title == "Send-to summary")
    assert sendto_block.text == sendto
    for block in step.blocks:
        if block.kind == "preview":
            assert block.text is not None
            assert not block.text.strip().startswith("{")


def test_format_none_trace():
    assert format_match_trace_display(None) is None


def test_format_tool_result_image_route():
    trace = {
        "attachments_enabled": True,
        "llm_rounds": 2,
        "tool_reads": 1,
        "steps": [
            {
                "seq": 3,
                "type": "tool_result",
                "round": 1,
                "index": 0,
                "filename": "photo.jpg",
                "result_kind": "image_description",
                "content_chars": 120,
                "image_kind": "non_document",
                "image_classify_fallback": False,
                "classify_elapsed_ms": 40,
                "vision_elapsed_ms": 900,
            }
        ],
    }
    display = format_match_trace_display(trace)
    assert display is not None
    step = display.steps[0]
    assert "image_description" in step.summary
    kv = next(b for b in step.blocks if b.kind == "kv")
    route_row = next(r for r in (kv.rows or []) if r.label == "Route")
    assert route_row.value == "non_document → vision"
