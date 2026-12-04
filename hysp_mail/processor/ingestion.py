"""Inbound email ingestion from Pub/Sub + R2 (.eml), aligned with bizs-app pattern."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import func
from sqlalchemy.orm import Session

from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db_session
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import MailGroup, MailGroupAlias, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import OWNER_MANAGED_MAILBOX, AddressRegistry
from hysp_mail.database.models.system_outbound_operation_log import (
    OPERATION_AUTO_FORWARD,
    TRIGGER_INBOUND_GROUP_MEMBER,
    TRIGGER_INBOUND_PERSONAL,
)
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.database.models.user_forward_settings import UserForwardSettings
from hysp_mail.features.accounts.mailbox import get_or_create_mailbox_for_user
from hysp_mail.features.mailing.forward_bodies import prepare_mime_forward
from hysp_mail.features.mailing.send import OutboundEmail
from hysp_mail.features.maintenance.jobs.legacy_fence import is_protected_legacy_object
from hysp_mail.features.maintenance.system_log import SystemOutboundContext, deliver_system_outbound
from hysp_mail.features.managed_mail.ingest import ManagedInboundUnverifiable, ingest_managed_inbound
from hysp_mail.protocol.addressing import InvalidAddressError, canonicalize_address
from hysp_mail.protocol.addressing import normalize_mail_address as _normalize_addr
from hysp_mail.protocol.header_decode import decode_mime_header
from hysp_mail.protocol.hysp_headers import HEADER_USER_FORWARD, HYSP_MAIL_MARKER
from hysp_mail.protocol.parse import ParsedEmail, parse_eml
from hysp_mail.protocol.spam import check_spam
from hysp_mail.storage.object_store import default_inbound_bucket, fetch_eml
from hysp_mail.utils.snowflake import generate_snowflake_id

logger = logging.getLogger(__name__)

MAX_PARSE_SIZE = 10 * 1024 * 1024


def _as_utc_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _refresh_thread_last_activity(db: Session, thread: EmailThread) -> None:
    """Set thread.last_activity_at to the latest message occurred_at in the thread."""
    latest = db.query(func.max(MailMessage.occurred_at)).filter(MailMessage.thread_id == thread.id).scalar()
    if latest is not None:
        thread.last_activity_at = _as_utc_aware(latest)


@dataclass(frozen=True)
class IngestResult:
    """Result of ingesting one inbound notification."""

    mail_message_id: int | None
    publish_rule_eval: bool


_RE_SUBJECT_PREFIX = re.compile(r"^(Re|Fwd|Fw)\s*:\s*", re.IGNORECASE)


def _normalize_subject(subject: str | None) -> str:
    if not subject:
        return "(no subject)"
    cleaned = subject.strip()
    while _RE_SUBJECT_PREFIX.match(cleaned):
        cleaned = _RE_SUBJECT_PREFIX.sub("", cleaned, count=1).strip()
    return cleaned or "(no subject)"


def _resolve_recipient(db: Session, envelope_to: str) -> tuple[Literal["personal", "group"] | None, User | None, MailGroup | None]:
    """Return (kind, user, group) — exactly one of user/group will be set on success."""
    addr = _normalize_addr(envelope_to)

    user = db.query(User).filter(User.email == addr, User.is_active.is_(True)).first()
    if user:
        return "personal", user, None

    user_via_alias = (
        db.query(User).join(UserEmailAlias, UserEmailAlias.user_id == User.id).filter(UserEmailAlias.email == addr, User.is_active.is_(True)).first()
    )
    if user_via_alias:
        return "personal", user_via_alias, None

    group = db.query(MailGroup).filter(MailGroup.email == addr, MailGroup.is_active.is_(True)).first()
    if group:
        return "group", None, group

    group_via_alias = (
        db.query(MailGroup)
        .join(MailGroupAlias, MailGroupAlias.group_id == MailGroup.id)
        .filter(MailGroupAlias.email == addr, MailGroup.is_active.is_(True))
        .first()
    )
    if group_via_alias:
        return "group", None, group_via_alias

    return None, None, None


def _find_or_create_thread(
    db: Session,
    *,
    user_id: int | None,
    group_id: int | None,
    mailbox_id: int | None = None,
    subject: str | None,
    in_reply_to: str | None,
    references: str | None,
    from_address: str,
    to_address: str,
) -> EmailThread:
    ref_ids: list[str] = []
    if in_reply_to:
        ref_ids.append(in_reply_to.strip())
    if references:
        ref_ids.extend(r.strip() for r in references.split() if r.strip())

    if ref_ids:
        q = db.query(MailMessage.thread_id).filter(
            MailMessage.message_id.in_(ref_ids),
            MailMessage.thread_id.isnot(None),
        )
        if user_id is not None:
            q = q.filter(MailMessage.user_id == user_id)
        else:
            q = q.filter(MailMessage.group_id == group_id)
        for existing in q.all():
            if not existing.thread_id:
                continue
            thread = db.query(EmailThread).filter(EmailThread.id == existing.thread_id).first()
            if not thread:
                continue
            # Personal threads are scoped to one mailbox; do not merge across aliases.
            if user_id is not None and thread.mailbox_id != mailbox_id:
                continue
            return thread

    norm_subject = _normalize_subject(subject)
    participants = sorted({from_address.lower(), to_address.lower()})
    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=user_id,
        group_id=group_id,
        mailbox_id=mailbox_id if user_id is not None else None,
        subject=norm_subject,
        participants=participants,
        message_count=0,
    )
    db.add(thread)
    db.flush()
    return thread


def _send_forward(
    db: Session,
    *,
    settings,
    from_addr: str,
    to_addr: str,
    original_from: str,
    subject: str | None,
    text_body: str,
    html_body: str | None = None,
    ctx: SystemOutboundContext,
    source_bucket: str | None = None,
    source_object_key: str | None = None,
) -> None:
    payload = prepare_mime_forward(
        source_bucket=source_bucket,
        source_object_key=source_object_key,
        fallback_text=text_body,
        fallback_html=html_body,
    )

    deliver_system_outbound(
        db,
        OutboundEmail(
            from_addr=from_addr,
            to=to_addr,
            subject=subject or "(no subject)",
            text=payload.text or None,
            html=payload.html,
            reply_to=original_from,
            headers={HEADER_USER_FORWARD: HYSP_MAIL_MARKER},
            attachments=payload.attachments or None,
        ),
        archive_kind="auto-forward",
        ctx=ctx,
        system_domain=settings.MAIL_GROUP_DOMAIN,
    )
    logger.info("Forwarded mail to %s (from=%s)", to_addr, original_from)


def _try_forward(
    db: Session,
    *,
    kind: str | None,
    user: User | None,
    group: MailGroup | None,
    from_address: str,
    subject: str | None,
    text_body: str,
    html_body: str | None = None,
    inbound_message_id: int | None = None,
    source_bucket: str | None = None,
    source_object_key: str | None = None,
) -> str | None:
    """Return the forwarded-to address for personal mail, or None if no forwarding occurred."""
    settings = get_settings()

    if kind == "personal" and user is not None:
        cfg = db.query(UserForwardSettings).filter(UserForwardSettings.user_id == user.id, UserForwardSettings.is_verified.is_(True)).first()
        if cfg:
            display_name = user.name.strip() if user.name.strip() else user.email.split("@")[0]
            from_addr = f"{display_name} <{user.email}>"
            ctx = SystemOutboundContext(
                operation=OPERATION_AUTO_FORWARD,
                trigger=TRIGGER_INBOUND_PERSONAL,
                user_id=user.id,
                user_email=user.email,
                destination_email=cfg.forward_email,
                inbound_message_id=inbound_message_id,
                subject=subject,
            )
            _send_forward(
                db,
                settings=settings,
                from_addr=from_addr,
                to_addr=cfg.forward_email,
                original_from=from_address,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                ctx=ctx,
                source_bucket=source_bucket,
                source_object_key=source_object_key,
            )
            return cfg.forward_email

    elif kind == "group" and group is not None:
        # Forward to each group member who has verified forwarding enabled; not tracked on shared message
        member_user_ids = db.query(MailGroupMember.user_id).filter(MailGroupMember.group_id == group.id).all()
        uid_list = [row.user_id for row in member_user_ids]
        cfgs = (
            db.query(UserForwardSettings, User)
            .join(User, User.id == UserForwardSettings.user_id)
            .filter(
                UserForwardSettings.user_id.in_(uid_list),
                UserForwardSettings.is_verified.is_(True),
            )
            .all()
        )
        group_from_addr = f"{group.name} <{group.email}>"
        for cfg, member_user in cfgs:
            try:
                ctx = SystemOutboundContext(
                    operation=OPERATION_AUTO_FORWARD,
                    trigger=TRIGGER_INBOUND_GROUP_MEMBER,
                    user_id=member_user.id,
                    user_email=member_user.email,
                    destination_email=cfg.forward_email,
                    group_id=group.id,
                    group_email=group.email,
                    inbound_message_id=inbound_message_id,
                    subject=subject,
                )
                _send_forward(
                    db,
                    settings=settings,
                    from_addr=group_from_addr,
                    to_addr=cfg.forward_email,
                    original_from=from_address,
                    subject=subject,
                    text_body=text_body,
                    html_body=html_body,
                    ctx=ctx,
                    source_bucket=source_bucket,
                    source_object_key=source_object_key,
                )
            except Exception:
                logger.exception(
                    "Failed to forward group mail to member %s (forward=%s)",
                    member_user.email,
                    cfg.forward_email,
                )

    return None


def delete_inbound_mail_by_r2_key(db: Session, object_key: str) -> bool:
    """Remove the mail_messages row for this R2 key and fix or remove the thread.

    Returns True if a row was deleted. Used before overwrite re-import from backfill.
    """
    if is_protected_legacy_object(db, object_key):
        raise ManagedInboundUnverifiable("Legacy overwrite cannot delete a protected object")
    msg = db.query(MailMessage).filter(MailMessage.r2_object_key == object_key).first()
    if not msg:
        return False
    if msg.is_managed or msg.managed_resource_id is not None or msg.managed_epoch_id is not None or msg.managed_receipt_id is not None:
        raise ManagedInboundUnverifiable("Legacy overwrite cannot delete managed content")
    _delete_inbound_mail_row(db, msg)
    db.commit()
    return True


def delete_inbound_mail_by_message_id(
    db: Session,
    message_id: str,
    *,
    user_id: int | None,
    group_id: int | None,
) -> bool:
    """Remove an inbound legacy row by RFC Message-ID for the same user or group mailbox."""
    q = db.query(MailMessage).filter(
        MailMessage.message_id == message_id,
        MailMessage.is_managed.is_(False),
        MailMessage.managed_resource_id.is_(None),
        MailMessage.managed_epoch_id.is_(None),
        MailMessage.managed_receipt_id.is_(None),
    )
    if user_id is not None:
        q = q.filter(MailMessage.user_id == user_id)
    else:
        q = q.filter(MailMessage.group_id == group_id)
    msg = q.first()
    if not msg:
        return False
    if msg.is_managed or msg.managed_resource_id is not None or msg.managed_epoch_id is not None or msg.managed_receipt_id is not None:
        raise ManagedInboundUnverifiable("Legacy overwrite cannot delete managed content")
    _delete_inbound_mail_row(db, msg)
    db.commit()
    return True


def _delete_inbound_mail_row(db: Session, msg: MailMessage) -> None:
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
            _refresh_thread_last_activity(db, thread)


def _process_inbound_message(
    data: dict,
    db: Session,
    *,
    skip_forward: bool = False,
    replace_on_duplicate: bool = False,
) -> IngestResult:
    """Ingest one inbound notification."""
    to_raw = data.get("envelopeTo") or data.get("toAddress") or ""
    if not to_raw:
        logger.warning("Inbound email notification missing envelopeTo, skipping")
        return IngestResult(None, False)

    try:
        normalized_to = canonicalize_address(to_raw)
    except InvalidAddressError:
        normalized_to = _normalize_addr(to_raw)
    registry = db.get(AddressRegistry, normalized_to)
    has_managed_evidence = any(
        data.get(field) is not None for field in ("receipt_id", "signed_claim", "managed_resource_id", "managed_epoch_id", "registry_revision")
    )
    key = str(data.get("objectKey") or "")
    if has_managed_evidence or registry is not None and registry.owner_kind == OWNER_MANAGED_MAILBOX:
        if registry is None or registry.owner_kind != OWNER_MANAGED_MAILBOX or not has_managed_evidence:
            raise ManagedInboundUnverifiable("Managed receipt cannot enter legacy ingestion")
        return IngestResult(ingest_managed_inbound(db, data, canonical_address=normalized_to), False)
    if key and is_protected_legacy_object(db, key):
        raise ManagedInboundUnverifiable("Protected object cannot enter legacy ingestion")
    if registry is not None and (registry.state != "assigned" or registry.address_kind != "legacy"):
        raise ManagedInboundUnverifiable("Recipient registry does not allow legacy ingestion")
    from hysp_mail.features.managed_mail.policy import managed_mail_domain

    if normalized_to.endswith("@" + managed_mail_domain()) and (
        registry is None or registry.owner_kind not in {"user_primary", "user_alias", "group_primary", "group_alias"}
    ):
        raise ManagedInboundUnverifiable("Unverified managed-domain recipient cannot enter legacy ingestion")

    kind, user, group = _resolve_recipient(db, to_raw)
    if kind is None:
        logger.info(
            "No user or group for recipient %s (from=%s, subject=%s), discarding",
            to_raw,
            data.get("envelopeFrom", "?"),
            data.get("subject", "?"),
        )
        return IngestResult(None, False)

    user_id = user.id if user else None
    group_id = group.id if group else None

    object_key = data.get("objectKey", "")
    raw_size = int(data.get("rawSize", 0) or 0)
    bucket = default_inbound_bucket() or data.get("r2Bucket") or data.get("bucket", "")
    envelope_from = (data.get("envelopeFrom") or "").strip() or None
    from_address = envelope_from or ""
    to_address = data.get("envelopeTo", to_raw)
    subject = decode_mime_header((data.get("subject") or "").strip() or None)
    message_id = data.get("messageId")
    stored_at_ms = data.get("storedAtMs", 0)
    received_at = datetime.fromtimestamp(stored_at_ms / 1000.0, tz=UTC) if stored_at_ms else datetime.now(UTC)

    text_body = ""
    html_body: str | None = None
    has_attachments = False
    attachment_meta = None
    in_reply_to = None
    references_header = None
    parsed: ParsedEmail | None = None

    if raw_size <= MAX_PARSE_SIZE and object_key and bucket:
        try:
            raw_bytes = fetch_eml(bucket, object_key)
            parsed = parse_eml(raw_bytes)
            text_body = parsed.text_body
            html_body = parsed.html_body
            has_attachments = parsed.has_attachments
            attachment_meta = parsed.attachment_meta if parsed.attachment_meta else None
            in_reply_to = parsed.in_reply_to
            references_header = parsed.references
            if parsed.subject:
                subject = parsed.subject
            if parsed.header_from:
                from_address = parsed.header_from
            if not message_id and parsed.message_id_header:
                message_id = parsed.message_id_header
        except Exception:
            logger.exception("Failed to fetch/parse .eml %s/%s", bucket, object_key)
            text_body = "[Parse error]"
    elif raw_size > MAX_PARSE_SIZE:
        text_body = "[Large email -- view raw in object storage]"

    if message_id:
        q = db.query(MailMessage).filter(MailMessage.message_id == message_id)
        if user_id is not None:
            q = q.filter(MailMessage.user_id == user_id)
        else:
            q = q.filter(MailMessage.group_id == group_id)
        if q.first():
            if replace_on_duplicate:
                delete_inbound_mail_by_message_id(
                    db,
                    message_id,
                    user_id=user_id,
                    group_id=group_id,
                )
            else:
                logger.debug("Duplicate message_id %s for %s, skipping", message_id, to_raw)
                return IngestResult(None, False)

    mailbox_id: int | None = None
    if kind == "personal" and user is not None:
        mb = get_or_create_mailbox_for_user(db, _normalize_addr(to_raw), user.id)
        mailbox_id = mb.id

    # Skip forwarding if this email was already forwarded by us (loop guard)
    is_auto_forwarded = parsed.is_auto_forwarded if parsed is not None else False

    thread = _find_or_create_thread(
        db,
        user_id=user_id,
        group_id=group_id,
        mailbox_id=mailbox_id,
        subject=subject,
        in_reply_to=in_reply_to,
        references=references_header,
        from_address=from_address,
        to_address=to_address,
    )

    thread.message_count = int(thread.message_count or 0) + 1

    is_spam, spam_reason = (False, None)
    if user_id is not None:
        is_spam, spam_reason = check_spam(
            db,
            user_id=user_id,
            from_address=from_address,
            text_body=text_body,
            has_attachments=has_attachments,
        )

    inbound = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=user_id,
        group_id=group_id,
        mailbox_id=mailbox_id,
        sender_user_id=None,
        direction="inbound",
        from_address=from_address,
        envelope_from=envelope_from,
        to_address=to_address,
        subject=subject,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references_header=references_header,
        text_body=text_body,
        html_body=html_body,
        r2_object_key=object_key or None,
        r2_bucket=bucket or None,
        raw_size=raw_size,
        has_attachments=has_attachments,
        attachment_meta=attachment_meta,
        resend_id=None,
        inbox_status="unread",
        is_spam=is_spam,
        spam_reason=spam_reason,
        occurred_at=received_at,
    )
    db.add(inbound)
    db.flush()
    _refresh_thread_last_activity(db, thread)
    db.commit()

    recipient_label = user.email if user else (group.email if group else to_raw)
    logger.info(
        "Ingested mail_message id=%s for %s=%s (from=%s, subject=%s)",
        inbound.id,
        kind,
        recipient_label,
        from_address,
        subject,
    )

    # Best-effort forwarding — failure does not affect ingestion; skipped for manual backfill
    if not is_auto_forwarded and not skip_forward:
        try:
            forwarded_to = _try_forward(
                db,
                kind=kind,
                user=user,
                group=group,
                from_address=from_address,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
                inbound_message_id=inbound.id,
                source_bucket=bucket or None,
                source_object_key=object_key or None,
            )
            if forwarded_to is not None:
                inbound.forwarded_to = forwarded_to
            db.commit()
        except Exception:
            db.commit()
            logger.exception("Forward step failed for message %s", inbound.id)

    return IngestResult(inbound.id, publish_rule_eval=not is_auto_forwarded)


def start_email_subscriber(shutdown_event) -> None:
    from hysp_mail.features.managed_mail.policy import reserved_mail_domains
    from hysp_mail.processor.mq.channels import inbound_subscribe_config
    from hysp_mail.processor.mq.rule_eval import maybe_publish_rule_eval_after_ingest
    from hysp_mail.processor.mq.subscribe import run_subscriber

    def _inbound_handler(body: bytes) -> bool:
        try:
            data = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            logger.warning("Invalid JSON in inbound message")
            return True
        if not isinstance(data, dict):
            logger.warning("Invalid inbound notification shape")
            return True

        try:
            ingest: IngestResult = IngestResult(None, False)
            with get_db_session() as db:
                ingest = _process_inbound_message(data, db)
            if ingest.mail_message_id is not None and ingest.publish_rule_eval:
                maybe_publish_rule_eval_after_ingest(ingest.mail_message_id)
        except ManagedInboundUnverifiable:
            # Do not retry an immutable notification that can never satisfy the
            # receipt/epoch boundary. Reconciliation uses the durable receipt and
            # object prefix, never this unauthenticated queue payload.
            logger.warning("Inbound notification failed permanent managed-mail verification; discarded")
            return True
        except Exception:
            if (
                any(data.get(field) is not None for field in ("receipt_id", "signed_claim", "managed_resource_id", "managed_epoch_id"))
                or str(data.get("objectKey") or "").split("/", 1)[0].lower() in {"managed", *reserved_mail_domains()}
                or any(str(data.get("objectKey") or "").lower().startswith(f"outbound/{domain}/") for domain in reserved_mail_domains())
                or any(
                    str(data.get("envelopeTo") or data.get("toAddress") or "").lower().endswith(f"@{domain}") for domain in reserved_mail_domains()
                )
            ):
                logger.error("Managed inbound processing failed; receipt remains available for retry or reconciliation")
            else:
                logger.exception("Failed to process inbound email")
            return False
        return True

    run_subscriber(
        inbound_subscribe_config(),
        _inbound_handler,
        shutdown_event,
        subscriber_name="inbound",
        idle_warning="Inbound MQ not configured; processor idle",
    )
