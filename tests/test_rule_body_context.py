"""Tests for rule_body_context."""

from __future__ import annotations

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.rules.context.body import build_rule_body_context
from hysp_mail.rules.context.manifest import ReadableAsset, ReadableAssetManifest
from hysp_mail.utils.snowflake import generate_snowflake_id


def test_text_body_with_inline_note():
    manifest = ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="inline",
                filename="x.png",
                content_type="image/png",
                size=1,
                content_id="a@b",
            )
        ]
    )
    inbound = MailMessage(
        id=generate_snowflake_id(),
        text_body="short text",
        html_body='<img src="cid:a@b">',
    )
    body, note = build_rule_body_context(inbound, manifest)
    assert body == "short text"
    assert note is not None
    assert "readable assets" in note.lower()


def test_html_only_strips_data_urls():
    manifest = ReadableAssetManifest(assets=[])
    html = '<p>Hi</p><img src="data:image/png;base64,QUJD">'
    inbound = MailMessage(id=generate_snowflake_id(), html_body=html)
    body, note = build_rule_body_context(inbound, manifest)
    assert "data:image" not in body
    assert "[embedded image removed]" in body
    assert note is None


def test_html_only_with_inline_manifest_adds_note():
    manifest = ReadableAssetManifest(
        assets=[
            ReadableAsset(
                index=0,
                kind="inline",
                filename="cover.png",
                content_type="image/png",
                size=4,
                content_id="logo@x",
            )
        ]
    )
    html = '<p>Hi</p><img src="data:image/png;base64,QUJD">'
    inbound = MailMessage(id=generate_snowflake_id(), html_body=html)
    body, note = build_rule_body_context(inbound, manifest)
    assert "[embedded image removed]" in body
    assert note is not None
    assert "readable assets" in note.lower()
