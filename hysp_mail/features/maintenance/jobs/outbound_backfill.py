"""Re-import outbound .eml from object storage into mail_messages."""

from __future__ import annotations

import email
import email.policy
import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

from sqlalchemy.orm import Session

from hysp_mail.config.settings import Settings, get_settings
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import OUTBOUND_SOURCE_SMART_RULE, MailMessage
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.mailing.archive import (
    mailbox_from_outbound_key,
    outbound_key_timestamp_ms,
)
from hysp_mail.features.maintenance.jobs.legacy_fence import is_protected_legacy_object
from hysp_mail.features.threads.tombstone_lifecycle import mark_tombstones_restored_for_object
from hysp_mail.processor.ingestion import MAX_PARSE_SIZE, _find_or_create_thread, _resolve_recipient
from hysp_mail.protocol.addressing import normalize_mail_address, normalize_recipient_header
from hysp_mail.protocol.parse import parse_eml
from hysp_mail.storage.object_store import fetch_eml
from hysp_mail.utils.snowflake import generate_snowflake_id

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutboundBackfillResult:
    mail_message_id: int | None


def delete_outbound_mail_by_r2_key(db: Session, object_key: str) -> bool:
    """Remove only a legacy outbound row for this object key and fix the thread."""
    if is_protected_legacy_object(db, object_key):
        return False
    msg = (
        db.query(MailMessage)
        .filter(
            MailMessage.r2_object_key == object_key,
            MailMessage.direction == "outbound",
            MailMessage.is_managed.is_(False),
        )
        .first()
    )
    if not msg:
        return False
    tid = msg.thread_id
    db.delete(msg)
    db.flush()
    remaining = db.query(MailMessage).filter(MailMessage.thread_id == tid).count()
    thread = db.query(EmailThread).filter(EmailThread.id == tid).first()
    if thread:
        if remaining == 0:
            db.delete(thread)
        else:
            thread.message_count = remaining
    db.commit()
    return True


def _disambiguate_message_id(message_id: str, object_key: str) -> str:
    """Derive a stable unique Message-ID for this object key when the EML header collides."""
    digest = hashlib.sha256(object_key.encode()).hexdigest()[:12]
    mid = message_id.strip()
    if not mid.startswith("<"):
        mid = f"<{mid}>"
    inner = mid[1:-1]
    if "@" in inner:
        local, domain = inner.rsplit("@", 1)
        return f"<{local}+by-key-{digest}@{domain}>"
    return f"<outbound+by-key-{digest}@hysp-mail.local>"


def _message_id_taken(
    db: Session,
    *,
    message_id: str,
    user_id: int | None,
    group_id: int | None,
    exclude_object_key: str,
) -> bool:
    q = db.query(MailMessage).filter(
        MailMessage.message_id == message_id,
        MailMessage.r2_object_key != exclude_object_key,
    )
    if user_id is not None:
        q = q.filter(MailMessage.user_id == user_id)
    else:
        q = q.filter(MailMessage.group_id == group_id)
    return q.first() is not None


def _occurred_at_for_key(key: str, *, supported_domains: set[str], parsed_date: datetime | None) -> datetime:
    ts_ms = outbound_key_timestamp_ms(key, supported_domains=supported_domains)
    if ts_ms is not None:
        return datetime.fromtimestamp(ts_ms / 1000, tz=UTC)
    if parsed_date is not None:
        return parsed_date.astimezone(UTC)
    return datetime.now(UTC)


