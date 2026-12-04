"""Tests for rule prompt Jinja templates."""

from __future__ import annotations

from datetime import UTC, datetime

from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.prompts.loader import (
    RuleMatchUserPromptContext,
    render_image_classify_system,
    render_image_classify_user,
    render_image_describe,
    render_rule_match_system,
    render_rule_match_user,
)
from hysp_mail.rules.context.manifest import ReadableAsset
from hysp_mail.utils.snowflake import generate_snowflake_id


def _rule() -> EmailRule:
    return EmailRule(
        id=generate_snowflake_id(),
        name="R",
        prompt="summarize content",
        action="nop",
        position=0,
    )


def _msg() -> MailMessage:
    return MailMessage(
        id=generate_snowflake_id(),
        from_address="a@x.com",
        to_address="u@bizs.dev",
        subject="Hi",
        occurred_at=datetime.now(UTC),
    )


def test_render_system_includes_content_sufficiency():
    text = render_rule_match_system()
    assert "CONTENT SUFFICIENCY" in text
    assert "read_mail_attachment" in text
    assert "SECURITY RULES" in text
    assert '"matches"' in text


def test_render_user_includes_readable_assets():
    assets = [
        ReadableAsset(
            index=0,
            kind="file",
            filename="a.pdf",
            content_type="application/pdf",
            size=100,
            file_attachment_index=0,
        ),
        ReadableAsset(
            index=1,
            kind="inline",
            filename="shot.png",
            content_type="image/png",
            size=200,
            content_id="img@x",
        ),
    ]
    ctx = RuleMatchUserPromptContext(
        rule=_rule(),
        msg=_msg(),
        body="hello",
        assets=assets,
        has_readable_assets=True,
    )
    text = render_rule_match_user(ctx)
    assert "Readable assets (2)" in text
    assert "[0] file: a.pdf" in text
    assert "[1] inline: shot.png" in text
    assert "Gather sufficient content" in text
    assert "downloadable file attachments only" in text


def test_render_user_no_assets():
    ctx = RuleMatchUserPromptContext(
        rule=_rule(),
        msg=_msg(),
        body="plain",
        assets=[],
        has_readable_assets=False,
    )
    text = render_rule_match_user(ctx)
    assert "Readable assets (" not in text


def test_render_image_classify_prompts():
    system = render_image_classify_system()
    user = render_image_classify_user()
    assert "document" in system
    assert "non_document" in system
    assert '"image_kind"' in system
    assert "OUTPUT FORMAT" in system
    assert user.strip() == "Classify this image."


def test_render_image_describe_empty_defaults_english():
    prompt = render_image_describe("")
    assert "Write your description in English." in prompt
    assert "the text below" not in prompt


def test_render_image_describe_follows_rule_language():
    rule_text = "Si l'email contient une photo du produit, correspondre"
    prompt = render_image_describe(rule_text)
    assert "same language as the text below" in prompt
    assert rule_text in prompt
    assert "If the language is unclear, use English." in prompt
