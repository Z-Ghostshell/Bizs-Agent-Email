"""Per-domain Resend API key selection from environment variables."""

from __future__ import annotations

import os

from fastapi import HTTPException

from hysp_mail.config.settings import get_settings
from hysp_mail.protocol.addressing import normalize_mail_address
from resend_client.client import ResendClient


def _env_name(domain: str) -> str:
    return "RESEND_API_KEY__" + domain.upper().replace(".", "_").replace("-", "_")


def _domain_from_from_address(from_address: str) -> str:
    """Extract domain from a From header or bare address."""
    email = normalize_mail_address(from_address)
    if "@" not in email:
        return ""
    return email.rsplit("@", 1)[-1]


def resend_api_key_for(from_address: str) -> str | None:
    """Pick Resend API key based on sender domain.

    - Primary domain (== MAIL_GROUP_DOMAIN): RESEND_API_KEY__<DOMAIN> override,
      fall back to RESEND_API_KEY.
    - Extra domain: RESEND_API_KEY__<DOMAIN> ONLY; no fallback to RESEND_API_KEY.
    - Address without "@": RESEND_API_KEY (legacy/system).
    """
    settings = get_settings()
    domain = _domain_from_from_address(from_address)
    if not domain:
        return settings.RESEND_API_KEY or None
    override = os.environ.get(_env_name(domain), "").strip()
    if domain == settings.primary_domain():
        return override or (settings.RESEND_API_KEY or None)
    return override or None


def make_resend_client_for(from_address: str) -> ResendClient:
    key = resend_api_key_for(from_address)
    if not key:
        settings = get_settings()
        domain = _domain_from_from_address(from_address)
        if domain and domain != settings.primary_domain():
            raise HTTPException(
                status_code=503,
                detail=f"No Resend API key configured for domain '{domain}' (set {_env_name(domain)})",
            )
        raise HTTPException(status_code=503, detail="Outbound email is not configured (RESEND_API_KEY)")
    return ResendClient(api_key=key)


def assert_no_env_collisions(domains: set[str]) -> None:
    seen: dict[str, str] = {}
    for d in domains:
        k = _env_name(d)
        if k in seen and seen[k] != d:
            raise RuntimeError(f"RESEND_API_KEY env name collision: {seen[k]} and {d} both map to {k}")
        seen[k] = d
