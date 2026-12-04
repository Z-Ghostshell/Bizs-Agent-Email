"""System outbound operation log: verification and auto-forward sends."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy.orm import Session

from hysp_mail.database.models.system_outbound_operation_log import (
    OPERATION_AUTO_FORWARD,
    OPERATION_VERIFICATION,
    SystemOutboundOperationLog,
)
from hysp_mail.features.mailing.archive import ArchiveKind
from hysp_mail.features.mailing.send import DeliverAndArchiveResult, OutboundEmail, deliver_and_archive
from hysp_mail.utils.snowflake import generate_snowflake_id

_ERROR_DETAIL_MAX = 2000

SystemOperation = Literal["verification", "auto_forward"]


@dataclass(frozen=True)
class SystemOutboundContext:
    operation: SystemOperation
    trigger: str
    user_id: int
    user_email: str
    destination_email: str
    group_id: int | None = None
    group_email: str | None = None
    inbound_message_id: int | None = None
    subject: str | None = None


def _truncate_error(error: Exception | str | None) -> str | None:
    if error is None:
        return None
    text = str(error).strip()
    if not text:
        return None
    if len(text) > _ERROR_DETAIL_MAX:
        return text[:_ERROR_DETAIL_MAX]
    return text


def record_system_outbound_log(
    db: Session,
    *,
    ctx: SystemOutboundContext,
    delivered: DeliverAndArchiveResult | None,
    error: Exception | None,
) -> SystemOutboundOperationLog:
    send_success = error is None and delivered is not None
    storage_success = bool(delivered and delivered.storage is not None)
    storage = delivered.storage if delivered else None
    send_result = delivered.send if delivered else None

    row = SystemOutboundOperationLog(
        id=generate_snowflake_id(),
        operation=ctx.operation,
        trigger=ctx.trigger,
        user_id=ctx.user_id,
        user_email=ctx.user_email,
        group_id=ctx.group_id,
        group_email=ctx.group_email,
        destination_email=ctx.destination_email,
        inbound_message_id=ctx.inbound_message_id,
        subject=ctx.subject,
        send_success=send_success,
        storage_success=storage_success,
        resend_id=send_result.resend_id if send_result else None,
        message_id=send_result.message_id if send_result else None,
        r2_bucket=storage.bucket if storage else None,
        r2_object_key=storage.object_key if storage else None,
        error_detail=_truncate_error(error),
    )
    db.add(row)
    db.flush()
    return row


def deliver_system_outbound(
    db: Session,
    email: OutboundEmail,
    *,
    archive_kind: ArchiveKind,
    ctx: SystemOutboundContext,
    system_domain: str | None = None,
    occurred_at: datetime | None = None,
) -> DeliverAndArchiveResult:
    """Send system outbound mail, archive EML, and record audit log."""
    if archive_kind not in ("verification", "auto-forward"):
        raise ValueError(f"deliver_system_outbound requires system archive_kind, got {archive_kind!r}")
    if ctx.operation == OPERATION_VERIFICATION and archive_kind != "verification":
        raise ValueError("verification context requires archive_kind=verification")
    if ctx.operation == OPERATION_AUTO_FORWARD and archive_kind != "auto-forward":
        raise ValueError("auto_forward context requires archive_kind=auto-forward")

    try:
        delivered = deliver_and_archive(
            email,
            archive_kind=archive_kind,
            system_domain=system_domain,
            occurred_at=occurred_at,
        )
    except Exception as exc:
        record_system_outbound_log(db, ctx=ctx, delivered=None, error=exc)
        raise

    record_system_outbound_log(db, ctx=ctx, delivered=delivered, error=None)
    return delivered


def list_system_outbound_logs(
    db: Session,
    *,
    operation: str | None = None,
    user_id: int | None = None,
    group_id: int | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[SystemOutboundOperationLog], int]:
    q = db.query(SystemOutboundOperationLog)
    if operation is not None:
        q = q.filter(SystemOutboundOperationLog.operation == operation)
    if user_id is not None:
        q = q.filter(SystemOutboundOperationLog.user_id == user_id)
    if group_id is not None:
        q = q.filter(SystemOutboundOperationLog.group_id == group_id)
    if since is not None:
        q = q.filter(SystemOutboundOperationLog.created_at >= since)
    if until is not None:
        q = q.filter(SystemOutboundOperationLog.created_at <= until)
    total = q.count()
    rows = q.order_by(SystemOutboundOperationLog.created_at.desc()).offset(offset).limit(limit).all()
    return rows, total
