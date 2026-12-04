"""Basic rule-based spam heuristics for inbound email."""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from hysp_mail.database.models.mail_message import MailMessage

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

SPAM_PHRASES: frozenset[str] = frozenset(
    {
        "click here to verify",
        "unsubscribe from future",
        "you have been selected",
        "congratulations you won",
        "act now limited time",
        "claim your prize",
    }
)


def check_spam(
    db: Session,
    *,
    user_id: int,
    from_address: str,
    text_body: str,
    has_attachments: bool,
) -> tuple[bool, str | None]:
    """Return (is_spam, reason) based on simple heuristics."""
    known = (
        db.query(MailMessage.id)
        .filter(
            MailMessage.user_id == user_id,
            MailMessage.direction == "inbound",
            MailMessage.from_address == from_address,
        )
        .limit(1)
        .first()
    )
    if known is None:
        body_lower = text_body.lower()
        urls = _URL_RE.findall(text_body)
        text_len = len(text_body.strip())

        if text_len > 0 and len(urls) > 0 and len(urls) * 50 > text_len:
            return True, "excessive links relative to text length"

        if text_len < 20 and has_attachments:
            return True, "nearly empty body with attachment"

        for phrase in SPAM_PHRASES:
            if phrase in body_lower:
                return True, f"spam phrase detected: {phrase}"

    return False, None
