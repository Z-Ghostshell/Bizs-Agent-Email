"""Domain models for smart rule matching."""

from __future__ import annotations

from pydantic import BaseModel


class RuleMatchResult(BaseModel):
    matches: bool
    reasoning: str = ""
    reply_text: str | None = None
    sendto_text: str | None = None
    sendto_subject: str | None = None
