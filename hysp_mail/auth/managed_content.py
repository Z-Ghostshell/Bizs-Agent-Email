"""Independent Marketplace authority for the internal managed-content API.

A bms_ credential identifies the transport caller only. Content requires a second,
short-lived signed assertion from the Marketplace authorization boundary. Mail has
no grant database: the issuer must check the *current* beneficiary-issued grant and
revision before signing each request. Revocation of a previously signed assertion
is bounded by its 60-second lifetime (unless the resource/epoch is sealed first).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from hysp_mail.auth.deps import security
from hysp_mail.auth.managed_service import ManagedServicePrincipal, require_managed_service_identity
from hysp_mail.config.settings import get_settings
from hysp_mail.features.managed_mail.policy import CONTENT_EXPORT_SCOPE, CONTENT_READ_SCOPE, CONTENT_SEND_SCOPE, CONTENT_STATUS_SCOPE

MAX_ASSERTION_SECONDS = 60
# Signed Marketplace *grant* scopes and independently checked Mail bms_ scopes
# deliberately use distinct namespaces. The latter alone never authorizes content.
_CONTENT_OPERATIONS = {
    "inbox.list/v1": ("mail:read", CONTENT_READ_SCOPE),
    "message.get/v1": ("mail:read", CONTENT_READ_SCOPE),
    "thread.list/v1": ("mail:read", CONTENT_READ_SCOPE),
    "thread.get/v1": ("mail:read", CONTENT_READ_SCOPE),
    "message.mark/v1": ("mail:status:write", CONTENT_STATUS_SCOPE),
    "message.send/v1": ("mail:send", CONTENT_SEND_SCOPE),
    "message.reply/v1": ("mail:send", CONTENT_SEND_SCOPE),
    "mailbox.export/v1": ("mail:export", CONTENT_EXPORT_SCOPE),
}
_FIELDS = frozenset(
    {
        "iss",
        "aud",
        "sub",
        "subject_kind",
        "beneficiary_ref",
        "organization_ref",
        "platform_resource_ref",
        "resource_id",
        "epoch_id",
        "service_identity_id",
        "operation",
        "scope",
        "grant_revision",
        "iat",
        "exp",
    }
)


def _deny() -> None:
    raise HTTPException(status_code=401, detail="Invalid Marketplace assertion")


def _key(value: str) -> bytes:
    # No development fallback; a too-short key is not an enabled key.
    key = value.encode("utf-8")
    if len(key) < 32 or not value.strip() or value.startswith(("bms_", "bk_")):
        raise HTTPException(status_code=503, detail="Managed content signing is not configured")
    return key


def signing_keys() -> tuple[bytes, bytes]:
    settings = get_settings()
    assertion_key = _key(settings.MANAGED_CONTENT_ASSERTION_HMAC_KEY)
    cursor_key = _key(settings.MANAGED_CONTENT_CURSOR_HMAC_KEY)
    if hmac.compare_digest(assertion_key, cursor_key):
        raise HTTPException(status_code=503, detail="Managed content signing is not configured")
    return assertion_key, cursor_key


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    if not value or len(value) > 8192 or any(ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for ch in value):
        raise ValueError("Invalid token")
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if _encode(raw) != value:
        raise ValueError("Invalid token encoding")
    return raw


def sign_payload(payload: dict[str, Any], key: bytes) -> str:
    """Canonical compact v1 token; issuer uses a separate process/key store."""
    body = _encode(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii"))
    signed = f"v1.{body}".encode("ascii")
    return f"v1.{body}.{_encode(hmac.digest(key, signed, 'sha256'))}"


def verify_payload(token: str, key: bytes) -> dict[str, Any]:
    try:
        if len(token) > 8192:
            raise ValueError("Oversized token")
        version, body, mac = token.split(".")
        if version != "v1" or not hmac.compare_digest(hmac.digest(key, f"v1.{body}".encode("ascii"), "sha256"), _decode(mac)):
            raise ValueError("Invalid signature")
        decoded = json.loads(_decode(body))
        if not isinstance(decoded, dict):
            raise ValueError("Invalid claims")
        return decoded
    except (UnicodeError, ValueError, TypeError, base64.binascii.Error) as exc:
        raise ValueError("Invalid signed token") from exc


def _decimal(value: object) -> int:
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or not value or value != str(int(value)):
        raise ValueError("Invalid decimal identifier")
    parsed = int(value)
    if parsed <= 0 or parsed > 2**63 - 1:
        raise ValueError("Invalid decimal identifier")
    return parsed


@dataclass(frozen=True)
class MarketplaceAssertion:
    subject: str
    subject_kind: str
    beneficiary_ref: str
    organization_ref: str
    platform_resource_ref: str
    resource_id: int
    epoch_id: int
    service_identity_id: int
    operation: str
    scope: str
    grant_revision: int
    expires_at: int


def verify_assertion(token: str | None, principal: ManagedServicePrincipal, *, operation: str) -> MarketplaceAssertion:
    key, _ = signing_keys()
    if not token:
        _deny()
    try:
        data = verify_payload(token, key)
        settings = get_settings()
        now = int(datetime.now(UTC).timestamp())
        if (
            data.keys() != _FIELDS
            or not settings.MANAGED_CONTENT_ASSERTION_ISSUER
            or not settings.MANAGED_CONTENT_ASSERTION_AUDIENCE
            or data["iss"] != settings.MANAGED_CONTENT_ASSERTION_ISSUER
            or data["aud"] != settings.MANAGED_CONTENT_ASSERTION_AUDIENCE
            or data["operation"] != operation
            or data["scope"] != _CONTENT_OPERATIONS[operation][0]
            or type(data["iat"]) is not int
            or type(data["exp"]) is not int
            or data["iat"] > now
            or data["exp"] <= now
            or data["exp"] <= data["iat"]
            or data["exp"] - data["iat"] > MAX_ASSERTION_SECONDS
            or type(data["grant_revision"]) is not int
            or data["grant_revision"] < 1
        ):
            raise ValueError("Invalid assertion claims")
        for name in ("iss", "aud", "sub", "beneficiary_ref", "organization_ref", "platform_resource_ref"):
            if not isinstance(data[name], str) or not 1 <= len(data[name]) <= 255 or not data[name].strip():
                raise ValueError("Invalid assertion binding")
        if data["subject_kind"] not in {"beneficiary", "agent"} or data["subject_kind"] == "beneficiary" and data["sub"] != data["beneficiary_ref"]:
            raise ValueError("Invalid subject")
        result = MarketplaceAssertion(
            subject=data["sub"],
            subject_kind=data["subject_kind"],
            beneficiary_ref=data["beneficiary_ref"],
            organization_ref=data["organization_ref"],
            platform_resource_ref=data["platform_resource_ref"],
            resource_id=_decimal(data["resource_id"]),
            epoch_id=_decimal(data["epoch_id"]),
            service_identity_id=_decimal(data["service_identity_id"]),
            operation=operation,
            scope=data["scope"],
            grant_revision=data["grant_revision"],
            expires_at=data["exp"],
        )
        if result.service_identity_id != principal.identity_id or _CONTENT_OPERATIONS[operation][1] not in principal.scopes:
            raise ValueError("Caller not authorized for asserted operation")
        return result
    except (ValueError, TypeError, KeyError, OverflowError):
        _deny()


_service_principal = Depends(require_managed_service_identity)
_credentials = Depends(security)


def require_content_principal(
    principal: ManagedServicePrincipal = _service_principal,
    credentials: HTTPAuthorizationCredentials | None = _credentials,
) -> ManagedServicePrincipal:
    if credentials is None or not credentials.credentials.startswith("bms_"):
        raise HTTPException(status_code=401, detail="Invalid service credential")
    return principal


_content_principal = Depends(require_content_principal)


def require_marketplace_assertion(
    principal: ManagedServicePrincipal = _content_principal,
    x_marketplace_assertion: str | None = Header(default=None, alias="X-Marketplace-Assertion"),
) -> tuple[ManagedServicePrincipal, str | None]:
    """Resolve transport identity; verify endpoint-specific operation in each handler."""
    return principal, x_marketplace_assertion


def filter_hash(filters: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(filters, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
