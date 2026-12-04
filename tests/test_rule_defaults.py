"""Tests for smart rule model defaults."""

from __future__ import annotations

import pytest

from hysp_mail.config.settings import get_settings
from hysp_mail.rules.defaults import (
    DEFAULT_RULE_IMAGE_CLASSIFY_MODEL,
    DEFAULT_RULE_LLM_MODEL,
    DEFAULT_RULE_OCR_MODEL,
    DEFAULT_RULE_VISION_MODEL,
    resolve_rule_image_classify_model,
    resolve_rule_llm_model,
    resolve_rule_ocr_model,
    resolve_rule_vision_model,
)

_RULE_MODEL_ENV = (
    "RULES_LLM_MODEL",
    "RULES_OCR_MODEL",
    "RULES_VISION_MODEL",
    "RULES_IMAGE_CLASSIFY_MODEL",
)


@pytest.fixture(autouse=True)
def _clear_rule_model_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _RULE_MODEL_ENV:
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_defaults():
    assert DEFAULT_RULE_LLM_MODEL == "gpt-5.6-terra"
    assert DEFAULT_RULE_OCR_MODEL == "mistral-ocr-4-0"
    assert DEFAULT_RULE_VISION_MODEL == "gpt-5.6-terra"
    assert DEFAULT_RULE_IMAGE_CLASSIFY_MODEL == "gpt-5.6-luna"
    settings = get_settings()
    assert settings.RULES_LLM_MODEL == DEFAULT_RULE_LLM_MODEL
    assert settings.RULES_OCR_MODEL == DEFAULT_RULE_OCR_MODEL
    assert settings.RULES_VISION_MODEL == DEFAULT_RULE_VISION_MODEL
    assert settings.RULES_IMAGE_CLASSIFY_MODEL == DEFAULT_RULE_IMAGE_CLASSIFY_MODEL


def test_resolve_uses_rule_value():
    assert resolve_rule_llm_model("my-model") == "my-model"
    assert resolve_rule_ocr_model("my-ocr") == "my-ocr"
    assert resolve_rule_vision_model("my-vision") == "my-vision"
    assert resolve_rule_image_classify_model("my-classify") == "my-classify"


def test_resolve_falls_back():
    assert resolve_rule_llm_model(None) == DEFAULT_RULE_LLM_MODEL
    assert resolve_rule_llm_model("  ") == DEFAULT_RULE_LLM_MODEL
    assert resolve_rule_ocr_model(None) == DEFAULT_RULE_OCR_MODEL
    assert resolve_rule_vision_model(None) == DEFAULT_RULE_VISION_MODEL
    assert resolve_rule_image_classify_model(None) == DEFAULT_RULE_IMAGE_CLASSIFY_MODEL


def test_resolve_uses_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RULES_LLM_MODEL", "env-llm")
    monkeypatch.setenv("RULES_OCR_MODEL", "env-ocr")
    monkeypatch.setenv("RULES_VISION_MODEL", "env-vision")
    monkeypatch.setenv("RULES_IMAGE_CLASSIFY_MODEL", "env-classify")
    get_settings.cache_clear()
    assert resolve_rule_llm_model(None) == "env-llm"
    assert resolve_rule_ocr_model(None) == "env-ocr"
    assert resolve_rule_vision_model(None) == "env-vision"
    assert resolve_rule_image_classify_model(None) == "env-classify"
    assert resolve_rule_llm_model("rule-llm") == "rule-llm"


def test_resolve_ignores_blank_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RULES_LLM_MODEL", "  ")
    get_settings.cache_clear()
    assert resolve_rule_llm_model(None) == DEFAULT_RULE_LLM_MODEL