def process_outbound_eml_backfill(
    db: Session,
    *,
    bucket: str,
    object_key: str,
    overwrite: bool = False,
    settings: Settings | None = None,
) -> OutboundBackfillResult:
    """Fetch outbound .eml, resolve mailbox from From, persist mail_messages row."""
    # Never parse/fetch or overwrite a managed inventory object.
    if is_protected_legacy_object(db, object_key):
        return OutboundBackfillResult(None)
    s = settings or get_settings()
    supported = s.all_supported_domains()

    from_mailbox = mailbox_from_outbound_key(object_key, supported_domains=supported)
    if from_mailbox is None:
        logger.debug("Unparseable outbound key, skipping")
        return OutboundBackfillResult(None)

    kind, user, group = _resolve_recipient(db, from_mailbox)
    if kind is None:
        logger.info("No mailbox for outbound backfill, skipping")
        return OutboundBackfillResult(None)

    user_id = user.id if user else None
    group_id = group.id if group else None

    existing_by_key = db.query(MailMessage).filter(MailMessage.r2_object_key == object_key).first()
    if existing_by_key is not None:
        if existing_by_key.is_managed or not overwrite:
            return OutboundBackfillResult(None)
        if existing_by_key.direction == "outbound":
            if not delete_outbound_mail_by_r2_key(db, object_key):
                return OutboundBackfillResult(None)
        else:
            logger.warning("Outbound backfill key already used by inbound row, skipping")
            return OutboundBackfillResult(None)

    try:
        raw_bytes = fetch_eml(bucket, object_key)
    except Exception:
        logger.error("Failed to fetch outbound .eml (details withheld)")
        return OutboundBackfillResult(None)

    if len(raw_bytes) > MAX_PARSE_SIZE:
        logger.warning("Outbound .eml too large for backfill: %s", object_key)
        return OutboundBackfillResult(None)

    parsed = parse_eml(raw_bytes)
    eml_msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    to_raw = str(eml_msg.get("To", "") or "").strip()
    parsed_date: datetime | None = None
    date_hdr = eml_msg.get("Date")
    if date_hdr:
        try:
            parsed_date = parsedate_to_datetime(str(date_hdr))
        except (TypeError, ValueError, IndexError):
            parsed_date = None

    from_addr = parsed.header_from or from_mailbox
    to_addr = normalize_recipient_header(to_raw) if to_raw else "(unknown)"
    subject = (parsed.subject or "").strip() or None
    message_id = parsed.message_id_header
    in_reply_to = parsed.in_reply_to
    references_header = parsed.references
    text_body = parsed.text_body or ""
    html_body = parsed.html_body
    occurred_at = _occurred_at_for_key(object_key, supported_domains=supported, parsed_date=parsed_date)

    if message_id:
        q = db.query(MailMessage).filter(MailMessage.message_id == message_id)
        if user_id is not None:
            q = q.filter(MailMessage.user_id == user_id)
        else:
            q = q.filter(MailMessage.group_id == group_id)
        dup = q.first()
        if dup is not None and dup.r2_object_key != object_key:
            if dup.direction == "inbound":
                logger.warning(
                    "Outbound backfill key %s shares Message-ID with inbound row %s, skipping",
                    object_key,
                    dup.id,
                )
                return OutboundBackfillResult(None)
            original = message_id
            message_id = _disambiguate_message_id(message_id, object_key)
            if _message_id_taken(
                db,
                message_id=message_id,
                user_id=user_id,
                group_id=group_id,
                exclude_object_key=object_key,
            ):
                logger.warning(
                    "Could not allocate unique Message-ID for outbound key %s (from %s), skipping",
                    object_key,
                    original,
                )
                return OutboundBackfillResult(None)

    mailbox_id: int | None = None
    if kind == "personal" and user is not None:
        from_norm = normalize_mail_address(from_addr)
        mb = get_or_create_mailbox_for_user(db, from_norm, user.id)
        mailbox_id = mb.id

    thread = _find_or_create_thread(
        db,
        user_id=user_id,
        group_id=group_id,
        mailbox_id=mailbox_id,
        subject=subject,
        in_reply_to=in_reply_to,
        references=references_header,
        from_address=from_addr,
        to_address=to_addr,
    )

    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user_id,
        group_id=group_id,
        mailbox_id=mailbox_id,
        sender_user_id=user_id if kind == "personal" else None,
        direction="outbound",
        from_address=from_addr,
        to_address=to_addr,
        subject=subject,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references_header=references_header,
        text_body=text_body,
        html_body=html_body,
        r2_object_key=object_key,
        r2_bucket=bucket,
        raw_size=len(raw_bytes),
        has_attachments=parsed.has_attachments,
        attachment_meta=parsed.attachment_meta if parsed.attachment_meta else None,
        resend_id=None,
        occurred_at=occurred_at,
        outbound_source=OUTBOUND_SOURCE_SMART_RULE if parsed.is_rule_outbound else None,
        outbound_source_label=None,
    )
    db.add(msg)
    thread.message_count = int(thread.message_count or 0) + 1
    thread.last_activity_at = occurred_at
    db.flush()

    mark_tombstones_restored_for_object(db, bucket=bucket, object_key=object_key)
    db.commit()
    db.refresh(msg)
    return OutboundBackfillResult(msg.id)
