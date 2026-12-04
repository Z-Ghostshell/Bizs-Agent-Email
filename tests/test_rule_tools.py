"""Tests for rule_tools (read_mail_attachment)."""

from __future__ import annotations

import json
from unittest.mock import patch

from hysp_mail.config.settings import Settings
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.rules.capabilities.read_attachment import (
    READ_MAIL_ATTACHMENT_TOOL,
    attachment_tools_enabled,
    execute_read_mail_attachment,
)
from hysp_mail.rules.context.manifest import ReadableAsset, ReadableAssetManifest
from hysp_mail.rules.defaults import (
    DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
    DEFAULT_RULE_OCR_MODEL,
    DEFAULT_RULE_VISION_MODEL,
)
from hysp_mail.utils.snowflake import generate_snowflake_id


def _manifest() -> ReadableAssetManifest:
    return ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="file",
                filename="note.txt",
                content_type="text/plain",
                size=5,
                file_attachment_index=0,
            )
        ]
    )


def test_attachment_tools_enabled():
    assert attachment_tools_enabled(_manifest()) is True
    assert attachment_tools_enabled(ReadableAssetManifest(assets=[])) is False


def test_read_mail_attachment_tool_schema():
    fn = READ_MAIL_ATTACHMENT_TOOL["function"]
    assert fn["name"] == "read_mail_attachment"
    assert "index" in fn["parameters"]["properties"]


@patch("hysp_mail.rules.capabilities.read_attachment.read_attachment_for_rule")
def test_execute_read_mail_attachment_success(mock_read):
    mock_read.return_value = {
        "index": 0,
        "filename": "note.txt",
        "content_type": "text/plain",
        "kind": "text",
        "content": "hello",
        "truncated": False,
        "asset_kind": "file",
    }
    inbound = MailMessage(id=generate_snowflake_id())
    settings = Settings()
    manifest = _manifest()

    summary, llm_json = execute_read_mail_attachment(
        '{"index": 0}',
        inbound=inbound,
        manifest=manifest,
        ocr_model=DEFAULT_RULE_OCR_MODEL,
        vision_model=DEFAULT_RULE_VISION_MODEL,
        image_classify_model=DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
        rule_prompt="match payment invoices",
        settings=settings,
    )

    assert summary["result_kind"] == "text"
    assert summary["asset_kind"] == "file"
    payload = json.loads(llm_json)
    assert payload["content"] == "hello"
    mock_read.assert_called_once_with(
        inbound,
        0,
        manifest=manifest,
        ocr_model=DEFAULT_RULE_OCR_MODEL,
        vision_model=DEFAULT_RULE_VISION_MODEL,
        image_classify_model=DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
        rule_prompt="match payment invoices",
        settings=settings,
    )


def test_execute_read_mail_attachment_invalid_args():
    inbound = MailMessage(id=generate_snowflake_id())
    settings = Settings()
    manifest = _manifest()

    summary, llm_json = execute_read_mail_attachment(
        "not-json",
        inbound=inbound,
        manifest=manifest,
        ocr_model=DEFAULT_RULE_OCR_MODEL,
        vision_model=DEFAULT_RULE_VISION_MODEL,
        image_classify_model=DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
        rule_prompt="",
        settings=settings,
    )

    assert summary["kind"] == "error"
    assert "invalid arguments" in summary["error"]
    assert "error" in json.loads(llm_json)
