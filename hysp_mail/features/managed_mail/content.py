"""Epoch-fenced, allowlisted internal managed-mail content operations."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from hysp_mail.auth.managed_content import MarketplaceAssertion
from hysp_mail.auth.managed_service import ManagedServicePrincipal, assert_current_service_identity
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    EPOCH_ACTIVE,
    OWNER_MANAGED_MAILBOX,
    SUSPENSION_ALL,
    AddressRegistry,
    ManagedMailEpoch,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
)
from hysp_mail.features.managed_mail.content_cursor import cursor_before, issue_cursor
from hysp_mail.features.managed_mail.policy import CONTENT_READ_SCOPE, CONTENT_STATUS_SCOPE, managed_mail_domain
from hysp_mail.features.managed_mail.service import ManagedMailError, _assert_resource_access, _ensure_command, effective_restriction, utcnow

MAX_PAGE_SIZE = 50


def _not_found() -> None:
    raise ManagedMailError(404, "content_not_found", "Managed mail content not found")


def _authorized_resource(
    db: Session,
    principal: ManagedServicePrincipal,
    assertion: MarketplaceAssertion,
    *,
    resource_id: int,
    scope: str,
    lock: bool = False,
) -> ManagedMailResource:
    """Recheck Mail-owned ownership and lifecycle, never trusting the address alone."""
    if assertion.resource_id != resource_id:
        _not_found()
    query = db.query(ManagedMailResource).filter(
        ManagedMailResource.id == resource_id, ManagedMailResource.service_identity_id == principal.identity_id
    )
    if lock:
        query = query.populate_existing().with_for_update(read=scope == CONTENT_READ_SCOPE)
    resource = query.one_or_none()
    if resource is None:
        _not_found()
    # Authorization may have waited behind a lifecycle/purge lock. The grant
    # cannot outlive its signed expiry merely because the request arrived early.
    if datetime.now(UTC).timestamp() >= assertion.expires_at:
        raise ManagedMailError(401, "assertion_expired", "Marketplace assertion has expired")
    assert_current_service_identity(db, principal, scope)
    try:
        _assert_resource_access(principal, resource)
    except ManagedMailError:
        _not_found()
    if (
        resource.platform_resource_ref != assertion.platform_resource_ref
        or resource.organization_ref != assertion.organization_ref
        or resource.beneficiary_ref != assertion.beneficiary_ref
        or resource.current_epoch_id != assertion.epoch_id
        or not resource.normalized_address.endswith("@" + managed_mail_domain())
        or principal.allowed_domain != managed_mail_domain()
    ):
        _not_found()
    epoch = (
        db.query(ManagedMailEpoch)
        .filter(ManagedMailEpoch.id == assertion.epoch_id, ManagedMailEpoch.resource_id == resource_id)
        .populate_existing()
        .one_or_none()
    )
    registry = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == resource.normalized_address).populate_existing().one_or_none()
    if (
        epoch is None
        or epoch.state != EPOCH_ACTIVE
        or epoch.beneficiary_ref != assertion.beneficiary_ref
        or db.get(ManagedMailPurgeWatermark, (resource_id, assertion.epoch_id)) is not None
        or registry is None
        or registry.state != ADDRESS_ASSIGNED
        or registry.owner_kind != OWNER_MANAGED_MAILBOX
        or registry.address_kind != "managed"
        or registry.owner_ref != str(resource.id)
        or registry.service_identity_id != principal.identity_id
        or registry.normalized_address != resource.normalized_address
        or registry.source_ref != resource.platform_resource_ref
        or registry.organization_ref != assertion.organization_ref
        or registry.beneficiary_ref != assertion.beneficiary_ref
        or registry.managed_resource_ref != resource.platform_resource_ref
        or effective_restriction(resource) == SUSPENSION_ALL
    ):
        _not_found()
    return resource


def _message_query(db: Session, assertion: MarketplaceAssertion):
    return db.query(MailMessage).filter(
        MailMessage.is_managed.is_(True),
        MailMessage.managed_resource_id == assertion.resource_id,
        MailMessage.managed_epoch_id == assertion.epoch_id,
    )


def _thread_query(db: Session, assertion: MarketplaceAssertion):
    return db.query(EmailThread).filter(
        EmailThread.is_managed.is_(True),
        EmailThread.managed_resource_id == assertion.resource_id,
        EmailThread.managed_epoch_id == assertion.epoch_id,
    )


def _before(query, timestamp_column, id_column, before: tuple[datetime, int] | None):
    if before is None:
        return query
    at, row_id = before
    return query.filter(or_(timestamp_column < at, and_(timestamp_column == at, id_column < row_id)))


def _timestamp(value: datetime) -> str:
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)).isoformat()


def _message_summary(row: MailMessage) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "thread_id": str(row.thread_id),
        "direction": row.direction,
        "from_address": row.from_address,
        "to_address": row.to_address,
        "subject": row.subject,
        "status": row.inbox_status if row.direction == "inbound" else None,
        "is_spam": row.is_spam if row.direction == "inbound" else None,
        "occurred_at": _timestamp(row.occurred_at),
    }


def _message_detail(row: MailMessage) -> dict[str, Any]:
    return {**_message_summary(row), "text_body": row.text_body}


def _thread_summary(row: EmailThread) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "subject": row.subject,
        "status": row.status,
        "message_count": row.message_count,
        "last_activity_at": _timestamp(row.last_activity_at),
    }


def _page(rows: list, *, assertion: MarketplaceAssertion, endpoint: str, filters: dict, limit: int, order_column: str, serializer) -> dict:
    page_rows = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = page_rows[-1]
        next_cursor = issue_cursor(assertion, endpoint=endpoint, filters=filters, occurred_at=getattr(last, order_column), row_id=last.id)
    return {"items": [serializer(row) for row in page_rows], "next_cursor": next_cursor}


def list_inbox(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    assertion: MarketplaceAssertion,
    resource_id: int,
    status: str | None,
    include_spam: bool,
    limit: int,
    cursor: str | None,
) -> dict:
    _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_READ_SCOPE, lock=True)
    filters = {"direction": "inbound", "status": status, "include_spam": include_spam}
    before = cursor_before(cursor, assertion, endpoint="inbox.list/v1", filters=filters)
    query = _message_query(db, assertion).filter(MailMessage.direction == "inbound")
    if status:
        query = query.filter(MailMessage.inbox_status == status)
    if not include_spam:
        query = query.filter(MailMessage.is_spam.is_(False))
    rows = (
        _before(query, MailMessage.occurred_at, MailMessage.id, before)
        .order_by(MailMessage.occurred_at.desc(), MailMessage.id.desc())
        .limit(limit + 1)
        .all()
    )
    return _page(
        rows, assertion=assertion, endpoint="inbox.list/v1", filters=filters, limit=limit, order_column="occurred_at", serializer=_message_summary
    )


def get_message(db: Session, *, principal: ManagedServicePrincipal, assertion: MarketplaceAssertion, resource_id: int, message_id: int) -> dict:
    _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_READ_SCOPE, lock=True)
    row = _message_query(db, assertion).filter(MailMessage.id == message_id).one_or_none()
    if row is None:
        _not_found()
    return {"message": _message_detail(row)}


def list_threads(
    db: Session, *, principal: ManagedServicePrincipal, assertion: MarketplaceAssertion, resource_id: int, limit: int, cursor: str | None
) -> dict:
    _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_READ_SCOPE, lock=True)
    filters: dict = {}
    before = cursor_before(cursor, assertion, endpoint="thread.list/v1", filters=filters)
    query = _thread_query(db, assertion)
    rows = (
        _before(query, EmailThread.last_activity_at, EmailThread.id, before)
        .order_by(EmailThread.last_activity_at.desc(), EmailThread.id.desc())
        .limit(limit + 1)
        .all()
    )
    return _page(
        rows,
        assertion=assertion,
        endpoint="thread.list/v1",
        filters=filters,
        limit=limit,
        order_column="last_activity_at",
        serializer=_thread_summary,
    )


def get_thread(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    assertion: MarketplaceAssertion,
    resource_id: int,
    thread_id: int,
    limit: int,
    cursor: str | None,
) -> dict:
    _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_READ_SCOPE, lock=True)
    thread = _thread_query(db, assertion).filter(EmailThread.id == thread_id).one_or_none()
    if thread is None:
        _not_found()
    filters = {"thread_id": str(thread_id)}
    before = cursor_before(cursor, assertion, endpoint="thread.get/v1", filters=filters)
    query = _message_query(db, assertion).filter(MailMessage.thread_id == thread_id)
    rows = (
        _before(query, MailMessage.occurred_at, MailMessage.id, before)
        .order_by(MailMessage.occurred_at.desc(), MailMessage.id.desc())
        .limit(limit + 1)
        .all()
    )
    return {
        "thread": _thread_summary(thread),
        **_page(
            rows, assertion=assertion, endpoint="thread.get/v1", filters=filters, limit=limit, order_column="occurred_at", serializer=_message_detail
        ),
    }


def mark_message(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    assertion: MarketplaceAssertion,
    resource_id: int,
    message_id: int,
    new_status: str,
    operation_id: str,
) -> dict:
    # Hold the resource lock before claiming the idempotency row. Otherwise a
    # purge could finalize after preflight and before the claim, leaving a
    # content-bearing failed command behind its permanent watermark.
    _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_STATUS_SCOPE, lock=True)
    if _message_query(db, assertion).filter(MailMessage.id == message_id, MailMessage.direction == "inbound").first() is None:
        _not_found()

    def execute() -> tuple[dict, int | None, int | None, int | None]:
        _authorized_resource(db, principal, assertion, resource_id=resource_id, scope=CONTENT_STATUS_SCOPE, lock=True)
        row = _message_query(db, assertion).filter(MailMessage.id == message_id, MailMessage.direction == "inbound").with_for_update().one_or_none()
        if row is None:
            _not_found()
        row.inbox_status = new_status
        row.read_at = utcnow() if new_status in {"read", "replied"} else None
        db.flush()
        return {"message_id": str(row.id), "status": new_status}, None, resource_id, None

    result = _ensure_command(
        db,
        principal=principal,
        operation_id=operation_id,
        command_kind="message.mark",
        target_ref=str(message_id),
        request={"resource_id": str(resource_id), "epoch_id": str(assertion.epoch_id), "message_id": str(message_id), "status": new_status},
        actor_ref=f"{assertion.subject_kind}:{assertion.subject}",
        reason_code=None,
        expected_revision=None,
        execute=execute,
        command_resource_id=resource_id,
        command_epoch_id=assertion.epoch_id,
    )
    return {**result.response, "replayed": result.replayed}
