"""Admin operation audit log: record and list maintenance tool invocations."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from hysp_mail.database.models.admin_operation_audit import (
    OPERATION_DELETED_MAIL_BLOB_PURGE,
    OPERATION_PERSONAL_MAIL_ORPHANS,
    OPERATION_R2_BACKFILL,
    AdminOperationAudit,
)
from hysp_mail.database.models.user import User
from hysp_mail.utils.snowflake import generate_snowflake_id

__all__ = [
    "OPERATION_DELETED_MAIL_BLOB_PURGE",
    "OPERATION_PERSONAL_MAIL_ORPHANS",
    "OPERATION_R2_BACKFILL",
    "get_admin_operation",
    "list_admin_operations",
    "record_admin_operation",
    "sanitize_audit_result",
]


def record_admin_operation(
    db: Session,
    *,
    actor: User,
    operation: str,
    request_params: dict,
    result: dict | None,
    success: bool,
    error_detail: str | None = None,
    duration_ms: int | None = None,
) -> AdminOperationAudit:
    row = AdminOperationAudit(
        id=generate_snowflake_id(),
        actor_user_id=actor.id,
        actor_email=actor.email,
        operation=operation,
        request_params=request_params,
        result=result,
        success=success,
        error_detail=error_detail,
        duration_ms=duration_ms,
    )
    db.add(row)
    return row


def get_admin_operation(db: Session, audit_id: int) -> AdminOperationAudit | None:
    return db.query(AdminOperationAudit).filter(AdminOperationAudit.id == audit_id).first()


def sanitize_audit_result(operation: str, result: dict | None) -> dict | None:
    """Remove bulky fields from audit result for list/detail API responses."""
    if result is None:
        return None
    if operation != OPERATION_R2_BACKFILL:
        return result
    from hysp_mail.features.maintenance.jobs.inbound_backfill import backfill_result_for_api

    return backfill_result_for_api(result)


def list_admin_operations(
    db: Session,
    *,
    operation: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[AdminOperationAudit], int]:
    q = db.query(AdminOperationAudit)
    if operation is not None:
        q = q.filter(AdminOperationAudit.operation == operation)
    if since is not None:
        q = q.filter(AdminOperationAudit.created_at >= since)
    if until is not None:
        q = q.filter(AdminOperationAudit.created_at <= until)
    total = q.count()
    rows = q.order_by(AdminOperationAudit.created_at.desc()).offset(offset).limit(limit).all()
    return rows, total
