"""Scoped R2 backfill: list keys by mailbox/time, dry-run plan, execute ingest."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal, TypedDict

from sqlalchemy.orm import Session

from hysp_mail.config.settings import Settings, get_settings
from hysp_mail.database.models.mail_group import MailGroup, MailGroupAlias
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.mailing.archive import (
    is_inbound_eml_key,
    is_mailbox_outbound_eml_key,
    mailbox_from_outbound_key,
    outbound_key_matches_time_range,
    outbound_key_timestamp_ms,
    outbound_list_prefixes_for_mailbox,
)
from hysp_mail.features.maintenance.jobs.legacy_fence import is_managed_object_key, is_protected_legacy_object, is_reserved_mail_namespace
from hysp_mail.features.maintenance.jobs.outbound_backfill import delete_outbound_mail_by_r2_key, process_outbound_eml_backfill
from hysp_mail.features.maintenance.jobs.r2_keys import (
    envelope_to_from_r2_key,
    key_matches_time_range,
    key_timestamp_ms,
    r2_list_prefixes_for_mailbox,
    stored_at_ms_from_r2_key,
)
from hysp_mail.features.threads.tombstone_lifecycle import mark_tombstones_restored_for_object
from hysp_mail.processor.ingestion import _process_inbound_message, delete_inbound_mail_by_r2_key
from hysp_mail.protocol.addressing import domain_of, mailbox_local_part_and_domain
from hysp_mail.storage.object_store import default_inbound_bucket, list_object_keys

logger = logging.getLogger(__name__)

_EXISTING_KEY_CHUNK = 500
_MAX_SAMPLE = 20
_MAX_STORED_ENTRIES = 10_000
BackfillDirection = Literal["inbound", "outbound", "both"]


class BackfillEmlEntry(TypedDict, total=False):
    object_key: str
    direction: Literal["inbound", "outbound"]
    outcome: str
    stored_at_ms: int | None
    mail_message_id: str | None
    error: str | None


def _stored_at_ms_for_key(key: str, *, supported_domains: set[str]) -> int | None:
    if _is_outbound_key(key):
        return outbound_key_timestamp_ms(key, supported_domains=supported_domains)
    return key_timestamp_ms(key, supported_domains=supported_domains)


def _direction_for_key(key: str) -> Literal["inbound", "outbound"]:
    return "outbound" if _is_outbound_key(key) else "inbound"


def _make_eml_entry(
    key: str,
    *,
    outcome: str,
    supported_domains: set[str],
    mail_message_id: int | None = None,
    error: str | None = None,
    quarantined: bool = False,
) -> BackfillEmlEntry:
    # Historical bizs.app keys may contain sender addresses and subjects. Do not
    # persist them (or raw errors containing them) in legacy admin audit results.
    if quarantined:
        return {
            "object_key": "[quarantined]",
            "direction": _direction_for_key(key),
            "outcome": "quarantined",
            "stored_at_ms": None,
            "mail_message_id": None,
            "error": None,
        }
    entry: BackfillEmlEntry = {
        "object_key": key,
        "direction": _direction_for_key(key),
        "outcome": outcome,
        "stored_at_ms": _stored_at_ms_for_key(key, supported_domains=supported_domains),
        "mail_message_id": str(mail_message_id) if mail_message_id is not None else None,
        "error": (error[:500] if error else None),
    }
    return entry


def _is_legacy_backfill_key(key: str, *, supported_domains: set[str]) -> bool:
    if is_reserved_mail_namespace(key):
        return False
    if is_mailbox_outbound_eml_key(key):
        return mailbox_from_outbound_key(key, supported_domains=supported_domains) is not None
    return envelope_to_from_r2_key(key, supported_domains=supported_domains) is not None


def _append_eml_entry(eml_entries: list[BackfillEmlEntry], entry: BackfillEmlEntry) -> None:
    if len(eml_entries) < _MAX_STORED_ENTRIES:
        eml_entries.append(entry)


def _eml_entry_fields(eml_entries: list[BackfillEmlEntry], eml_total: int) -> dict[str, Any]:
    return {
        "eml_entries": eml_entries,
        "eml_total": eml_total,
        "eml_entries_capped": eml_total > len(eml_entries),
        "sample": eml_entries[:_MAX_SAMPLE],
    }


def backfill_result_for_api(result: dict[str, Any]) -> dict[str, Any]:
    """Strip full eml_entries from API responses; keep sample and totals."""
    out = dict(result)
    out.pop("eml_entries", None)
    return out


def _dedupe_emails(emails: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in emails:
        email = raw.strip().lower()
        if not email or email in seen:
            continue
        seen.add(email)
        out.append(email)
    return out


def mailbox_addresses_for_user(db: Session, user: User) -> list[str]:
    """Primary email plus user aliases (each may have its own R2 prefix)."""
    emails = [user.email]
    rows = db.query(UserEmailAlias.email).filter(UserEmailAlias.user_id == user.id).all()
    emails.extend(row[0] for row in rows)
    return _dedupe_emails(emails)


def mailbox_addresses_for_group(db: Session, group: MailGroup) -> list[str]:
    """Group primary email plus group aliases."""
    emails = [group.email]
    rows = db.query(MailGroupAlias.email).filter(MailGroupAlias.group_id == group.id).all()
    emails.extend(row[0] for row in rows)
    return _dedupe_emails(emails)


def collect_r2_keys_for_mailbox(
    bucket: str,
    email: str,
    *,
    since: datetime | None,
    until: datetime | None,
    settings: Settings | None = None,
) -> list[str]:
    """List inbound .eml keys under mailbox prefixes, optionally filtered by time."""
    s = settings or get_settings()
    handle, domain = mailbox_local_part_and_domain(email)
    supported = s.all_supported_domains()
    prefixes = r2_list_prefixes_for_mailbox(handle, domain)

    seen: set[str] = set()
    keys: list[str] = []
    for prefix in prefixes:
        for key in list_object_keys(bucket, prefix):
            if not key.endswith(".eml") or is_managed_object_key(key):
                continue
            if key in seen:
                continue
            if not key_matches_time_range(
                key,
                since=since,
                until=until,
                supported_domains=supported,
            ):
                continue
            seen.add(key)
            keys.append(key)
    return keys


def collect_outbound_keys_for_mailbox(
    bucket: str,
    email: str,
    *,
    since: datetime | None,
    until: datetime | None,
    settings: Settings | None = None,
) -> list[str]:
    """List mailbox outbound .eml keys under outbound/{domain}/{handle}/."""
    s = settings or get_settings()
    handle, domain = mailbox_local_part_and_domain(email)
    supported = s.all_supported_domains()
    prefixes = outbound_list_prefixes_for_mailbox(handle, domain)

    seen: set[str] = set()
    keys: list[str] = []
    for prefix in prefixes:
        for key in list_object_keys(bucket, prefix):
            if not is_mailbox_outbound_eml_key(key):
                continue
            if key in seen:
                continue
            if not outbound_key_matches_time_range(
                key,
                since=since,
                until=until,
                supported_domains=supported,
            ):
                continue
            seen.add(key)
            keys.append(key)
    return keys


def collect_r2_keys_for_mailboxes(
    bucket: str,
    emails: list[str],
    *,
    since: datetime | None,
    until: datetime | None,
    settings: Settings | None = None,
    direction: BackfillDirection = "inbound",
) -> list[str]:
    """Union of .eml keys for multiple mailbox addresses (deduped, stable order)."""
    seen: set[str] = set()
    keys: list[str] = []
    for email in _dedupe_emails(emails):
        inbound_keys: list[str] = []
        outbound_keys: list[str] = []
        if direction in ("inbound", "both"):
            inbound_keys = collect_r2_keys_for_mailbox(
                bucket,
                email,
                since=since,
                until=until,
                settings=settings,
            )
        if direction in ("outbound", "both"):
            outbound_keys = collect_outbound_keys_for_mailbox(
                bucket,
                email,
                since=since,
                until=until,
                settings=settings,
            )
        for key in inbound_keys + outbound_keys:
            if key in seen:
                continue
            seen.add(key)
            keys.append(key)
    return keys


def collect_all_r2_eml_keys(bucket: str) -> list[str]:
    """List inbound-looking keys; execution validates ownership before any read/write."""
    return [k for k in list_object_keys(bucket) if is_inbound_eml_key(k) and not is_managed_object_key(k)]


def collect_all_mailbox_outbound_eml_keys(bucket: str) -> list[str]:
    """List outbound-looking keys; execution validates ownership before any read/write."""
    return [k for k in list_object_keys(bucket) if is_mailbox_outbound_eml_key(k)]


def _existing_keys(db: Session, keys: list[str]) -> set[str]:
    if not keys:
        return set()
    found: set[str] = set()
    for i in range(0, len(keys), _EXISTING_KEY_CHUNK):
        chunk = keys[i : i + _EXISTING_KEY_CHUNK]
        rows = db.query(MailMessage.r2_object_key).filter(MailMessage.r2_object_key.in_(chunk)).all()
        found.update(r[0] for r in rows if r[0])
    return found


def _is_outbound_key(key: str) -> bool:
    return is_mailbox_outbound_eml_key(key)


def _key_sort_ms(key: str, *, supported_domains: set[str]) -> int:
    if _is_outbound_key(key):
        return outbound_key_timestamp_ms(key, supported_domains=supported_domains) or 0
    return key_timestamp_ms(key, supported_domains=supported_domains) or 0


def _count_by_direction(keys: list[str]) -> tuple[int, int]:
    inbound = sum(1 for k in keys if is_inbound_eml_key(k))
    outbound = sum(1 for k in keys if _is_outbound_key(k))
    return inbound, outbound


def plan_backfill_keys(db: Session, keys: list[str], *, overwrite: bool, settings: Settings | None = None) -> dict[str, Any]:
    """Dry-run counts for the given keys."""
    s = settings or get_settings()
    supported = s.all_supported_domains()
    sorted_keys = sorted(keys, key=lambda k: _key_sort_ms(k, supported_domains=supported))
    existing = _existing_keys(db, sorted_keys)
    scanned = len(sorted_keys)
    would_ingest = 0
    skipped = 0
    would_overwrite = 0
    inbound_scanned, outbound_scanned = _count_by_direction(sorted_keys)
    inbound_ingested = 0
    outbound_ingested = 0
    eml_entries: list[BackfillEmlEntry] = []

    for key in sorted_keys:
        if is_protected_legacy_object(db, key):
            skipped += 1
            _append_eml_entry(eml_entries, _make_eml_entry(key, outcome="quarantined", supported_domains=supported, quarantined=True))
            continue
        if not _is_legacy_backfill_key(key, supported_domains=supported):
            skipped += 1
            _append_eml_entry(eml_entries, _make_eml_entry(key, outcome="quarantined", supported_domains=supported, quarantined=True))
            continue
        had = key in existing
        is_out = _is_outbound_key(key)
        if had:
            if not overwrite:
                skipped += 1
                _append_eml_entry(
                    eml_entries,
                    _make_eml_entry(key, outcome="would_skip", supported_domains=supported),
                )
                continue
            would_overwrite += 1
            outcome = "would_overwrite"
        else:
            outcome = "would_ingest"
        would_ingest += 1
        if is_out:
            outbound_ingested += 1
        else:
            inbound_ingested += 1
        _append_eml_entry(eml_entries, _make_eml_entry(key, outcome=outcome, supported_domains=supported))

    return {
        "scanned": scanned,
        "ingested": would_ingest,
        "skipped": skipped,
        "errors": 0,
        "overwritten": would_overwrite,
        "inbound_scanned": inbound_scanned,
        "outbound_scanned": outbound_scanned,
        "inbound_ingested": inbound_ingested,
        "outbound_ingested": outbound_ingested,
        **_eml_entry_fields(eml_entries, scanned),
    }


def execute_backfill_keys(
    db: Session,
    keys: list[str],
    bucket: str,
    *,
    overwrite: bool,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Ingest keys from object storage into the database."""
    s = settings or get_settings()
    supported = s.all_supported_domains()
    sorted_keys = sorted(keys, key=lambda k: _key_sort_ms(k, supported_domains=supported))
    scanned = len(sorted_keys)
    ingested = 0
    skipped = 0
    errors = 0
    overwritten = 0
    inbound_ingested = 0
    outbound_ingested = 0
    inbound_scanned, outbound_scanned = _count_by_direction(sorted_keys)
    existing = _existing_keys(db, sorted_keys)
    eml_entries: list[BackfillEmlEntry] = []

    for key in sorted_keys:
        # The protection check must precede overwrite deletion, including for a
        # key whose current row is managed or whose receipt has not indexed yet.
        if is_protected_legacy_object(db, key):
            skipped += 1
            _append_eml_entry(eml_entries, _make_eml_entry(key, outcome="quarantined", supported_domains=supported, quarantined=True))
            continue
        if not _is_legacy_backfill_key(key, supported_domains=supported):
            skipped += 1
            _append_eml_entry(eml_entries, _make_eml_entry(key, outcome="quarantined", supported_domains=supported, quarantined=True))
            continue
        is_out = _is_outbound_key(key)
        had_existing = key in existing

        if is_out:
            if overwrite and had_existing:
                delete_outbound_mail_by_r2_key(db, key)
            elif had_existing:
                skipped += 1
                _append_eml_entry(
                    eml_entries,
                    _make_eml_entry(key, outcome="skipped", supported_domains=supported),
                )
                continue
            try:
                result = process_outbound_eml_backfill(
                    db,
                    bucket=bucket,
                    object_key=key,
                    overwrite=overwrite,
                    settings=s,
                )
                if result.mail_message_id is not None:
                    ingested += 1
                    outbound_ingested += 1
                    existing.add(key)
                    outcome = "overwritten" if overwrite and had_existing else "ingested"
                    if overwrite and had_existing:
                        overwritten += 1
                    _append_eml_entry(
                        eml_entries,
                        _make_eml_entry(
                            key,
                            outcome=outcome,
                            supported_domains=supported,
                            mail_message_id=result.mail_message_id,
                        ),
                    )
                else:
                    skipped += 1
                    _append_eml_entry(
                        eml_entries,
                        _make_eml_entry(key, outcome="skipped", supported_domains=supported),
                    )
            except Exception:
                logger.error("Outbound backfill failed (details withheld)")
                errors += 1
                _append_eml_entry(
                    eml_entries,
                    _make_eml_entry(key, outcome="error", supported_domains=supported, error="outbound backfill failed"),
                )
            continue

        envelope_to = envelope_to_from_r2_key(key, supported_domains=supported)
        if envelope_to is None:
            skipped += 1
            _append_eml_entry(
                eml_entries,
                _make_eml_entry(key, outcome="skipped", supported_domains=supported),
            )
            continue

        if overwrite and had_existing:
            delete_inbound_mail_by_r2_key(db, key)
        elif had_existing:
            skipped += 1
            _append_eml_entry(
                eml_entries,
                _make_eml_entry(key, outcome="skipped", supported_domains=supported),
            )
            continue

        data: dict = {
            "envelopeTo": envelope_to,
            "envelopeFrom": "",
            "objectKey": key,
            "r2Bucket": bucket,
            "rawSize": 0,
        }
        stored_at_ms = stored_at_ms_from_r2_key(key, supported_domains=supported)
        if stored_at_ms is not None:
            data["storedAtMs"] = stored_at_ms

        try:
            result = _process_inbound_message(
                data,
                db,
                skip_forward=True,
                replace_on_duplicate=overwrite,
            )
            if result.mail_message_id is not None:
                ingested += 1
                inbound_ingested += 1
                existing.add(key)
                mark_tombstones_restored_for_object(db, bucket=bucket, object_key=key)
                db.commit()
                outcome = "overwritten" if overwrite and had_existing else "ingested"
                if overwrite and had_existing:
                    overwritten += 1
                _append_eml_entry(
                    eml_entries,
                    _make_eml_entry(
                        key,
                        outcome=outcome,
                        supported_domains=supported,
                        mail_message_id=result.mail_message_id,
                    ),
                )
            else:
                skipped += 1
                _append_eml_entry(
                    eml_entries,
                    _make_eml_entry(key, outcome="skipped", supported_domains=supported),
                )
        except Exception:
            logger.error("Inbound backfill failed (details withheld)")
            errors += 1
            _append_eml_entry(
                eml_entries,
                _make_eml_entry(key, outcome="error", supported_domains=supported, error="inbound backfill failed"),
            )

    return {
        "scanned": scanned,
        "ingested": ingested,
        "skipped": skipped,
        "errors": errors,
        "overwritten": overwritten,
        "inbound_scanned": inbound_scanned,
        "outbound_scanned": outbound_scanned,
        "inbound_ingested": inbound_ingested,
        "outbound_ingested": outbound_ingested,
        **_eml_entry_fields(eml_entries, scanned),
    }


