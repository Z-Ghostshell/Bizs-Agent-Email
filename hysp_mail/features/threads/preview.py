"""Plain-text preview snippets for thread list (latest message per thread)."""

from __future__ import annotations

import re

from sqlalchemy import func
from sqlalchemy.orm import Session

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.threads.visibility import legacy_message_filter
from hysp_mail.protocol.sanitize import sanitize_email_html

PREVIEW_MAX_LEN = 280


def _collapse_ws(s: str) -> str:
    return " ".join(s.split())


def _html_to_plain(html: str) -> str:
    s = sanitize_email_html(html)
    if not s:
        return ""
    text = re.sub(r"<[^>]+>", " ", s)
    return _collapse_ws(text)


def preview_from_message(text_body: str, html_body: str | None) -> str | None:
    """Build a short preview from a message body; prefer plain text, else sanitized HTML."""
    raw = (text_body or "").strip()
    if raw:
        text = _collapse_ws(raw)
    elif html_body and html_body.strip():
        text = _html_to_plain(html_body.strip())
    else:
        return None
    if not text:
        return None
    if len(text) > PREVIEW_MAX_LEN:
        return text[:PREVIEW_MAX_LEN].rstrip() + "…"
    return text


def thread_has_attachments_by_thread_id(db: Session, thread_ids: list[int]) -> dict[int, bool]:
    """Return True for threads that contain at least one message with downloadable attachments."""
    if not thread_ids:
        return {}
    rows = (
        db.query(MailMessage.thread_id)
        .filter(
            MailMessage.thread_id.in_(thread_ids),
            MailMessage.has_attachments.is_(True),
            *legacy_message_filter(),
        )
        .distinct()
        .all()
    )
    return {int(tid): True for (tid,) in rows}


def latest_preview_by_thread_id(db: Session, thread_ids: list[int]) -> dict[int, str | None]:
    """Latest message per thread (by ``occurred_at``), mapped to preview text."""
    if not thread_ids:
        return {}
    subq = (
        db.query(
            MailMessage.thread_id,
            MailMessage.text_body,
            MailMessage.html_body,
            func.row_number()
            .over(
                partition_by=MailMessage.thread_id,
                order_by=MailMessage.occurred_at.desc(),
            )
            .label("rn"),
        ).filter(MailMessage.thread_id.in_(thread_ids), *legacy_message_filter())
    ).subquery()
    rows = (
        db.query(
            subq.c.thread_id,
            subq.c.text_body,
            subq.c.html_body,
        )
        .filter(subq.c.rn == 1)
        .all()
    )
    out: dict[int, str | None] = {}
    for tid, text_body, html_body in rows:
        out[int(tid)] = preview_from_message(text_body or "", html_body)
    return out
