"""Smart email rules domain (Agent layers: context, agent, capabilities, observability, workflow)."""

from hysp_mail.rules.agent.loop import evaluate_rule_match
from hysp_mail.rules.context.prompt_input import build_rule_user_message
from hysp_mail.rules.models import RuleMatchResult
from hysp_mail.rules.observability.trace_display import format_match_trace_display
from hysp_mail.rules.workflow.engine import (
    evaluate_rules_for_message,
    replay_rule_match_dry_run,
    truncate_llm_raw,
)

__all__ = [
    "RuleMatchResult",
    "build_rule_user_message",
    "evaluate_rule_match",
    "evaluate_rules_for_message",
    "format_match_trace_display",
    "replay_rule_match_dry_run",
    "truncate_llm_raw",
]
