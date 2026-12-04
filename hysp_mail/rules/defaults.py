"""Built-in defaults for smart rule LLM / OCR / vision models.

Override cluster-wide via env (Settings): ``RULES_LLM_MODEL``, ``RULES_OCR_MODEL``,
``RULES_VISION_MODEL``, ``RULES_IMAGE_CLASSIFY_MODEL``. Per-rule values still win
when set.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hysp_mail.config.settings import Settings

DEFAULT_RULE_LLM_MODEL = "gpt-5.6-terra"
DEFAULT_RULE_OCR_MODEL = "mistral-ocr-4-0"
DEFAULT_RULE_VISION_MODEL = "gpt-5.6-terra"
DEFAULT_RULE_IMAGE_CLASSIFY_MODEL = "gpt-5.6-luna"


def _settings() -> Settings:
    from hysp_mail.config.settings import get_settings

    return get_settings()


def _or_default(configured: str, fallback: str) -> str:
    value = (configured or "").strip()
    return value or fallback


def resolve_rule_llm_model(rule_llm_model: str | None) -> str:
    value = (rule_llm_model or "").strip()
    if value:
        return value
    return _or_default(_settings().RULES_LLM_MODEL, DEFAULT_RULE_LLM_MODEL)


def resolve_rule_ocr_model(rule_ocr_model: str | None) -> str:
    value = (rule_ocr_model or "").strip()
    if value:
        return value
    return _or_default(_settings().RULES_OCR_MODEL, DEFAULT_RULE_OCR_MODEL)


def resolve_rule_vision_model(rule_vision_model: str | None) -> str:
    value = (rule_vision_model or "").strip()
    if value:
        return value
    return _or_default(_settings().RULES_VISION_MODEL, DEFAULT_RULE_VISION_MODEL)


def resolve_rule_image_classify_model(rule_image_classify_model: str | None) -> str:
    value = (rule_image_classify_model or "").strip()
    if value:
        return value
    return _or_default(_settings().RULES_IMAGE_CLASSIFY_MODEL, DEFAULT_RULE_IMAGE_CLASSIFY_MODEL)
