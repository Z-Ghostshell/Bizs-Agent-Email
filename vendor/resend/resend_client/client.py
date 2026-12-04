"""Resend API client for sending transactional email."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)

RESEND_API_URL = "https://api.resend.com"


@dataclass
class SendResult:
    """Result from sending an email via Resend."""

    resend_id: str
    message_id: str | None = None


class ResendClient:
    """Thin wrapper around the Resend REST API for sending email."""

    def __init__(self, api_key: str | None = None, *, timeout: float = 30.0):
        self._api_key = api_key or os.getenv("RESEND_API_KEY", "")
        if not self._api_key:
            raise ValueError("Resend API key is required (pass api_key or set RESEND_API_KEY)")
        self._timeout = timeout

    def send_email(
        self,
        *,
        from_addr: str,
        to: str | list[str],
        subject: str,
        text: str | None = None,
        html: str | None = None,
        reply_to: str | None = None,
        headers: dict[str, str] | None = None,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        attachments: list[dict[str, str]] | None = None,
        idempotency_key: str | None = None,
    ) -> SendResult:
        """Send an email via the Resend API.

        Returns a SendResult with the Resend ID and (when available) the
        Message-ID assigned by Resend.
        """
        to_list = [to] if isinstance(to, str) else to
        payload: dict = {
            "from": from_addr,
            "to": to_list,
            "subject": subject,
        }
        if text:
            payload["text"] = text
        if html:
            payload["html"] = html
        if reply_to:
            payload["reply_to"] = reply_to
        if headers:
            payload["headers"] = headers
        if cc:
            payload["cc"] = cc
        if bcc:
            payload["bcc"] = bcc
        if attachments:
            payload["attachments"] = attachments

        request_headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            request_headers["Idempotency-Key"] = idempotency_key

        with httpx.Client(timeout=self._timeout) as client:
            resp = client.post(
                f"{RESEND_API_URL}/emails",
                json=payload,
                headers=request_headers,
            )

        if resp.status_code >= 400:
            logger.error("Resend API request failed with status %s", resp.status_code)
            resp.raise_for_status()

        data = resp.json()
        return SendResult(
            resend_id=data.get("id", ""),
            message_id=data.get("message_id"),
        )
