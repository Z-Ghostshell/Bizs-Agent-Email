"""Fenced delivery of Mail's transactional, content-free outbox to Marketplace."""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlsplit

import httpx

from hysp_mail.config.settings import Settings
from hysp_mail.database.connection import get_db_session
from hysp_mail.features.managed_mail.outbox import claim_facts, complete_fact

_EVENT_PATH = "/internal/managed-mail/events"
_SIGNING_DOMAIN = b"bizs-managed-mail-event-v1\0"
_LEASE = timedelta(minutes=2)


@dataclass(frozen=True)
class PublishResult:
    claimed: int
    published: int
    pending: int


def _destination(settings: Settings) -> tuple[str, bytes]:
    origin = settings.MANAGED_MAIL_EVENT_MARKETPLACE_ORIGIN
    try:
        parsed = urlsplit(origin)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid Marketplace event origin") from exc
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    # A dev deployment may publish to the platform Service. Production stays HTTPS-only.
    in_cluster = (
        settings.ENVIRONMENT != "production"
        and parsed.hostname is not None
        and parsed.hostname.startswith("bizs-platform-backend")
        and parsed.hostname.endswith(".bizs.svc.cluster.local")
    )
    if port is not None and port <= 0:
        raise ValueError("Invalid Marketplace event port")
    private_http = settings.ENVIRONMENT != "production" and parsed.scheme == "http" and (local or in_cluster)
    if (
        (parsed.scheme != "https" and not private_http)
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or not origin.endswith(parsed.netloc)
        or (parsed.scheme == "http" and not (local or in_cluster))
    ):
        raise ValueError("Mail event delivery requires a fixed HTTPS Marketplace origin")
    key = settings.MANAGED_MAIL_EVENT_HMAC_KEY
    if not key or len(key) < 32 or key in {settings.MANAGED_CONTENT_ASSERTION_HMAC_KEY, settings.ADMIN_API_KEY}:
        raise ValueError("Dedicated Mail event delivery key is not configured")
    return origin + _EVENT_PATH, key.encode("utf-8")


def publish_once(settings: Settings, *, limit: int = 50, client: httpx.Client | None = None) -> PublishResult:
    """Claim and commit first; each HTTP call occurs outside the Mail transaction.

    Failed and ambiguous responses remain unacknowledged for lease-expiry retry.
    A bounded external runner must schedule this repeatedly in production.
    """
    url, key = _destination(settings)
    with get_db_session() as db:
        facts = claim_facts(db, limit=limit, lease=_LEASE)
    published = 0
    transport = client or httpx.Client(timeout=httpx.Timeout(connect=3, read=10, write=3, pool=3), follow_redirects=False)
    try:
        for event_id, token, attempt, payload in facts:
            raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
            signature = hmac.new(key, _SIGNING_DOMAIN + raw, hashlib.sha256).hexdigest()
            try:
                response = transport.post(url, content=raw, headers={"Content-Type": "application/json", "X-Mail-Event-Signature": signature})
                if response.status_code != 200:
                    continue
                # 200 must be from the authenticated fixed receiver, not a redirect
                # or generic edge success. A non-JSON/error response is ambiguous.
                acknowledgement = response.json()
                if not isinstance(acknowledgement, dict) or acknowledgement.get("status") not in {"received", "already_received"}:
                    continue
                with get_db_session() as db:
                    if complete_fact(db, event_id=event_id, token=token, attempt=attempt):
                        published += 1
            except (httpx.HTTPError, ValueError, TypeError):
                continue
    finally:
        if client is None:
            transport.close()
    return PublishResult(claimed=len(facts), published=published, pending=len(facts) - published)
