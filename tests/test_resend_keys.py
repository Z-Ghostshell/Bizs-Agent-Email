"""Tests for per-domain Resend API key selection."""

from __future__ import annotations

import os

import pytest
from fastapi import HTTPException

from hysp_mail.config.settings import get_settings
from hysp_mail.features.mailing.resend_keys import _env_name, assert_no_env_collisions, make_resend_client_for, resend_api_key_for


@pytest.fixture(autouse=True)
def _clear_resend_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("RESEND_API_KEY"):
            monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_env_name_mapping() -> None:
    assert _env_name("bizs.dev") == "RESEND_API_KEY__BIZS_DEV"
    assert _env_name("hysp.org") == "RESEND_API_KEY__HYSP_ORG"
    assert _env_name("moe-team.com") == "RESEND_API_KEY__MOE_TEAM_COM"


def test_primary_domain_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEND_API_KEY", "default-key")
    monkeypatch.setenv("RESEND_API_KEY__BIZS_DEV", "bizs-override")
    get_settings.cache_clear()
    assert resend_api_key_for("alice@bizs.dev") == "bizs-override"


def test_primary_domain_fallback_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEND_API_KEY", "default-key")
    get_settings.cache_clear()
    assert resend_api_key_for("alice@bizs.dev") == "default-key"


def test_extra_domain_no_fallback_to_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", "hysp.org")
    monkeypatch.setenv("RESEND_API_KEY", "default-key")
    get_settings.cache_clear()
    assert resend_api_key_for("alice@hysp.org") is None


def test_extra_domain_uses_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", "hysp.org")
    monkeypatch.setenv("RESEND_API_KEY__HYSP_ORG", "hysp-key")
    get_settings.cache_clear()
    assert resend_api_key_for("alice@hysp.org") == "hysp-key"


def test_stray_angle_bracket_in_bare_address(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", "moe-team.com")
    monkeypatch.setenv("RESEND_API_KEY__MOE_TEAM_COM", "moe-key")
    get_settings.cache_clear()
    assert resend_api_key_for("support@moe-team.com>") == "moe-key"


def test_display_name_from_header_uses_email_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEND_API_KEY", "default-key")
    get_settings.cache_clear()
    assert resend_api_key_for("User <alice@bizs.dev>") == "default-key"


def test_address_without_at_uses_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEND_API_KEY", "default-key")
    get_settings.cache_clear()
    assert resend_api_key_for("noreply") == "default-key"


def test_make_resend_client_extra_domain_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", "hysp.org")
    get_settings.cache_clear()
    with pytest.raises(HTTPException) as exc:
        make_resend_client_for("alice@hysp.org")
    assert exc.value.status_code == 503
    assert "RESEND_API_KEY__HYSP_ORG" in exc.value.detail


def test_assert_no_env_collisions_raises() -> None:
    with pytest.raises(RuntimeError, match="collision"):
        assert_no_env_collisions({"moe-team.com", "moe.team.com"})
