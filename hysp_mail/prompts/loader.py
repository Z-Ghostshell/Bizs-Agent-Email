"""Jinja2 prompt templates for smart email rules."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.mail_message import MailMessage

if TYPE_CHECKING:
    from hysp_mail.rules.context.manifest import ReadableAsset

_PROMPTS_DIR = Path(__file__).resolve().parent


@lru_cache(maxsize=1)
def get_prompt_env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(_PROMPTS_DIR)),
        autoescape=select_autoescape(default=False),
        trim_blocks=True,
        lstrip_blocks=True,
    )


@dataclass(frozen=True)
class RuleMatchUserPromptContext:
    rule: EmailRule
    msg: MailMessage
    body: str
    assets: list[ReadableAsset]
    has_readable_assets: bool
    html_inline_note: str | None = None


def render_rule_match_system() -> str:
    env = get_prompt_env()
    return env.get_template("rule_match_system.jinja").render()


def render_rule_match_user(ctx: RuleMatchUserPromptContext) -> str:
    env = get_prompt_env()
    return env.get_template("rule_match_user.jinja").render(
        rule=ctx.rule,
        msg=ctx.msg,
        body=ctx.body,
        assets=ctx.assets,
        has_readable_assets=ctx.has_readable_assets,
        html_inline_note=ctx.html_inline_note,
    )


def render_image_classify_system() -> str:
    return get_prompt_env().get_template("image_classify.jinja").module.system_prompt()


def render_image_classify_user() -> str:
    return get_prompt_env().get_template("image_classify.jinja").module.user_prompt()


def render_image_describe(rule_prompt: str) -> str:
    env = get_prompt_env()
    return env.get_template("image_describe.jinja").render(
        rule_prompt=(rule_prompt or "").strip(),
    )


def render_template_for_test(name: str, **kwargs: Any) -> str:
    """Test helper: render any template by name."""
    env = get_prompt_env()
    return env.get_template(name).render(**kwargs)