def run_backfill(
    db: Session,
    *,
    mailbox_email: str | None = None,
    mailbox_emails: list[str] | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    dry_run: bool = False,
    overwrite: bool = False,
    direction: BackfillDirection = "both",
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Run scoped or full-bucket backfill. Returns result dict including dry_run flag."""
    s = settings or get_settings()
    bucket = default_inbound_bucket()
    if not bucket:
        raise RuntimeError("Inbound object storage bucket not configured")

    supported = s.all_supported_domains()
    addresses = _dedupe_emails(mailbox_emails or ([] if not mailbox_email else [mailbox_email]))

    if addresses:
        keys = collect_r2_keys_for_mailboxes(
            bucket,
            addresses,
            since=since,
            until=until,
            settings=s,
            direction=direction,
        )
    else:
        keys: list[str] = []
        if direction in ("inbound", "both"):
            keys.extend(collect_all_r2_eml_keys(bucket))
        if direction in ("outbound", "both"):
            for k in collect_all_mailbox_outbound_eml_keys(bucket):
                if k not in keys:
                    keys.append(k)
        if since is not None or until is not None:
            filtered: list[str] = []
            for k in keys:
                if _is_outbound_key(k):
                    if outbound_key_matches_time_range(
                        k,
                        since=since,
                        until=until,
                        supported_domains=supported,
                    ):
                        filtered.append(k)
                elif key_matches_time_range(
                    k,
                    since=since,
                    until=until,
                    supported_domains=supported,
                ):
                    filtered.append(k)
            keys = filtered

    if dry_run:
        result = plan_backfill_keys(db, keys, overwrite=overwrite)
    else:
        result = execute_backfill_keys(db, keys, bucket, overwrite=overwrite, settings=s)

    return {**result, "dry_run": dry_run}


def list_backfill_targets(db: Session, *, settings: Settings | None = None) -> dict:
    """Users and groups on configured domains, with all mailbox addresses for R2 scan."""
    s = settings or get_settings()
    supported = s.all_supported_domains()
    primary = s.primary_domain()

    users_out: list[dict] = []
    for u in db.query(User).order_by(User.email.asc()).all():
        dom = domain_of(u.email)
        if dom not in supported:
            continue
        users_out.append(
            {
                "id": str(u.id),
                "email": u.email,
                "name": u.name,
                "is_active": u.is_active,
                "domain": dom,
                "mailbox_addresses": mailbox_addresses_for_user(db, u),
            }
        )

    groups_out: list[dict] = []
    for g in db.query(MailGroup).order_by(MailGroup.email.asc()).all():
        dom = domain_of(g.email)
        if dom not in supported:
            continue
        groups_out.append(
            {
                "id": str(g.id),
                "email": g.email,
                "name": g.name,
                "is_active": g.is_active,
                "domain": dom,
                "mailbox_addresses": mailbox_addresses_for_group(db, g),
            }
        )

    return {
        "primary_domain": primary,
        "supported_domains": sorted(supported),
        "users": users_out,
        "groups": groups_out,
    }
