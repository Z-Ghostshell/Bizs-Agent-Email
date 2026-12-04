"""Shared size limits for mail body storage and smart-rule LLM context."""

from __future__ import annotations

MAX_MAIL_BODY_CHARS = 1_000_000
DEFAULT_BODY_CONTEXT_CHARS = 200_000
DEFAULT_ATTACHMENT_TEXT_MAX_CHARS = 200_000
OCR_MAX_PAGES_PER_REQUEST = 30

# Outbound compose/reply attachments (sum of decoded file bytes).
MAX_COMPOSE_ATTACHMENTS_TOTAL_BYTES = 20 * 1024 * 1024
MAX_COMPOSE_ATTACHMENT_COUNT = 20
