"""Outbound .eml object key layout and best-effort upload to object storage."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from hysp_mail.config.settings import get_settings
from hysp_mail.features.mailing.attachments import OutboundAttachment
from hysp_mail.features.mailing.eml import build_outbound_eml
from hysp_mail.protocol.addressing import domain_of, mailbox_local_part_and_domain, normalize_mail_address, normalize_recipient_header
from hysp_mail.protocol.path_sanitize import kebab_slug, random_suffix, sanitize_path_segment
from hysp_mail.storage.object_store import default_inbound_bucket, put_eml

logger = logging.getLogger(__name__)

OUTBOUND_PREFIX = "outbound/"
SYSTEM_SEGMENT = "_system"

_RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

ArchiveKind = Literal["mailbox", "verification", "auto-forward", "demo"]


@dataclass(frozen=True)
class StoredOutboundEml:
    bucket: str
    object_key: str
    raw_size: int


def is_inbound_eml_key(key: str) -> bool:
    """Return True if key looks like an inbound .eml (not under outbound/)."""
    return bool(key.endswith(".eml") and not key.startswith(OUTBOUND_PREFIX))


def is_mailbox_outbound_eml_key(key: str) -> bool:
    """Return True for mailbox outbound .eml keys (excludes outbound/_system/)."""
    if not key.endswith(".eml") or not key.startswith(OUTBOUND_PREFIX):
        return False
    parts = key.split("/")
    return len(parts) > 2 and parts[1] != SYSTEM_SEGMENT


def outbound_list_prefixes_for_mailbox(handle: str, domain: str) -> list[str]:
    """Return S3 list prefixes for mailbox outbound .eml keys."""
    h = handle.strip().lower()
    d = domain.strip().lower()
    if not h or not d:
        return []
    return [f"{OUTBOUND_PREFIX}{d}/{h}/"]


def _outbound_path_segments_after_mailbox(
    key: str,
    *,
    supported_domains: set[str],
) -> list[str] | None:
    """Return path segments after domain/handle (date, to, ms, ...) or None."""
    if not is_mailbox_outbound_eml_key(key):
        return None
    parts = key.split("/")
    if len(parts) < 5:
        return None
    domain = parts[1].lower()
    if domain not in supported_domains:
        return None
    return parts[3:]


def mailbox_from_outbound_key(
    key: str,
    *,
    supported_domains: set[str],
) -> str | None:
    """Return sender mailbox address inferred from an outbound .eml object key."""
    if not is_mailbox_outbound_eml_key(key):
        return None
    parts = key.split("/")
    domain = parts[1].lower()
    handle = parts[2]
    if domain not in supported_domains or not handle:
        return None
    return f"{handle}@{domain}"


def outbound_stored_at_ms_from_key(
    key: str,
    *,
    supported_domains: set[str],
) -> int | None:
    tail = _outbound_path_segments_after_mailbox(key, supported_domains=supported_domains)
    if not tail or len(tail) < 3:
        return None
    ms_str = tail[2]
    if ms_str.isdigit() and len(ms_str) >= 10:
        return int(ms_str)
    return None


def outbound_date_from_key(
    key: str,
    *,
    supported_domains: set[str],
) -> datetime | None:
    tail = _outbound_path_segments_after_mailbox(key, supported_domains=supported_domains)
    if not tail:
        return None
    date_str = tail[0]
    if not _RE_DATE.match(date_str):
        return None
    try:
        y, m, d = (int(x) for x in date_str.split("-"))
        return datetime(y, m, d, tzinfo=UTC)
    except ValueError:
        return None


def outbound_key_timestamp_ms(
    key: str,
    *,
    supported_domains: set[str],
) -> int | None:
    ms = outbound_stored_at_ms_from_key(key, supported_domains=supported_domains)
    if ms is not None:
        return ms
    dt = outbound_date_from_key(key, supported_domains=supported_domains)
    if dt is None:
        return None
    return int(dt.timestamp() * 1000)


def outbound_key_matches_time_range(
    key: str,
    *,
    since: datetime | None,
    until: datetime | None,
    supported_domains: set[str],
) -> bool:
    if since is None and until is None:
        return True
    ts_ms = outbound_key_timestamp_ms(key, supported_domains=supported_domains)
    if ts_ms is None:
        return False
    key_dt = datetime.fromtimestamp(ts_ms / 1000, tz=UTC)
    if since is not None and key_dt < since:
        return False
    return not (until is not None and key_dt > until)


def _utc_date_str(occurred_at: datetime) -> str:
    dt = occurred_at.astimezone(UTC)
    return dt.strftime("%Y-%m-%d")


def _stored_at_ms(occurred_at: datetime) -> int:
    return int(occurred_at.astimezone(UTC).timestamp() * 1000)


def _to_path_segment(to: str | list[str]) -> str:
    if isinstance(to, list):
        raw = to[0] if to else ""
    else:
        raw = to.split(",")[0].strip() if to else ""
    display = normalize_recipient_header(raw) if raw else "unknown"
    bare = normalize_mail_address(display)
    return sanitize_path_segment(bare.replace("<", "").replace(">", ""), 48)


def build_mailbox_outbound_object_key(
    *,
    from_addr: str,
    to: str | list[str],
    subject: str | None,
    occurred_at: datetime,
) -> str:
    """``outbound/{domain}/{handle}/{date}/{to}/{ms}/{subject}-{rand}.eml``"""
    bare_from = normalize_mail_address(from_addr)
    handle, domain = mailbox_local_part_and_domain(bare_from)
    date = _utc_date_str(occurred_at)
    to_seg = _to_path_segment(to)
    ms = _stored_at_ms(occurred_at)
    subject_slug = kebab_slug(subject or "no-subject", 40)
    suffix = random_suffix()
    return f"{OUTBOUND_PREFIX}{domain}/{handle}/{date}/{to_seg}/{ms}/{subject_slug}-{suffix}.eml"


def build_system_outbound_object_key(
    *,
    kind: Literal["verification", "auto-forward", "demo"],
    domain: str,
    to: str | list[str],
    subject: str | None,
    occurred_at: datetime,
) -> str:
    """``outbound/_system/{kind}/{domain}/{date}/{to}/{ms}/{subject}-{rand}.eml``"""
    date = _utc_date_str(occurred_at)
    to_seg = _to_path_segment(to)
    ms = _stored_at_ms(occurred_at)
    subject_slug = kebab_slug(subject or "no-subject", 40)
    suffix = random_suffix()
    d = domain.strip().lower() or "unknown"
    return f"{OUTBOUND_PREFIX}{SYSTEM_SEGMENT}/{kind}/{d}/{date}/{to_seg}/{ms}/{subject_slug}-{suffix}.eml"


def _envelope_to_str(to: str | list[str]) -> str:
    if isinstance(to, list):
        return ", ".join(to)
    return to


def _object_metadata(
    *,
    kind: ArchiveKind,
    from_addr: str,
    to: str | list[str],
    message_id: str | None,
) -> dict[str, str]:
    meta: dict[str, str] = {
        "envelopeFrom": from_addr,
        "envelopeTo": _envelope_to_str(to),
        "direction": "outbound",
        "kind": kind,
    }
    if message_id:
        meta["messageId"] = message_id.strip()
    return meta


def store_outbound_eml(
    *,
    kind: ArchiveKind,
    from_addr: str,
    to: str | list[str],
    subject: str,
    text: str | None,
    html: str | None,
    cc: list[str] | None,
    bcc: list[str] | None,
    reply_to: str | None,
    headers: dict[str, str] | None,
    message_id: str | None,
    in_reply_to: str | None,
    references: str | None,
    occurred_at: datetime,
    system_domain: str | None = None,
    attachments: tuple[OutboundAttachment, ...] | None = None,
) -> StoredOutboundEml:
    """Build .eml, upload to object storage, return bucket/key."""
    raw = build_outbound_eml(
        from_addr=from_addr,
        to=to,
        subject=subject,
        text=text,
        html=html,
        cc=cc,
        bcc=bcc,
        reply_to=reply_to,
        headers=headers,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references=references,
        occurred_at=occurred_at,
        attachments=attachments,
    )
    if kind == "mailbox":
        object_key = build_mailbox_outbound_object_key(
            from_addr=from_addr,
            to=to,
            subject=subject,
            occurred_at=occurred_at,
        )
    else:
        domain = system_domain or domain_of(normalize_mail_address(from_addr))
        object_key = build_system_outbound_object_key(
            kind=kind,
            domain=domain,
            to=to,
            subject=subject,
            occurred_at=occurred_at,
        )
    bucket = default_inbound_bucket()
    if not bucket:
        raise RuntimeError("Mail storage bucket is not configured")
    put_eml(
        bucket,
        object_key,
        raw,
        metadata=_object_metadata(kind=kind, from_addr=from_addr, to=to, message_id=message_id),
    )
    return StoredOutboundEml(bucket=bucket, object_key=object_key, raw_size=len(raw))


def store_outbound_eml_best_effort(**kwargs) -> StoredOutboundEml | None:
    """Upload outbound .eml; return None on failure (send already succeeded)."""
    if not get_settings().OUTBOUND_STORAGE_ENABLED:
        return None
    try:
        return store_outbound_eml(**kwargs)
    except Exception:
        logger.exception("outbound eml store failed")
        return None
