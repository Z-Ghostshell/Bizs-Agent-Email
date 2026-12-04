"""Tests for rule_match_llm (tool loop and match_trace)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from hysp_mail.config.settings import Settings
from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.rules.agent.loop import evaluate_rule_match
from hysp_mail.rules.context.manifest import ReadableAsset, ReadableAssetManifest
from hysp_mail.rules.context.prompt_input import build_rule_user_message
from hysp_mail.rules.defaults import (
    DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
    DEFAULT_RULE_OCR_MODEL,
    DEFAULT_RULE_VISION_MODEL,
)
from hysp_mail.rules.models import RuleMatchResult
from hysp_mail.utils.snowflake import generate_snowflake_id


def _rule() -> EmailRule:
    return EmailRule(
        id=generate_snowflake_id(),
        name="Invoices",
        prompt="payment invoice",
        action="nop",
        position=0,
    )


def _inbound(*, with_attachment: bool = False) -> MailMessage:
    meta = [{"filename": "invoice.pdf", "content_type": "application/pdf", "size": 100}]
    return MailMessage(
        id=generate_snowflake_id(),
        from_address="a@x.com",
        to_address="u@bizs.dev",
        subject="Bill",
        has_attachments=with_attachment,
        attachment_meta=meta if with_attachment else None,
    )


def _file_manifest() -> ReadableAssetManifest:
    return ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="file",
                filename="invoice.pdf",
                content_type="application/pdf",
                size=100,
                file_attachment_index=0,
            )
        ]
    )


def test_build_user_message_includes_readable_assets():
    msg = _inbound(with_attachment=True)
    text = build_rule_user_message(_rule(), msg, "body text", manifest=_file_manifest())
    assert "Readable assets (1)" in text
    assert "[0] file: invoice.pdf" in text
    assert "read_mail_attachment" in text


def test_build_user_message_no_assets():
    msg = _inbound(with_attachment=False)
    text = build_rule_user_message(_rule(), msg, "body", manifest=ReadableAssetManifest(assets=[]))
    assert "Readable assets (" not in text


@patch("hysp_mail.rules.agent.loop.call_llm")
def test_evaluate_no_assets_single_llm_call(mock_llm):
    mock_llm.return_value = RuleMatchResult(matches=False, reasoning="no")
    rule = _rule()
    inbound = _inbound(with_attachment=False)
    settings = Settings()
    manifest = ReadableAssetManifest(assets=[])

    result, trace = evaluate_rule_match(
        rule,
        inbound,
        "hello",
        manifest=manifest,
        model_id="gpt-test",
        ocr_model=DEFAULT_RULE_OCR_MODEL,
        vision_model=DEFAULT_RULE_VISION_MODEL,
        image_classify_model=DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
        settings=settings,
        match_result_type=RuleMatchResult,
    )

    assert result.matches is False
    assert trace["attachments_enabled"] is False
    assert trace["llm_rounds"] == 1
    req = next(s for s in trace["steps"] if s["type"] == "llm_request")
    assert req.get("is_initial") is True
    assert req.get("body_chars") == len("hello")
    assert req.get("role_counts") == {"system": 1, "user": 1}
    mock_llm.assert_called_once()
    assert mock_llm.call_args.kwargs["max_output_tokens"] == settings.RULES_MATCH_MAX_OUTPUT_TOKENS


def _tool_call_message(tc_id: str, index: int) -> MagicMock:
    tc = MagicMock()
    tc.id = tc_id
    tc.function.name = "read_mail_attachment"
    tc.function.arguments = json.dumps({"index": index})
    msg = MagicMock()
    msg.tool_calls = [tc]
    msg.content = None
    return msg


def _text_message(content: str) -> MagicMock:
    msg = MagicMock()
    msg.tool_calls = None
    msg.content = content
    return msg


@patch("hysp_mail.rules.capabilities.read_attachment.read_attachment_for_rule")
@patch("hysp_mail.rules.agent.loop.get_hysp_openai_client")
def test_evaluate_with_attachment_tool_loop(mock_client_factory, mock_read):
    mock_read.return_value = {
        "index": 0,
        "filename": "invoice.pdf",
        "content_type": "application/pdf",
        "kind": "ocr_text",
        "content": "Invoice total $500",
        "truncated": False,
        "ocr_pages": 1,
        "ocr_elapsed_ms": 10,
        "asset_kind": "file",
    }

    resp1 = MagicMock()
    resp1.choices = [MagicMock(message=_tool_call_message("tc1", 0))]
    final_json = json.dumps(
        {
            "matches": True,
            "reasoning": "invoice in PDF",
            "reply_text": None,
            "sendto_text": None,
            "sendto_subject": None,
        }
    )
    resp2 = MagicMock()
    resp2.choices = [MagicMock(message=_text_message(final_json))]

    client = MagicMock()
    client.chat.completions.create.side_effect = [resp1, resp2]
    mock_client_factory.return_value = client

    rule = _rule()
    inbound = _inbound(with_attachment=True)
    settings = Settings()

    result, trace = evaluate_rule_match(
        rule,
        inbound,
        "see attachment",
        manifest=_file_manifest(),
        model_id="gpt-test",
        ocr_model=DEFAULT_RULE_OCR_MODEL,
        vision_model=DEFAULT_RULE_VISION_MODEL,
        image_classify_model=DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
        settings=settings,
        match_result_type=RuleMatchResult,
    )

    assert result.matches is True
    assert trace["attachments_enabled"] is True
    assert trace["tool_reads"] == 1
    llm_req = next(s for s in trace["steps"] if s["type"] == "llm_request")
    assert llm_req.get("readable_asset_count") == 1
    assert llm_req.get("readable_assets")[0]["filename"] == "invoice.pdf"
    tool_result = next(s for s in trace["steps"] if s["type"] == "tool_result")
    assert tool_result.get("asset_kind") == "file"
    assert tool_result.get("content_preview") == "Invoice total $500"
    llm_finish = next(s for s in trace["steps"] if s["type"] == "llm_finish" and s.get("finish_kind") == "tool_calls")
    assert llm_finish.get("tool_call_count") == 1
    match_parse = next(s for s in trace["steps"] if s["type"] == "match_parse")
    assert match_parse.get("matched") is True
    for call in client.chat.completions.create.call_args_list:
        assert call.kwargs["max_completion_tokens"] == settings.RULES_MATCH_MAX_OUTPUT_TOKENS


@patch("hysp_mail.rules.agent.loop.get_hysp_openai_client")
def test_evaluate_limit_hit_max_rounds(mock_client_factory):
    tool_resp = MagicMock()
    tool_resp.choices = [MagicMock(message=_tool_call_message("tc", 0))]

    client = MagicMock()
    client.chat.completions.create.return_value = tool_resp
    parsed = RuleMatchResult(matches=False, reasoning="gave up")
    parse_resp = MagicMock()
    parse_resp.choices = [MagicMock(message=MagicMock(parsed=parsed, content=None))]
    client.chat.completions.parse.return_value = parse_resp
    mock_client_factory.return_value = client

    rule = _rule()
    inbound = _inbound(with_attachment=True)
    settings = Settings(RULES_TOOL_MAX_ROUNDS=1)

    with patch("hysp_mail.rules.capabilities.read_attachment.read_attachment_for_rule") as mock_read:
        mock_read.return_value = {
            "index": 0,
            "filename": "a.pdf",
            "content_type": "application/pdf",
            "kind": "ocr_text",
            "content": "x",
            "truncated": False,
            "asset_kind": "file",
        }
        result, trace = evaluate_rule_match(
            rule,
            inbound,
            "body",
            manifest=_file_manifest(),
            model_id="gpt-test",
            ocr_model=DEFAULT_RULE_OCR_MODEL,
            vision_model=DEFAULT_RULE_VISION_MODEL,
            image_classify_model=DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
            settings=settings,
            match_result_type=RuleMatchResult,
        )

    assert result.matches is False
    assert trace["limits"]["hit"] == "max_rounds"
    assert client.chat.completions.parse.call_args.kwargs["max_completion_tokens"] == settings.RULES_MATCH_MAX_OUTPUT_TOKENS
