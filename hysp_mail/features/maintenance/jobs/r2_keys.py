"""Parse R2 object keys for admin backfill (domain-prefixed layout)."""

from __future__ import annotations

import re
from datetime import UTC, datetime

_RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def r2_list_prefixes_for_mailbox(handle: str, domain: str) -> list[str]:
    """Return S3 list prefixes that may contain .eml for this mailbox."""
    h = handle.strip().lower()
    d = domain.strip().lower()
    if not h or not d:
        return []
    return [f"{d}/{h}/"]


def _path_segments_after_mailbox(
    key: str,
    *,
    supported_domains: set[str],
) -> list[str] | None:
    """Return path segments after domain/handle (date, from, ms, ...) or None."""
    if not key.endswith(".eml"):
        return None
    parts = key.split("/")
    if len(parts) < 3:
        return None

    first = parts[0].lower()
    if first not in supported_domains:
        return None
    return parts[2:]


def stored_at_ms_from_r2_key(
    key: str,
    *,
    supported_domains: set[str],
) -> int | None:
    """Parse storedAtMs from key path, or None if not found."""
    tail = _path_segments_after_mailbox(key, supported_domains=supported_domains)
    if not tail or len(tail) < 3:
        return None
    ms_str = tail[2]
    if ms_str.isdigit() and len(ms_str) >= 10:
        return int(ms_str)
    return None


def date_from_r2_key(
    key: str,
    *,
    supported_domains: set[str],
) -> datetime | None:
    """Parse YYYY-MM-DD segment as UTC midnight, or None."""
    tail = _path_segments_after_mailbox(key, supported_domains=supported_domains)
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


def key_timestamp_ms(
    key: str,
    *,
    supported_domains: set[str],
) -> int | None:
    """Best-effort timestamp for filtering: storedAtMs, else date at UTC midnight."""
    ms = stored_at_ms_from_r2_key(key, supported_domains=supported_domains)
    if ms is not None:
        return ms
    dt = date_from_r2_key(key, supported_domains=supported_domains)
    if dt is None:
        return None
    return int(dt.timestamp() * 1000)


def key_matches_time_range(
    key: str,
    *,
    since: datetime | None,
    until: datetime | None,
    supported_domains: set[str],
) -> bool:
    """Return True if key falls within [since, until] (inclusive), or if bounds unset."""
    if since is None and until is None:
        return True
    ts_ms = key_timestamp_ms(key, supported_domains=supported_domains)
    if ts_ms is None:
        return False
    key_dt = datetime.fromtimestamp(ts_ms / 1000, tz=UTC)
    if since is not None and key_dt < since:
        return False
    return not (until is not None and key_dt > until)


def envelope_to_from_r2_key(
    key: str,
    *,
    supported_domains: set[str],
) -> str | None:
    """Return envelope To address inferred from an inbound .eml object key, or None if unparseable."""
    if not key.endswith(".eml"):
        return None

    parts = key.split("/", 2)
    first = parts[0] if parts else ""
    if not first or first.lower() not in supported_domains:
        return None

    domain = first.lower()
    handle = parts[1] if len(parts) > 1 else ""
    if not handle:
        return None
    return f"{handle}@{domain}"
