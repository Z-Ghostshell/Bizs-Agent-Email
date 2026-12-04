"""Receipt-time binding of managed raw mail to an immutable ownership epoch."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from hysp_mail.auth.managed_service import ManagedServicePrincipal, assert_current_service_identity
from hysp_mail.config.settings import get_settings
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    EPOCH_ACTIVE,
    EPOCH_PURGED,
    EPOCH_PURGING,
    EPOCH_SEALED,
    LEGACY_OWNER_KINDS,
    OWNER_MANAGED_MAILBOX,
    RESOURCE_ACTIVE,
    RESOURCE_READ_ONLY,
    SUSPENSION_ALL,
    AddressRegistry,
    ManagedMailEpoch,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
)
from hysp_mail.features.managed_mail.policy import INGRESS_SCOPE, managed_mail_domain
from hysp_mail.features.managed_mail.service import ManagedMailError, _as_utc, _assert_resource_access, effective_restriction, utcnow
from hysp_mail.features.managed_mail.storage_targets import configured_target, record_storage_target
from hysp_mail.protocol.addressing import InvalidAddressError, canonicalize_address
from hysp_mail.utils.snowflake import generate_snowflake_id

_RECEIPT_TTL = timedelta(minutes=10)
_CLAIM_AUDIENCE = "hysp-mail-managed-inbound-v1"
_ALLOWED_BACKENDS = {"r2", "azure_blob"}


def _signing_key() -> bytes:
    key = get_settings().MANAGED_MAIL_RECEIPT_SIGNING_KEY.encode()
    if len(key) < 32:
        raise ManagedMailError(503, "managed_ingress_disabled", "Managed ingress claim signing is not configured")
    return key


def _verification_keys() -> tuple[bytes, ...]:
    current = _signing_key()
    raw = get_settings().MANAGED_MAIL_RECEIPT_VERIFICATION_KEYS
    if not raw:
        return (current,)
    try:
        previous = json.loads(raw)
        if (
            not isinstance(previous, list)
            or len(previous) > 16
            or any(not isinstance(value, str) or len(value.encode("utf-8")) < 32 for value in previous)
        ):
            raise ValueError
    except (ValueError, TypeError):
        raise ManagedMailError(503, "managed_ingress_disabled", "Managed ingress verification keys are invalid") from None
    return (current, *(value.encode("utf-8") for value in previous))


def _encoded(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decoded(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _claim(payload: dict[str, Any], key: bytes) -> str:
    encoded = _encoded(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii"))
    digest = hmac.new(key, encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_encoded(digest)}"


def verify_receipt_claim(claim: str, receipt: ManagedMailInboundReceipt, *, stored_at: datetime | None = None) -> bool:
    """Verify stored evidence, not the address's current owner or today's registry revision.

    A delayed queue notification remains valid after claim expiry if the object was
    written after admission and acknowledged before completion. Claim expiry fences
    admission, not an already-admitted provider PUT. Missing timestamps fail closed.
    """
    try:
        encoded, signature = claim.split(".", 1)
        signature_bytes = _decoded(signature)
        if not any(
            hmac.compare_digest(hmac.new(key, encoded.encode("ascii"), hashlib.sha256).digest(), signature_bytes) for key in _verification_keys()
        ):
            return False
        payload = json.loads(_decoded(encoded))
        if not isinstance(payload, dict) or stored_at is None:
            return False
        created_at = _as_utc(receipt.created_at)
        expires_at = _as_utc(receipt.expires_at)
        observed_at = _as_utc(stored_at)
        if created_at is None or expires_at is None or observed_at is None or not receipt.physical_account:
            return False
        if receipt.write_state == "stored":
            admitted_at = _as_utc(receipt.write_admitted_at)
            completed_at = _as_utc(receipt.write_completed_at)
            if admitted_at is None or completed_at is None or not created_at <= admitted_at <= expires_at or completed_at < admitted_at:
                return False
            # Provider LastModified may be skewed from Mail's clock. A PUT started
            # before expiry can finish afterward; the acknowledged completion,
            # rather than receipt expiry, bounds when the object may have landed.
            valid_storage_time = admitted_at - timedelta(minutes=2) <= observed_at <= completed_at + timedelta(minutes=2)
        else:
            # Admission validates the claim against the receipt creation time,
            # before any provider write is permitted.
            valid_storage_time = created_at - timedelta(minutes=2) <= observed_at <= expires_at
        return (
            payload
            == {
                "aud": _CLAIM_AUDIENCE,
                "receipt_id": str(receipt.id),
                "resource_id": str(receipt.resource_id),
                "epoch_id": str(receipt.epoch_id),
                "registry_revision": receipt.registry_revision,
                "address": receipt.normalized_address,
                "storage_backend": receipt.storage_backend,
                "physical_account": receipt.physical_account,
                "bucket": receipt.bucket,
                "object_key": receipt.object_key,
                "issued_at": created_at.isoformat(),
                "expires_at": expires_at.isoformat(),
            }
            and valid_storage_time
        )
    except (ValueError, TypeError, UnicodeError, binascii.Error, ManagedMailError):
        return False


def preflight_inbound_receipt(
    db: Session,
    *,
    principal: ManagedServicePrincipal,
    address: str,
    storage_backend: str,
    physical_account: str,
    bucket: str,
) -> dict[str, Any]:
    """Lock the resource before the registry, as lifecycle commands do.

    The pending receipt is committed before the Worker receives its immutable object
    key. An object stored without a queue notification is still discoverable by its
    epoch prefix and this inventory row.
    """
    try:
        normalized = canonicalize_address(address)
    except InvalidAddressError as exc:
        raise ManagedMailError(422, "invalid_address", "Invalid recipient address") from exc
    if normalized.rsplit("@", 1)[-1] != managed_mail_domain() or principal.allowed_domain != managed_mail_domain():
        raise ManagedMailError(403, "managed_domain_denied", "Identity is not authorized for this inbound domain")
    if storage_backend not in _ALLOWED_BACKENDS or not bucket or len(bucket) > 255 or not bucket.isascii():
        raise ManagedMailError(422, "invalid_storage_target", "Invalid inbound storage target")
    if not isinstance(physical_account, str) or not physical_account or len(physical_account) > 255 or not physical_account.isascii():
        raise ManagedMailError(422, "invalid_storage_target", "Invalid inbound storage account")
    if (storage_backend, physical_account, bucket) != configured_target():
        raise ManagedMailError(503, "inbound_storage_unavailable", "Inbound storage account does not match configured credentials")

    registry = db.get(AddressRegistry, normalized)
    if registry is None:
        raise ManagedMailError(404, "recipient_not_found", "Recipient is not registered")
    if registry.state != ADDRESS_ASSIGNED:
        raise ManagedMailError(409, "recipient_unavailable", "Recipient cannot receive mail")
    if registry.owner_kind in LEGACY_OWNER_KINDS and registry.address_kind == "legacy":
        # Legacy holders are verified by registry triggers at the Mail boundary;
        # never infer an unknown or held address to be a legacy mailbox.
        if registry.owner_ref is None or registry.source_ref is None:
            raise ManagedMailError(409, "recipient_unavailable", "Recipient ownership cannot be verified")
        try:
            owner_id = int(registry.owner_ref)
            source_id = int(registry.source_ref)
        except ValueError as exc:
            raise ManagedMailError(409, "recipient_unavailable", "Recipient ownership cannot be verified") from exc
        from hysp_mail.database.models.mail_group import MailGroup, MailGroupAlias
        from hysp_mail.database.models.user import User
        from hysp_mail.database.models.user_email_alias import UserEmailAlias

        if registry.owner_kind == "user_primary":
            owner = db.get(User, source_id)
            verified = owner is not None and owner.id == owner_id and owner.is_active and owner.email == normalized
        elif registry.owner_kind == "user_alias":
            alias = db.get(UserEmailAlias, source_id)
            owner = db.get(User, owner_id)
            verified = alias is not None and owner is not None and owner.is_active and alias.user_id == owner.id and alias.email == normalized
        elif registry.owner_kind == "group_primary":
            owner = db.get(MailGroup, source_id)
            verified = owner is not None and owner.id == owner_id and owner.is_active and owner.email == normalized
        else:
            alias = db.get(MailGroupAlias, source_id)
            owner = db.get(MailGroup, owner_id)
            verified = alias is not None and owner is not None and owner.is_active and alias.group_id == owner.id and alias.email == normalized
        if not verified:
            raise ManagedMailError(409, "recipient_unavailable", "Recipient ownership cannot be verified")
        # The worker stores this as an ordinary {domain}/{handle}/ object.
        # Ingestion attaches it to the verified legacy owner. No managed receipt.
        return {"managed": False}
    if registry.owner_kind != OWNER_MANAGED_MAILBOX or registry.owner_ref is None:
        raise ManagedMailError(409, "recipient_unavailable", "Recipient ownership cannot be verified")
    try:
        resource_id = int(registry.owner_ref)
    except ValueError as exc:
        raise ManagedMailError(409, "recipient_unavailable", "Recipient ownership cannot be verified") from exc

    _signing_key()  # Never allocate managed receipts without a verifiable claim.
    resource = db.query(ManagedMailResource).filter(ManagedMailResource.id == resource_id).populate_existing().with_for_update().one_or_none()
    registry = db.query(AddressRegistry).filter(AddressRegistry.normalized_address == normalized).populate_existing().with_for_update().one_or_none()
    if resource is None:
        raise ManagedMailError(409, "recipient_unavailable", "Recipient cannot receive managed mail")
    _assert_resource_access(principal, resource)
    assert_current_service_identity(db, principal, INGRESS_SCOPE)
    if (
        registry is None
        or registry.service_identity_id != principal.identity_id
        or registry.state != ADDRESS_ASSIGNED
        or registry.owner_kind != OWNER_MANAGED_MAILBOX
        or registry.owner_ref != str(resource.id)
        or registry.address_kind != "managed"
        or registry.source_ref != resource.platform_resource_ref
        or registry.service_identity_id != resource.service_identity_id
        or resource.normalized_address != normalized
        or registry.managed_resource_ref != resource.platform_resource_ref
        or registry.organization_ref != resource.organization_ref
        or registry.beneficiary_ref != resource.beneficiary_ref
        or resource.lifecycle_state not in {RESOURCE_ACTIVE, RESOURCE_READ_ONLY}
        or resource.current_epoch_id is None
    ):
        raise ManagedMailError(409, "recipient_unavailable", "Recipient cannot receive managed mail")
    now = utcnow()
    if (
        resource.read_access_until is None
        or (_as_utc(resource.read_access_until) or now) <= now
        or effective_restriction(resource, now=now) == SUSPENSION_ALL
    ):
        raise ManagedMailError(409, "recipient_unavailable", "Recipient cannot receive managed mail")
    epoch = (
        db.query(ManagedMailEpoch)
        .filter(ManagedMailEpoch.id == resource.current_epoch_id, ManagedMailEpoch.resource_id == resource.id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    if epoch is None or epoch.state != EPOCH_ACTIVE:
        raise ManagedMailError(409, "recipient_unavailable", "Recipient epoch cannot receive mail")
    if db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) is not None:
        raise ManagedMailError(409, "recipient_unavailable", "Recipient epoch has been purged")
    record_storage_target(db, epoch, storage_backend, physical_account, bucket)

    receipt_id = generate_snowflake_id()
    expires_at = min(now + _RECEIPT_TTL, _as_utc(resource.read_access_until) or now)
    object_key = f"managed/{resource.id}/{epoch.id}/inbound/{receipt_id}.eml"
    receipt = ManagedMailInboundReceipt(
        id=receipt_id,
        resource_id=resource.id,
        epoch_id=epoch.id,
        normalized_address=normalized,
        registry_revision=registry.revision,
        storage_backend=storage_backend,
        physical_account=physical_account,
        bucket=bucket,
        object_key=object_key,
        status="pending",
        write_state="unadmitted",
        created_at=now,
        expires_at=expires_at,
    )
    db.add(receipt)
    payload = {
        "aud": _CLAIM_AUDIENCE,
        "receipt_id": str(receipt.id),
        "resource_id": str(receipt.resource_id),
        "epoch_id": str(receipt.epoch_id),
        "registry_revision": receipt.registry_revision,
        "address": receipt.normalized_address,
        "storage_backend": receipt.storage_backend,
        "physical_account": receipt.physical_account,
        "bucket": receipt.bucket,
        "object_key": receipt.object_key,
        "issued_at": now.astimezone(UTC).isoformat(),
        "expires_at": expires_at.astimezone(UTC).isoformat(),
    }
    response = {
        "managed": True,
        "receipt_id": str(receipt.id),
        "managed_resource_id": str(receipt.resource_id),
        "managed_epoch_id": str(receipt.epoch_id),
        "registry_revision": receipt.registry_revision,
        "storage_backend": receipt.storage_backend,
        "physical_account": receipt.physical_account,
        "bucket": receipt.bucket,
        "object_key": receipt.object_key,
        "expires_at": expires_at.isoformat(),
        "signed_claim": _claim(payload, _signing_key()),
    }
    db.commit()
    return response


def _locked_write_receipt(
    db: Session, *, principal: ManagedServicePrincipal, receipt_id: int, claim: str
) -> tuple[ManagedMailResource, ManagedMailEpoch, ManagedMailInboundReceipt]:
    """Serialize admission/completion against sealing and purge (resource, epoch, receipt)."""
    locator = db.get(ManagedMailInboundReceipt, receipt_id)
    if locator is None:
        raise ManagedMailError(404, "receipt_not_found", "Managed inbound receipt not found")
    resource = db.query(ManagedMailResource).filter(ManagedMailResource.id == locator.resource_id).populate_existing().with_for_update().one_or_none()
    if resource is None:
        raise ManagedMailError(409, "receipt_unavailable", "Managed inbound receipt is unavailable")
    _assert_resource_access(principal, resource)
    assert_current_service_identity(db, principal, INGRESS_SCOPE)
    epoch = (
        db.query(ManagedMailEpoch)
        .filter(ManagedMailEpoch.id == locator.epoch_id, ManagedMailEpoch.resource_id == resource.id)
        .populate_existing()
        .with_for_update()
        .one_or_none()
    )
    receipt = (
        db.query(ManagedMailInboundReceipt).filter(ManagedMailInboundReceipt.id == receipt_id).populate_existing().with_for_update().one_or_none()
    )
    if (
        epoch is None
        or receipt is None
        or receipt.resource_id != resource.id
        or receipt.epoch_id != epoch.id
        or receipt.normalized_address != resource.normalized_address
        or not isinstance(claim, str)
        or len(claim) > 4096
        or not verify_receipt_claim(claim, receipt, stored_at=receipt.write_admitted_at if receipt.write_state == "stored" else receipt.created_at)
    ):
        raise ManagedMailError(409, "receipt_unavailable", "Managed inbound receipt binding is invalid")
    return resource, epoch, receipt


def admit_inbound_write(db: Session, *, principal: ManagedServicePrincipal, receipt_id: int, claim: str) -> dict[str, Any]:
    """One-shot durable write intent. Commit BEFORE returning permission for provider PUT.

    No retry admission is possible after an ambiguous outcome. Even a failed
    Worker/process cannot silently reuse this key after purge's empty listing.
    """
    resource, epoch, receipt = _locked_write_receipt(db, principal=principal, receipt_id=receipt_id, claim=claim)
    now = utcnow()
    if (
        receipt.write_state != "unadmitted"
        or receipt.status != "pending"
        or epoch.state != EPOCH_ACTIVE
        or resource.current_epoch_id != epoch.id
        or resource.lifecycle_state not in {RESOURCE_ACTIVE, RESOURCE_READ_ONLY}
        or resource.read_access_until is None
        or (_as_utc(resource.read_access_until) or now) <= now
        or effective_restriction(resource, now=now) == SUSPENSION_ALL
        or _as_utc(receipt.expires_at) is None
        or (_as_utc(receipt.expires_at) or now) <= now
        or db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) is not None
    ):
        raise ManagedMailError(409, "write_not_admitted", "Managed inbound write is not admissible")
    receipt.write_state = "writing"
    receipt.write_admitted_at = now
    db.commit()
    return {"receipt_id": str(receipt.id), "write_state": "writing"}


def complete_inbound_write(db: Session, *, principal: ManagedServicePrincipal, receipt_id: int, claim: str) -> dict[str, Any]:
    """Acknowledge ONLY a confirmed provider PUT, never a failed or timed-out PUT.

    Completion of a sealed epoch leaves durable `stored` inventory for purge.
    This endpoint cannot conclude that an ambiguous PUT did not occur; only an
    independently proven provider write fence could safely clear that intent.
    """
    resource, epoch, receipt = _locked_write_receipt(db, principal=principal, receipt_id=receipt_id, claim=claim)
    if receipt.write_state == "stored":
        db.rollback()
        return {"receipt_id": str(receipt.id), "write_state": "stored", "replayed": True}
    if receipt.write_state != "writing" or receipt.write_admitted_at is None:
        raise ManagedMailError(409, "write_not_admitted", "Managed inbound write was not admitted")
    if epoch.state == EPOCH_PURGED or db.get(ManagedMailPurgeWatermark, (resource.id, epoch.id)) is not None:
        raise ManagedMailError(409, "receipt_unavailable", "Managed inbound epoch has already been purged")
    if epoch.state not in {EPOCH_ACTIVE, EPOCH_SEALED, EPOCH_PURGING}:
        raise ManagedMailError(409, "receipt_unavailable", "Managed inbound epoch is unavailable")
    receipt.write_state = "stored"
    receipt.write_completed_at = utcnow()
    db.commit()
    return {"receipt_id": str(receipt.id), "write_state": "stored", "replayed": False}
