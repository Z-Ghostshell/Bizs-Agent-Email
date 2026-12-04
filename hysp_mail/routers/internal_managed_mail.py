"""Internal control plane for Marketplace-managed mailboxes."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from hysp_mail.auth.managed_service import (
    ManagedServicePrincipal,
    require_managed_scope,
    require_managed_service_identity,
)
from hysp_mail.database.connection import get_db
from hysp_mail.features.managed_mail.outbox import is_opaque_operation_id
from hysp_mail.features.managed_mail.policy import CLAIM_SCOPE, INGRESS_SCOPE, READ_SCOPE, RESOURCE_SCOPE, REVIEW_SCOPE
from hysp_mail.features.managed_mail.receipt import admit_inbound_write, complete_inbound_write, preflight_inbound_receipt
from hysp_mail.features.managed_mail.service import (
    ManagedMailError,
    ensure_resource,
    get_operation,
    get_resource,
    inspect_claim,
    reserve_address,
    resource_payload,
    transition_claim,
    transition_resource,
)

router = APIRouter(prefix="/api/v1/internal/managed-mail", tags=["internal-managed-mail"])

_db = Depends(get_db)
_principal = Depends(require_managed_service_identity)


class ReserveAddressRequest(BaseModel):
    local_part: str = Field(min_length=1, max_length=64)
    organization_ref: str = Field(min_length=1, max_length=255)
    beneficiary_ref: str = Field(min_length=1, max_length=255)
    actor_ref: str = Field(min_length=1, max_length=255)


class ClaimTransitionRequest(BaseModel):
    action: Literal["approve", "reject", "cancel", "expire"]
    actor_ref: str = Field(min_length=1, max_length=255)
    reason_code: str | None = Field(default=None, max_length=64)


class EnsureResourceRequest(BaseModel):
    platform_resource_ref: str = Field(min_length=1, max_length=255)
    claim_id: str = Field(pattern=r"^[1-9][0-9]*$")
    organization_ref: str = Field(min_length=1, max_length=255)
    beneficiary_ref: str = Field(min_length=1, max_length=255)
    actor_ref: str = Field(min_length=1, max_length=255)


class InboundPreflightRequest(BaseModel):
    address: str = Field(min_length=3, max_length=320)
    storage_backend: Literal["r2", "azure_blob"]
    physical_account: str = Field(min_length=1, max_length=255)
    bucket: str = Field(min_length=1, max_length=255)
    # Reject older Workers that could PUT without durably admitting a write.
    write_protocol: Literal["admit-complete-v1"]


class InboundWriteRequest(BaseModel):
    signed_claim: str = Field(min_length=1, max_length=4096)


class ResourceTransitionRequest(BaseModel):
    action: Literal[
        "activate",
        "renew",
        "fail",
        "suspend",
        "unsuspend",
        "read-only",
        "recover",
        "transfer",
        "purge",
        "retire",
    ]
    expected_revision: int = Field(ge=1)
    entitlement_revision: int | None = Field(default=None, ge=1)
    actor_ref: str = Field(min_length=1, max_length=255)
    reason_code: str | None = Field(default=None, max_length=64)
    beneficiary_ref: str | None = Field(default=None, min_length=1, max_length=255)
    safety_suspension_mode: Literal["none", "outbound", "all"] | None = None
    term_expires_at: datetime | None = None
    read_access_until: datetime | None = None
    recovery_expires_at: datetime | None = None
    old_epoch_purge_at: datetime | None = None

    @field_validator("term_expires_at", "read_access_until", "recovery_expires_at", "old_epoch_purge_at")
    @classmethod
    def require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("Lifecycle deadlines must include a timezone offset")
        return value


def _operation_id(value: str | None, *, event_bound: bool = False) -> str:
    normalized = value.strip() if value is not None else ""
    if (
        not 1 <= len(normalized) <= 255
        or not normalized.isascii()
        or not normalized.isprintable()
        or (event_bound and not is_opaque_operation_id(normalized))
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_operation_id", "message": "Invalid managed-mail operation identity"},
        )
    return normalized


def _parse_id(value: str, name: str) -> int:
    if not value.isascii() or not value.isdecimal() or value != str(int(value)) or int(value) <= 0 or int(value) > 2**63 - 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "invalid_id", "message": f"{name} must be a positive decimal string"},
        )
    return int(value)


def _raise_managed(exc: ManagedMailError) -> None:
    raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}) from exc


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"


@router.post("/inbound-receipts/preflight")
def preflight_inbound(
    body: InboundPreflightRequest,
    response: Response,
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, INGRESS_SCOPE)
    try:
        result = preflight_inbound_receipt(
            db,
            principal=principal,
            address=body.address,
            storage_backend=body.storage_backend,
            physical_account=body.physical_account,
            bucket=body.bucket,
        )
    except ManagedMailError as exc:
        db.rollback()
        _raise_managed(exc)
    _no_store(response)
    return result


@router.post("/inbound-receipts/{receipt_id}/admit")
def admit_inbound(
    receipt_id: str,
    body: InboundWriteRequest,
    response: Response,
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, INGRESS_SCOPE)
    try:
        result = admit_inbound_write(db, principal=principal, receipt_id=_parse_id(receipt_id, "receipt_id"), claim=body.signed_claim)
    except ManagedMailError as exc:
        db.rollback()
        _raise_managed(exc)
    _no_store(response)
    return result


@router.post("/inbound-receipts/{receipt_id}/complete")
def complete_inbound(
    receipt_id: str,
    body: InboundWriteRequest,
    response: Response,
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, INGRESS_SCOPE)
    try:
        result = complete_inbound_write(db, principal=principal, receipt_id=_parse_id(receipt_id, "receipt_id"), claim=body.signed_claim)
    except ManagedMailError as exc:
        db.rollback()
        _raise_managed(exc)
    _no_store(response)
    return result


@router.post("/address-claims", status_code=status.HTTP_201_CREATED)
def create_address_claim(
    body: ReserveAddressRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, CLAIM_SCOPE)
    try:
        result = reserve_address(
            db,
            principal=principal,
            operation_id=_operation_id(idempotency_key),
            local_part=body.local_part,
            organization_ref=body.organization_ref,
            beneficiary_ref=body.beneficiary_ref,
            actor_ref=body.actor_ref,
        )
    except ManagedMailError as exc:
        db.rollback()
        _raise_managed(exc)
    _no_store(response)
    if result.replayed:
        response.status_code = status.HTTP_200_OK
        result.response["replayed"] = True
    return result.response


@router.get("/address-claims/{claim_id}")
def read_address_claim(
    claim_id: str,
    response: Response,
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, READ_SCOPE)
    try:
        payload = inspect_claim(db, principal=principal, claim_id=_parse_id(claim_id, "claim_id"))
    except ManagedMailError as exc:
        _raise_managed(exc)
    _no_store(response)
    return payload


@router.post("/address-claims/{claim_id}/transitions")
def update_address_claim(
    claim_id: str,
    body: ClaimTransitionRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, REVIEW_SCOPE if body.action in {"approve", "reject"} else CLAIM_SCOPE)
    try:
        result = transition_claim(
            db,
            principal=principal,
            operation_id=_operation_id(idempotency_key),
            claim_id=_parse_id(claim_id, "claim_id"),
            action=body.action,
            actor_ref=body.actor_ref,
            reason_code=body.reason_code,
        )
    except ManagedMailError as exc:
        db.rollback()
        _raise_managed(exc)
    _no_store(response)
    if result.replayed:
        result.response["replayed"] = True
    return result.response


@router.put("/resources/{platform_resource_ref}", status_code=status.HTTP_201_CREATED)
def put_resource(
    platform_resource_ref: str,
    body: EnsureResourceRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, RESOURCE_SCOPE)
    if platform_resource_ref != body.platform_resource_ref:
        raise HTTPException(status_code=422, detail={"code": "resource_ref_mismatch", "message": "Resource references differ"})
    try:
        result = ensure_resource(
            db,
            principal=principal,
            operation_id=_operation_id(idempotency_key),
            platform_resource_ref=platform_resource_ref,
            claim_id=_parse_id(body.claim_id, "claim_id"),
            organization_ref=body.organization_ref,
            beneficiary_ref=body.beneficiary_ref,
            actor_ref=body.actor_ref,
        )
    except ManagedMailError as exc:
        db.rollback()
        _raise_managed(exc)
    _no_store(response)
    if result.replayed:
        response.status_code = status.HTTP_200_OK
        result.response["replayed"] = True
    return result.response


@router.get("/resources/{resource_id}")
def read_resource(
    resource_id: str,
    response: Response,
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, READ_SCOPE)
    try:
        resource = get_resource(db, principal=principal, resource_id=_parse_id(resource_id, "resource_id"))
    except ManagedMailError as exc:
        _raise_managed(exc)
    _no_store(response)
    return resource_payload(resource)


@router.post("/resources/{resource_id}/transitions")
def update_resource(
    resource_id: str,
    body: ResourceTransitionRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, RESOURCE_SCOPE)
    try:
        result = transition_resource(
            db,
            principal=principal,
            operation_id=_operation_id(idempotency_key, event_bound=body.action in {"activate", "suspend", "transfer", "recover", "retire"}),
            resource_id=_parse_id(resource_id, "resource_id"),
            action=body.action,
            expected_revision=body.expected_revision,
            entitlement_revision=body.entitlement_revision,
            actor_ref=body.actor_ref,
            reason_code=body.reason_code,
            beneficiary_ref=body.beneficiary_ref,
            safety_suspension_mode=body.safety_suspension_mode,
            term_expires_at=body.term_expires_at,
            read_access_until=body.read_access_until,
            recovery_expires_at=body.recovery_expires_at,
            old_epoch_purge_at=body.old_epoch_purge_at,
        )
    except ManagedMailError as exc:
        db.rollback()
        _raise_managed(exc)
    _no_store(response)
    if result.replayed:
        result.response["replayed"] = True
    return result.response


@router.get("/operations/{operation_id:path}")
def read_operation(
    operation_id: str,
    response: Response,
    db: Session = _db,
    principal: ManagedServicePrincipal = _principal,
) -> dict[str, Any]:
    require_managed_scope(principal, READ_SCOPE)
    try:
        payload = get_operation(db, principal=principal, operation_id=_operation_id(operation_id))
    except ManagedMailError as exc:
        _raise_managed(exc)
    _no_store(response)
    return payload
