"""Assemble user prompt input for rule matching agent."""

from __future__ import annotations

from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.prompts.loader import RuleMatchUserPromptContext, render_rule_match_user
from hysp_mail.rules.context.manifest import ReadableAssetManifest


def build_rule_user_message(
    rule: EmailRule,
    msg: MailMessage,
    body: str,
    *,
    manifest: ReadableAssetManifest,
    html_inline_note: str | None = None,
) -> str:
    ctx = RuleMatchUserPromptContext(
        rule=rule,
        msg=msg,
        body=body,
        assets=manifest.assets,
        has_readable_assets=bool(manifest.assets),
        html_inline_note=html_inline_note,
    )
    return render_rule_match_user(ctx)
