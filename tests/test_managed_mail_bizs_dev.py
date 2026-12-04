"""Dev domain configuration does not quarantine ordinary address-prefix mail."""

from __future__ import annotations

import pytest

from hysp_mail.config.settings import Settings, get_settings
from hysp_mail.features.maintenance.jobs.legacy_fence import is_reserved_mail_namespace
from hysp_mail.features.managed_mail.outbound import _allowlist_accepts
from hysp_mail.features.managed_mail.policy import MANAGED_MAIL_DOMAIN, managed_mail_domain, reserved_mail_domains
from hysp_mail.features.managed_mail.publish_events import _destination


def test_address_prefixes_stay_ordinary_mail_when_the_customer_domain_changes(monkeypatch):
    monkeypatch.setenv("MANAGED_MAIL_DOMAIN", "bizs.dev")
    get_settings.cache_clear()
    try:
        assert managed_mail_domain() == "bizs.dev"
        assert MANAGED_MAIL_DOMAIN == "bizs.app"
        assert reserved_mail_domains() == frozenset()
        assert is_reserved_mail_namespace("managed/1/2/inbound/3.eml")
        assert not is_reserved_mail_namespace("bizs.app/hiram/old.eml")
        assert not is_reserved_mail_namespace("outbound/bizs.app/hiram/old.eml")
        assert not is_reserved_mail_namespace("bizs.dev/hiram/2026-10-07/sender/1/subject.eml")
        assert not is_reserved_mail_namespace("outbound/bizs.dev/hiram/2026-10-07/recipient/1/subject.eml")
    finally:
        get_settings.cache_clear()


def test_empty_allowlist_rejects_every_recipient(monkeypatch):
    monkeypatch.setenv("MANAGED_MAIL_RECIPIENT_ALLOWLIST", "")
    get_settings.cache_clear()
    try:
        assert _allowlist_accepts("person@example.com") is False
    finally:
        get_settings.cache_clear()


def test_dev_publisher_can_reach_only_the_platform_service():
    key = "dedicated-mail-event-key-32-characters"
    allowed = Settings(
        ENVIRONMENT="development",
        MANAGED_MAIL_EVENT_MARKETPLACE_ORIGIN="http://bizs-platform-backend-dev.bizs.svc.cluster.local:8041",
        MANAGED_MAIL_EVENT_HMAC_KEY=key,
        MANAGED_CONTENT_ASSERTION_HMAC_KEY="different-assertion-key-32-characters",
        ADMIN_API_KEY="different-admin-key",
    )
    url, _ = _destination(allowed)
    assert url == "http://bizs-platform-backend-dev.bizs.svc.cluster.local:8041/internal/managed-mail/events"
    blocked = Settings(
        ENVIRONMENT="production",
        MANAGED_MAIL_EVENT_MARKETPLACE_ORIGIN="http://bizs-platform-backend-dev.bizs.svc.cluster.local:8041",
        MANAGED_MAIL_EVENT_HMAC_KEY=key,
        MANAGED_CONTENT_ASSERTION_HMAC_KEY="different-assertion-key-32-characters",
        ADMIN_API_KEY="different-admin-key",
    )
    with pytest.raises(ValueError):
        _destination(blocked)
