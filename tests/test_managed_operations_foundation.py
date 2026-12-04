"""Fail-closed Stage 3 inventory, encryption and transactional facts."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import hysp_mail.database.models  # noqa: F401
from hysp_mail.database.connection import Base
from hysp_mail.database.models.managed_mail import ManagedMailEpoch
from hysp_mail.database.models.managed_operations import ManagedMailOutbox, ManagedOutboundOperation
from hysp_mail.features.managed_mail.crypto import SealedContent, open_content, seal_content
from hysp_mail.features.managed_mail.outbox import claim_facts, complete_fact, record_fact
from hysp_mail.features.managed_mail.purge import PurgeBlocked, _remove_operation_content


class FakeWrapper:
    def __init__(self):
        self.keys = {"v1": AESGCM.generate_key(bit_length=256)}
        self.current = "v1"

    def wrap(self, key: bytes, *, context: bytes) -> tuple[str, bytes]:
        nonce = b"0" * 12
        return self.current, nonce + AESGCM(self.keys[self.current]).encrypt(nonce, key, context)

    def unwrap(self, version: str, wrapped_key: bytes, *, context: bytes) -> bytes:
        return AESGCM(self.keys[version]).decrypt(wrapped_key[:12], wrapped_key[12:], context)


def test_envelope_binds_operation_epoch_and_key_rotation():
    wrapper = FakeWrapper()
    sealed = seal_content(
        b"private@example.com\0subject\0body", wrapper=wrapper, resource_id=13, epoch_id=14, operation_id="op-1", purpose="outbound"
    )
    wrapper.keys["v2"] = AESGCM.generate_key(bit_length=256)
    wrapper.current = "v2"
    assert b"private@example.com" not in sealed.ciphertext
    assert open_content(sealed, wrapper=wrapper, resource_id=13, epoch_id=14, operation_id="op-1", purpose="outbound").endswith(b"body")
    for field in ("resource_id", "epoch_id", "operation_id", "purpose"):
        bindings = {"resource_id": 13, "epoch_id": 14, "operation_id": "op-1", "purpose": "outbound"}
        bindings[field] = {"resource_id": 15, "epoch_id": 16, "operation_id": "op-2", "purpose": "export"}[field]
        with pytest.raises(InvalidTag):
            open_content(sealed, wrapper=wrapper, **bindings)
    tampered = SealedContent(
        sealed.encryption_version,
        sealed.key_version,
        sealed.nonce,
        sealed.wrapped_dek,
        sealed.ciphertext[:-1] + bytes([sealed.ciphertext[-1] ^ 1]),
    )
    with pytest.raises(InvalidTag):
        open_content(tampered, wrapper=wrapper, resource_id=13, epoch_id=14, operation_id="op-1", purpose="outbound")
    with pytest.raises(ValueError, match="limit"):
        seal_content(b"x" * (512 * 1024 + 1), wrapper=wrapper, resource_id=13, epoch_id=14, operation_id="op", purpose="outbound")


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session
    engine.dispose()


def test_event_allowlist_and_lease_fence(db):
    with pytest.raises(ValueError):
        record_fact(
            db, kind="outbound.recipient_accepted", resource_id=1, epoch_id=2, operation_id="op", details={"recipient": "private@example.com"}
        )
    with pytest.raises(ValueError):
        record_fact(
            db,
            kind="resource.suspended",
            resource_id=1,
            epoch_id=2,
            operation_id="op",
            details={"resource_revision": 2, "mode": "all", "reason_code": "private@example.com"},
        )
    # An outbox row can be persisted in the same unit of work as an authoritative
    # change, never published from inside that transaction.
    record_fact(
        db,
        kind="outbound.recipient_accepted",
        resource_id=1,
        epoch_id=2,
        operation_id="op",
        details={"quantity": 1, "unit": "accepted_recipient", "provider": "resend", "outcome": "accepted"},
    )
    assert db.query(ManagedMailOutbox).count() == 1
    db.rollback()
    assert db.query(ManagedMailOutbox).count() == 0
    record_fact(
        db,
        kind="outbound.recipient_accepted",
        resource_id=1,
        epoch_id=2,
        operation_id="op",
        details={"quantity": 1, "unit": "accepted_recipient", "provider": "resend", "outcome": "accepted"},
    )
    db.commit()
    row = db.query(ManagedMailOutbox).one()
    assert "private@example.com" not in str(row.payload)
    assert row.payload_hash == hashlib.sha256(__import__("json").dumps(row.payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    event_id, token, attempt, payload = claim_facts(db)[0]
    assert payload["event_id"] == str(event_id)
    assert not complete_fact(db, event_id=event_id, token="wrong", attempt=attempt)
    assert not complete_fact(db, event_id=event_id, token=token, attempt=attempt - 1)
    assert complete_fact(db, event_id=event_id, token=token, attempt=attempt)
    assert claim_facts(db) == []


def test_purge_preserves_ambiguous_evidence_without_ciphertext(db):
    wrapper = FakeWrapper()
    sealed = seal_content(b"private@example.com", wrapper=wrapper, resource_id=13, epoch_id=14, operation_id="op", purpose="outbound")
    db.add(ManagedMailEpoch(id=14, resource_id=13, epoch_number=1, beneficiary_ref="person", state="purging", opened_at=datetime.now(UTC)))
    db.add(
        ManagedOutboundOperation(
            service_identity_id=11,
            operation_id="op",
            resource_id=13,
            epoch_id=14,
            kind="send",
            client_intent_hash="a" * 64,
            policy_version="v1",
            policy_snapshot={},
            provider_idempotency_key="idem-1",
            provider_window_ends_at=datetime.now(UTC) + timedelta(hours=23),
            encryption_version=sealed.encryption_version,
            key_version=sealed.key_version,
            nonce=sealed.nonce,
            wrapped_dek=sealed.wrapped_dek,
            ciphertext=sealed.ciphertext,
            status="dispatching",
        )
    )
    db.flush()
    with pytest.raises(PurgeBlocked, match="dispatch"):
        _remove_operation_content(db, 13, 14, 10, [])
    operation = db.get(ManagedOutboundOperation, (11, "op"))
    operation.status = "review_required"
    assert _remove_operation_content(db, 13, 14, 10, []) == ("destroying_outbound_content", 1)
    assert operation.ciphertext is None and operation.wrapped_dek is None and operation.client_intent_hash == "0" * 64
    assert operation.status == "review_required" and operation.content_purged_at is not None
