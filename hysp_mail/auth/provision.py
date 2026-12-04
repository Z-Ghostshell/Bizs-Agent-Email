"""Server-to-server auth for mailbox provisioning (bizs-app)."""

from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, status

from hysp_mail.config.settings import get_settings


def require_provision_api_key(x_api_key: str | None = Header(default=None, alias="X-Api-Key")) -> None:
    settings = get_settings()
    expected = settings.EXT_PROVISION_API_KEY or settings.ADMIN_API_KEY
    if not expected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Provisioning API key not configured")
    if x_api_key is None or not hmac.compare_digest(x_api_key, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")
