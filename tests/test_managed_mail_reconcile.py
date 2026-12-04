"""Provider-evidence recovery and bounded stored-receipt indexing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from test_managed_mail_receipt import RAW, _metadata, _preflight
from test_managed_mail_receipt import boundary as receipt_boundary

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import EPOCH_SEALED, ManagedMailInboundReceipt
from hysp_mail.features.managed_mail.ingest import ManagedInboundUnverifiable
from hysp_mail.features.managed_mail.receipt import admit_inbound_write, complete_inbound_write
from hysp_mail.features.managed_mail.reconcile import reconcile_stored_receipts, recover_admitted_write

boundary = receipt_boundary


def test_recover_write_only_from_exact_provider_evidence(boundary):
    db, _resource, _epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    receipt_id = int(payload["receipt_id"])
    admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    metadata = _metadata(boundary, payload)
    with patch("hysp_mail.features.managed_mail.reconcile.get_object_metadata", return_value=metadata) as head:
        assert recover_admitted_write(db, receipt_id=receipt_id) == "stored"
        head.assert_called_once_with("test-inbound", payload["object_key"], backend="r2", physical_account="a" * 32)
    assert recover_admitted_write(db, receipt_id=receipt_id) == "stored"
    assert db.get(ManagedMailInboundReceipt, receipt_id).write_completed_at is not None
    assert complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])["replayed"]


@pytest.mark.parametrize("invalid", ["absent", "wrong-claim", "wrong-account", "no-time"])
def test_recovery_keeps_ambiguous_write_blocking(boundary, monkeypatch, invalid):
    db, _resource, _epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    receipt_id = int(payload["receipt_id"])
    admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    metadata = _metadata(boundary, payload)
    if invalid == "absent":
        head_result = OSError("no provider evidence")
    else:
        if invalid == "wrong-claim":
            metadata["Metadata"]["managed_receipt_claim"] = "forged.claim"
        elif invalid == "no-time":
            metadata.pop("LastModified")
        elif invalid == "wrong-account":
            monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{'b' * 32}.r2.cloudflarestorage.com")
            from hysp_mail.config.settings import get_settings

            get_settings.cache_clear()
        head_result = metadata
    with patch(
        "hysp_mail.features.managed_mail.reconcile.get_object_metadata",
        side_effect=head_result if isinstance(head_result, Exception) else None,
        return_value=None if isinstance(head_result, Exception) else head_result,
    ):
        with pytest.raises((ManagedInboundUnverifiable, OSError)):
            recover_admitted_write(db, receipt_id=receipt_id)
    db.rollback()
    assert db.get(ManagedMailInboundReceipt, receipt_id).write_state == "writing"


def test_recovery_accepts_admitted_put_after_expiry_and_sealed_epoch(boundary):
    db, _resource, epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    receipt_id = int(payload["receipt_id"])
    admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    # The signed expiry remains immutable; an admitted PUT may arrive afterward.
    receipt = db.get(ManagedMailInboundReceipt, receipt_id)
    metadata = _metadata(boundary, payload)
    metadata["LastModified"] = receipt.expires_at + timedelta(seconds=1)
    epoch.state = EPOCH_SEALED
    epoch.sealed_at = datetime.now(UTC)
    db.commit()
    with (
        patch("hysp_mail.features.managed_mail.reconcile.utcnow", return_value=receipt.expires_at + timedelta(seconds=2)),
        patch("hysp_mail.features.managed_mail.reconcile.get_object_metadata", return_value=metadata),
    ):
        assert recover_admitted_write(db, receipt_id=receipt_id) == "stored"
    assert db.get(ManagedMailInboundReceipt, receipt_id).write_state == "stored"
    with patch("hysp_mail.features.managed_mail.reconcile.get_object_metadata") as head:
        result = reconcile_stored_receipts(db, resource_id=epoch.resource_id, epoch_id=epoch.id)
        assert (result.scanned, result.indexed, result.blocked) == (1, 0, 1)
        head.assert_not_called()
    assert db.query(MailMessage).count() == 0


def test_reconcile_stored_receipts_reuses_managed_evidence_and_is_idempotent(boundary):
    db, resource, epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    receipt_id = int(payload["receipt_id"])
    admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    metadata = _metadata(boundary, payload)
    metadata["Metadata"]["envelopeFrom"] = "sender@example.net"
    with (
        patch("hysp_mail.features.managed_mail.reconcile.get_object_metadata", return_value=metadata),
        patch("hysp_mail.features.managed_mail.ingest.get_object_metadata", return_value=metadata),
        patch("hysp_mail.features.managed_mail.ingest.fetch_eml", return_value=RAW),
    ):
        first = reconcile_stored_receipts(db, resource_id=resource.id, epoch_id=epoch.id)
        second = reconcile_stored_receipts(db, resource_id=resource.id, epoch_id=epoch.id)
    assert (first.scanned, first.indexed, first.blocked) == (1, 1, 0)
    assert (second.scanned, second.indexed, second.blocked) == (0, 0, 0)
    message = db.query(MailMessage).one()
    assert message.managed_receipt_id == receipt_id
    assert message.envelope_from == "sender@example.net"


def test_reconcile_blocks_when_sender_metadata_is_missing(boundary):
    db, resource, epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    receipt_id = int(payload["receipt_id"])
    admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    with (
        patch("hysp_mail.features.managed_mail.reconcile.get_object_metadata", return_value=_metadata(boundary, payload)),
        patch("hysp_mail.features.managed_mail.ingest.fetch_eml") as fetch,
    ):
        result = reconcile_stored_receipts(db, resource_id=resource.id, epoch_id=epoch.id)
    assert (result.scanned, result.indexed, result.blocked) == (1, 0, 1)
    assert db.get(ManagedMailInboundReceipt, receipt_id).status == "pending"
    fetch.assert_not_called()


def test_reconcile_pages_past_blocked_receipts_and_retries_from_start(boundary):
    db, resource, epoch, _registry, principal = boundary
    blocked = _preflight(boundary)
    ready = _preflight(boundary)
    for payload in (blocked, ready):
        receipt_id = int(payload["receipt_id"])
        admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
        complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    metadata = {}
    for payload in (blocked, ready):
        row = _metadata(boundary, payload)
        row["Metadata"]["envelopeFrom"] = "sender@example.net"
        metadata[payload["object_key"]] = row

    def get_metadata(_bucket, object_key, **_kwargs):
        if object_key == blocked["object_key"] and not recovered:
            raise OSError("provider temporarily unavailable")
        return metadata[object_key]

    recovered = False
    with (
        patch("hysp_mail.features.managed_mail.reconcile.get_object_metadata", side_effect=get_metadata),
        patch("hysp_mail.features.managed_mail.ingest.get_object_metadata", side_effect=get_metadata),
        patch("hysp_mail.features.managed_mail.ingest.fetch_eml", return_value=RAW),
    ):
        first = reconcile_stored_receipts(db, resource_id=resource.id, epoch_id=epoch.id, batch_size=1)
        assert (first.scanned, first.indexed, first.blocked, first.next_id) == (1, 0, 1, int(blocked["receipt_id"]))
        second = reconcile_stored_receipts(db, resource_id=resource.id, epoch_id=epoch.id, batch_size=1, after_id=first.next_id)
        assert (second.scanned, second.indexed, second.blocked, second.next_id) == (1, 1, 0, None)
        recovered = True
        retry = reconcile_stored_receipts(db, resource_id=resource.id, epoch_id=epoch.id, batch_size=1)
        assert (retry.scanned, retry.indexed, retry.blocked, retry.next_id) == (1, 1, 0, None)
    assert db.query(MailMessage).count() == 2
    assert all(db.get(ManagedMailInboundReceipt, int(payload["receipt_id"])).status == "indexed" for payload in (blocked, ready))


def test_reconcile_rejects_unrelated_epoch(boundary):
    db, resource, epoch, _registry, _principal = boundary
    with pytest.raises(ManagedInboundUnverifiable):
        reconcile_stored_receipts(db, resource_id=resource.id, epoch_id=epoch.id + 1)
    assert db.query(MailMessage).count() == 0


def test_reconcile_blocks_after_transfer_before_fetch(boundary):
    db, resource, epoch, _registry, principal = boundary
    payload = _preflight(boundary)
    receipt_id = int(payload["receipt_id"])
    admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    complete_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=payload["signed_claim"])
    epoch.state = EPOCH_SEALED
    epoch.sealed_at = datetime.now(UTC)
    db.commit()
    with patch("hysp_mail.features.managed_mail.reconcile.get_object_metadata") as head:
        result = reconcile_stored_receipts(db, resource_id=resource.id, epoch_id=epoch.id)
        head.assert_not_called()
    assert (result.scanned, result.indexed, result.blocked) == (1, 0, 1)
    assert db.get(ManagedMailInboundReceipt, receipt_id).status == "pending"
    assert db.query(MailMessage).count() == 0
