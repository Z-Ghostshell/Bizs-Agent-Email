"""Real PostgreSQL serialization tests for managed receipts, ingestion, and purge.

Set HYSP_MAIL_TEST_POSTGRES_URL to a *local test database*. Each test gets a fresh
schema and independent connections; the fake object store never calls R2/Azure.
The receipt, ingest, and purge modules are integrated by the parent branch.
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.managed_service import ManagedServicePrincipal
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    EPOCH_ACTIVE,
    EPOCH_PURGED,
    EPOCH_SEALED,
    RESOURCE_ACTIVE,
    RESOURCE_PURGED,
    AddressClaim,
    AddressRegistry,
    ManagedMailEpoch,
    ManagedMailEpochPhysicalTarget,
    ManagedMailEpochStorageTarget,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.features.managed_mail.service import ManagedMailError, transition_resource
from hysp_mail.utils.snowflake import generate_snowflake_id

pytestmark = pytest.mark.integration
# These independently owned modules are integrated by the parent branch. Keep
# this test-only commit collectible before that integration; once present, all
# PostgreSQL lock and watermark assertions run rather than being mocked away.
ingest = pytest.importorskip("hysp_mail.features.managed_mail.ingest")
purge = pytest.importorskip("hysp_mail.features.managed_mail.purge")
receipt = pytest.importorskip("hysp_mail.features.managed_mail.receipt")
_POSTGRES_URL_ENV = "HYSP_MAIL_TEST_POSTGRES_URL"
_ADDRESS = "race-agent@bizs.app"
_BUCKET = "test-inbound"
_ACCOUNT = "a" * 32
_RAW = (
    b"From: Sender <sender@example.net>\r\n"
    b"To: race-agent@bizs.app\r\n"
    b"Subject: Concurrent delivery\r\n"
    b"Message-ID: <managed-race@example.net>\r\n"
    b"\r\n"
    b"Private content\r\n"
)


@pytest.fixture
def postgres_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    raw_url = os.environ.get(_POSTGRES_URL_ENV)
    if not raw_url:
        pytest.skip(f"set {_POSTGRES_URL_ENV} to run PostgreSQL concurrency tests")
    url = make_url(raw_url)
    if url.get_backend_name() != "postgresql" or url.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail(f"{_POSTGRES_URL_ENV} must point to a local PostgreSQL test database")
    url = url.set(drivername="postgresql+psycopg2").difference_update_query(["options"])
    schema = f"managed_receipt_race_{uuid.uuid4().hex}"
    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 5, "options": f"-csearch_path={schema} -cstatement_timeout=15000 -clock_timeout=10000"},
    )
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    monkeypatch.setenv("R2_INBOUND_BUCKET", _BUCKET)
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{_ACCOUNT}.r2.cloudflarestorage.com")
    monkeypatch.setenv("MANAGED_MAIL_RECEIPT_SIGNING_KEY", "managed-mail-postgres-races-only-signing-key")
    get_settings.cache_clear()
    created = False
    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT current_schema()")) == schema
            Base.metadata.create_all(connection)
        yield engine
    finally:
        try:
            if created:
                with engine.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()
            get_settings.cache_clear()


@pytest.fixture
def sessions(postgres_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=postgres_engine)


@pytest.fixture
def principal(sessions: sessionmaker[Session]) -> ManagedServicePrincipal:
    identity_id = generate_snowflake_id()
    scopes = frozenset({"managed-mail:claims", "managed-mail:resources", "managed-mail:read", "managed-mail:ingress"})
    with sessions.begin() as db:
        db.add(
            PlatformServiceIdentity(
                id=identity_id,
                name=f"receipt-race-{identity_id}",
                credential_hash="a" * 64,
                credential_prefix=f"race_{identity_id}"[:20],
                scopes=sorted(scopes),
                allowed_domain="bizs.app",
                environment="test",
            )
        )
    return ManagedServicePrincipal(identity_id, f"receipt-race-{identity_id}", scopes, "bizs.app", None, 1, "a" * 64)


@pytest.fixture
def active_mailbox(sessions: sessionmaker[Session], principal: ManagedServicePrincipal) -> tuple[int, int]:
    """A real assigned, active control-plane projection with an unexpired entitlement."""
    resource_id, epoch_id, claim_id = (generate_snowflake_id() for _ in range(3))
    now = datetime.now(UTC)
    with sessions.begin() as db:
        db.add(
            AddressClaim(
                id=claim_id,
                service_identity_id=principal.identity_id,
                normalized_address=_ADDRESS,
                local_part="race-agent",
                domain="bizs.app",
                organization_ref="org_1",
                beneficiary_ref="person_1",
                status="approved",
                policy_version="managed-mail-v1",
                review_class="automatic",
                expires_at=now + timedelta(hours=1),
            )
        )
        db.add(
            AddressRegistry(
                normalized_address=_ADDRESS,
                state=ADDRESS_ASSIGNED,
                address_kind="managed",
                owner_kind="managed_mailbox",
                owner_ref=str(resource_id),
                source_ref="mailbox_1",
                service_identity_id=principal.identity_id,
                organization_ref="org_1",
                beneficiary_ref="person_1",
                claim_id=claim_id,
                managed_resource_ref="mailbox_1",
                revision=2,
                policy_version="managed-mail-v1",
            )
        )
        db.add(
            ManagedMailResource(
                id=resource_id,
                service_identity_id=principal.identity_id,
                platform_resource_ref="mailbox_1",
                normalized_address=_ADDRESS,
                provisioning_claim_id=claim_id,
                organization_ref="org_1",
                beneficiary_ref="person_1",
                lifecycle_state=RESOURCE_ACTIVE,
                current_epoch_id=epoch_id,
                revision=2,
                applied_entitlement_revision=1,
                term_expires_at=now + timedelta(days=1),
                read_access_until=now + timedelta(days=2),
                recovery_expires_at=now + timedelta(days=4),
            )
        )
        db.flush()
        db.add(
            ManagedMailEpoch(
                id=epoch_id,
                resource_id=resource_id,
                epoch_number=1,
                beneficiary_ref="person_1",
                state=EPOCH_ACTIVE,
                opened_at=now,
                storage_targets_initialized=True,
                physical_targets_initialized=True,
            )
        )
        db.add(ManagedMailEpochStorageTarget(resource_id=resource_id, epoch_id=epoch_id, storage_backend="r2", bucket=_BUCKET))
        db.add(
            ManagedMailEpochPhysicalTarget(
                resource_id=resource_id, epoch_id=epoch_id, storage_backend="r2", physical_account=_ACCOUNT, bucket=_BUCKET
            )
        )
    return resource_id, epoch_id


def _second_due_mailbox(sessions: sessionmaker[Session], principal: ManagedServicePrincipal, now: datetime) -> tuple[int, int]:
    resource_id, epoch_id, claim_id = (generate_snowflake_id() for _ in range(3))
    address = "second-race-agent@bizs.app"
    with sessions.begin() as db:
        db.add(
            AddressClaim(
                id=claim_id,
                service_identity_id=principal.identity_id,
                normalized_address=address,
                local_part="second-race-agent",
                domain="bizs.app",
                organization_ref="org_1",
                beneficiary_ref="person_2",
                status="approved",
                policy_version="managed-mail-v1",
                review_class="automatic",
            )
        )
        db.add(
            AddressRegistry(
                normalized_address=address,
                state=ADDRESS_ASSIGNED,
                address_kind="managed",
                owner_kind="managed_mailbox",
                owner_ref=str(resource_id),
                source_ref="mailbox_2",
                service_identity_id=principal.identity_id,
                organization_ref="org_1",
                beneficiary_ref="person_2",
                claim_id=claim_id,
                managed_resource_ref="mailbox_2",
                policy_version="managed-mail-v1",
            )
        )
        db.add(
            ManagedMailResource(
                id=resource_id,
                service_identity_id=principal.identity_id,
                platform_resource_ref="mailbox_2",
                normalized_address=address,
                provisioning_claim_id=claim_id,
                organization_ref="org_1",
                beneficiary_ref="person_2",
                lifecycle_state=RESOURCE_ACTIVE,
                current_epoch_id=epoch_id,
                read_access_until=now - timedelta(days=1),
            )
        )
        db.flush()
        db.add(
            ManagedMailEpoch(
                id=epoch_id,
                resource_id=resource_id,
                epoch_number=1,
                beneficiary_ref="person_2",
                state=EPOCH_ACTIVE,
                opened_at=now - timedelta(days=30),
                storage_targets_initialized=True,
                physical_targets_initialized=True,
            )
        )
        db.add(ManagedMailEpochStorageTarget(resource_id=resource_id, epoch_id=epoch_id, storage_backend="r2", bucket=_BUCKET))
        db.add(
            ManagedMailEpochPhysicalTarget(
                resource_id=resource_id, epoch_id=epoch_id, storage_backend="r2", physical_account=_ACCOUNT, bucket=_BUCKET
            )
        )
    return resource_id, epoch_id


def _preflight(sessions: sessionmaker[Session], principal: ManagedServicePrincipal) -> dict[str, Any]:
    with sessions() as db:
        return receipt.preflight_inbound_receipt(
            db,
            principal=principal,
            address=_ADDRESS,
            storage_backend="r2",
            physical_account=_ACCOUNT,
            bucket=_BUCKET,
        )


def _admit_and_complete(sessions: sessionmaker[Session], principal: ManagedServicePrincipal, claim: dict[str, Any]) -> None:
    with sessions() as db:
        receipt.admit_inbound_write(db, principal=principal, receipt_id=int(claim["receipt_id"]), claim=claim["signed_claim"])
        receipt.complete_inbound_write(db, principal=principal, receipt_id=int(claim["receipt_id"]), claim=claim["signed_claim"])


def _transfer(db: Session, principal: ManagedServicePrincipal, resource_id: int) -> None:
    result = transition_resource(
        db,
        principal=principal,
        operation_id="race-transfer",
        resource_id=resource_id,
        action="transfer",
        expected_revision=2,
        entitlement_revision=None,
        actor_ref="actor_1",
        reason_code=None,
        beneficiary_ref="person_2",
        safety_suspension_mode=None,
        term_expires_at=None,
        read_access_until=None,
        recovery_expires_at=None,
        old_epoch_purge_at=datetime.now(UTC) + timedelta(days=3),
    )
    assert result.response["beneficiary_ref"] == "person_2"


@contextmanager
def _pause_after_insert(engine: Engine, table: str, entered: threading.Event, release: threading.Event) -> Iterator[threading.local]:
    """Pause only the marked writer after its INSERT, while its resource row lock is held."""
    worker = threading.local()

    def after_insert(_conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _executemany: bool) -> None:
        if getattr(worker, "pause", False) and statement.lstrip().lower().startswith(f"insert into {table}"):
            worker.pause = False
            entered.set()
            assert release.wait(timeout=10), f"timed out releasing {table} insert"

    event.listen(engine, "after_cursor_execute", after_insert)
    try:
        yield worker
    finally:
        release.set()
        event.remove(engine, "after_cursor_execute", after_insert)


@contextmanager
def _pause_after_update(engine: Engine, table: str, entered: threading.Event, release: threading.Event) -> Iterator[threading.local]:
    """Pause a transition after the row update, holding its resource and epoch locks."""
    worker = threading.local()

    def after_update(_conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _executemany: bool) -> None:
        if getattr(worker, "pause", False) and statement.lstrip().lower().startswith(f"update {table} "):
            worker.pause = False
            entered.set()
            assert release.wait(timeout=10), f"timed out releasing {table} update"

    event.listen(engine, "after_cursor_execute", after_update)
    try:
        yield worker
    finally:
        release.set()
        event.remove(engine, "after_cursor_execute", after_update)


def _backend_pid(db: Session) -> int:
    pid = db.scalar(text("SELECT pg_backend_pid()"))
    assert pid is not None
    return pid


def _assert_blocked_by(engine: Engine, waiter_pid: int, blocker_pid: int) -> None:
    """Check actual PostgreSQL row-lock contention, not merely unfinished futures."""
    deadline = time.monotonic() + 5
    last: tuple[Any, ...] | None = None
    while time.monotonic() < deadline:
        with engine.connect() as monitor:
            last = monitor.execute(
                text("SELECT pg_blocking_pids(:pid), wait_event_type FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": waiter_pid},
            ).one_or_none()
        if last and blocker_pid in last[0] and last[1] == "Lock":
            return
        time.sleep(0.02)
    pytest.fail(f"backend {waiter_pid} did not wait for resource lock held by {blocker_pid}; observed {last}")


def _run_purge(sessions: sessionmaker[Session], resource_id: int, epoch_id: int, *, now: datetime) -> purge.PurgeProgress:
    with sessions() as db:
        return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=now)


class _FakeObjects:
    """Safe in-process object inventory for the purge worker; no external storage."""

    def __init__(self) -> None:
        self.keys: set[str] = set()
        self.deleted: list[str] = []

    def list_object_keys_page(
        self, bucket: str, prefix: str, *, limit: int, backend: str, physical_account: str, continuation_token: str | None = None
    ) -> tuple[list[str], str | None]:
        assert (backend, physical_account, bucket, continuation_token) == ("r2", _ACCOUNT, _BUCKET, None)
        keys = sorted(key for key in self.keys if key.startswith(prefix))
        return keys[:limit], "next" if len(keys) > limit else None

    def delete_object(self, bucket: str, key: str, *, backend: str, physical_account: str) -> None:
        assert (backend, physical_account, bucket) == ("r2", _ACCOUNT, _BUCKET)
        self.deleted.append(key)
        self.keys.remove(key)


@pytest.fixture
def objects(monkeypatch: pytest.MonkeyPatch) -> _FakeObjects:
    fake = _FakeObjects()
    monkeypatch.setattr(purge.object_store, "list_object_keys_page", fake.list_object_keys_page)
    monkeypatch.setattr(purge.object_store, "delete_object", fake.delete_object)
    return fake


def _notification(claim: dict[str, Any]) -> dict[str, Any]:
    return {
        "envelopeTo": _ADDRESS,
        "envelopeFrom": "sender@example.net",
        "objectKey": claim["object_key"],
        "r2Bucket": _BUCKET,
        "rawSize": len(_RAW),
        "receipt_id": claim["receipt_id"],
        "signed_claim": claim["signed_claim"],
        "managed_resource_id": claim["managed_resource_id"],
        "managed_epoch_id": claim["managed_epoch_id"],
        "registry_revision": claim["registry_revision"],
        "storage_backend": "r2",
        "physical_account": _ACCOUNT,
        "bucket": _BUCKET,
    }


def _stub_ingest_storage(monkeypatch: pytest.MonkeyPatch, sessions: sessionmaker[Session], claim: dict[str, Any], objects: _FakeObjects) -> None:
    receipt_id = int(claim["receipt_id"])
    with sessions() as db:
        row = db.get(ManagedMailInboundReceipt, receipt_id)
        assert row is not None
        uploaded_at = row.created_at + timedelta(seconds=1)
    objects.keys.add(claim["object_key"])

    def metadata(bucket: str, key: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        assert (bucket, key) == (_BUCKET, claim["object_key"])
        return {
            "ContentLength": len(_RAW),
            "LastModified": uploaded_at,
            "Metadata": {
                "managed_receipt_id": str(claim["receipt_id"]),
                "managed_receipt_claim": claim["signed_claim"],
                "managed_resource_id": str(claim["managed_resource_id"]),
                "managed_epoch_id": str(claim["managed_epoch_id"]),
                "registry_revision": str(claim["registry_revision"]),
                "storage_backend": "r2",
                "physical_account": _ACCOUNT,
                "bucket": _BUCKET,
            },
        }

    monkeypatch.setattr(ingest, "get_object_metadata", metadata)
    monkeypatch.setattr(ingest, "fetch_eml", lambda bucket, key, *, backend=None, physical_account=None, max_bytes=None: _RAW)


def test_due_purge_rotates_past_unverifiable_epoch(
    sessions: sessionmaker[Session], principal: ManagedServicePrincipal, active_mailbox: tuple[int, int], objects: _FakeObjects
) -> None:
    first_resource_id, first_epoch_id = active_mailbox
    now = datetime.now(UTC) + timedelta(days=3)
    second_resource_id, second_epoch_id = _second_due_mailbox(sessions, principal, now)
    with sessions.begin() as db:
        first = db.get(ManagedMailEpoch, first_epoch_id)
        assert first is not None
        first.storage_targets_initialized = False
        first.last_purge_attempt_at = now - timedelta(hours=3)
        second = db.get(ManagedMailEpoch, second_epoch_id)
        assert second is not None
        second.last_purge_attempt_at = now - timedelta(hours=2)

    with sessions() as db:
        results = purge.purge_due_epochs(db, batch_size=2, max_epochs=2, now=now)
    assert [(result.resource_id, result.state) for result in results] == [(first_resource_id, "blocked"), (second_resource_id, "purged")]
    with sessions() as db:
        first = db.get(ManagedMailEpoch, first_epoch_id)
        assert first is not None and first.last_purge_attempt_at == now
        assert db.get(ManagedMailPurgeWatermark, (first_resource_id, first_epoch_id)) is None
        assert db.get(ManagedMailPurgeWatermark, (second_resource_id, second_epoch_id)) is not None
    with sessions() as db:
        assert purge.purge_due_epochs(db, max_epochs=2, now=now) == []
    assert objects.deleted == []


def test_concurrent_due_schedulers_skip_locked_epoch(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    active_mailbox: tuple[int, int],
    objects: _FakeObjects,
) -> None:
    first_resource_id, first_epoch_id = active_mailbox
    now = datetime.now(UTC) + timedelta(days=3)
    second_resource_id, second_epoch_id = _second_due_mailbox(sessions, principal, now)
    with sessions.begin() as db:
        first = db.get(ManagedMailEpoch, first_epoch_id)
        second = db.get(ManagedMailEpoch, second_epoch_id)
        assert first is not None and second is not None
        first.last_purge_attempt_at = now - timedelta(hours=3)
        second.last_purge_attempt_at = now - timedelta(hours=2)

    entered, release = threading.Event(), threading.Event()
    worker = threading.local()

    def pause_first(_conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _executemany: bool) -> None:
        if getattr(worker, "pause", False) and statement.lstrip().lower().startswith("update managed_mail_epochs"):
            worker.pause = False
            entered.set()
            assert release.wait(timeout=10), "timed out releasing claimed due epoch"

    event.listen(postgres_engine, "after_cursor_execute", pause_first)
    try:

        def first_scheduler() -> purge.PurgeProgress:
            worker.pause = True
            with sessions() as db:
                return purge.purge_due_epochs(db, batch_size=2, max_epochs=1, now=now)[0]

        def second_scheduler() -> purge.PurgeProgress:
            with sessions() as db:
                return purge.purge_due_epochs(db, batch_size=2, max_epochs=1, now=now)[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(first_scheduler)
            try:
                assert entered.wait(timeout=10), "first scheduler did not hold its candidate row lock"
                second = pool.submit(second_scheduler)
                other = second.result(timeout=5)
                assert (other.resource_id, other.epoch_id, other.state) == (second_resource_id, second_epoch_id, "purged")
                assert not first.done()
            finally:
                release.set()
            claimed = first.result(timeout=10)
        assert (claimed.resource_id, claimed.epoch_id, claimed.state) == (first_resource_id, first_epoch_id, "purged")
    finally:
        release.set()
        event.remove(postgres_engine, "after_cursor_execute", pause_first)

    with sessions() as db:
        assert db.get(ManagedMailPurgeWatermark, (first_resource_id, first_epoch_id)) is not None
        assert db.get(ManagedMailPurgeWatermark, (second_resource_id, second_epoch_id)) is not None
    assert objects.deleted == []


def test_preflight_receipt_serializes_with_transfer(
    postgres_engine: Engine, sessions: sessionmaker[Session], principal: ManagedServicePrincipal, active_mailbox: tuple[int, int]
) -> None:
    resource_id, original_epoch_id = active_mailbox
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}

    with _pause_after_insert(postgres_engine, "managed_mail_inbound_receipts", entered, release) as marker:

        def preflight() -> dict[str, Any]:
            with sessions() as db:
                pids["preflight"] = _backend_pid(db)
                marker.pause = True
                return receipt.preflight_inbound_receipt(
                    db, principal=principal, address=_ADDRESS, storage_backend="r2", physical_account=_ACCOUNT, bucket=_BUCKET
                )

        def transfer() -> None:
            with sessions() as db:
                pids["transfer"] = _backend_pid(db)
                started.set()
                _transfer(db, principal, resource_id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(preflight)
            try:
                assert entered.wait(timeout=10), "preflight did not insert a receipt"
                second = pool.submit(transfer)
                assert started.wait(timeout=10)
                _assert_blocked_by(postgres_engine, pids["transfer"], pids["preflight"])
                assert not second.done()
            finally:
                release.set()
            claim = first.result(timeout=10)
            second.result(timeout=10)

    with sessions() as db:
        resource = db.get(ManagedMailResource, resource_id)
        original = db.get(ManagedMailInboundReceipt, int(claim["receipt_id"]))
        old_epoch = db.get(ManagedMailEpoch, original_epoch_id)
        assert resource is not None and original is not None and old_epoch is not None
        assert original.epoch_id == original_epoch_id
        assert old_epoch.state == EPOCH_SEALED
        assert resource.current_epoch_id != original_epoch_id
        next_epoch_id = resource.current_epoch_id

    subsequent = _preflight(sessions, principal)
    with sessions() as db:
        next_receipt = db.get(ManagedMailInboundReceipt, int(subsequent["receipt_id"]))
        assert next_receipt is not None
        assert next_receipt.epoch_id == next_epoch_id
        assert next_receipt.epoch_id != original_epoch_id


def test_preflight_receipt_serializes_with_purge_and_cannot_reappear_after_watermark(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    active_mailbox: tuple[int, int],
    objects: _FakeObjects,
) -> None:
    resource_id, epoch_id = active_mailbox
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}
    # Simulate crossing retention while preflight still holds the resource lock.
    # An unadmitted key has not authorized a provider PUT.
    purge_now = datetime.now(UTC) + timedelta(days=3)

    with _pause_after_insert(postgres_engine, "managed_mail_inbound_receipts", entered, release) as marker:

        def preflight() -> dict[str, Any]:
            with sessions() as db:
                pids["preflight"] = _backend_pid(db)
                marker.pause = True
                return receipt.preflight_inbound_receipt(
                    db, principal=principal, address=_ADDRESS, storage_backend="r2", physical_account=_ACCOUNT, bucket=_BUCKET
                )

        def purge_waiter() -> purge.PurgeProgress:
            with sessions() as db:
                pids["purge"] = _backend_pid(db)
                started.set()
                return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=purge_now)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(preflight)
            try:
                assert entered.wait(timeout=10), "preflight did not insert a receipt"
                second = pool.submit(purge_waiter)
                assert started.wait(timeout=10)
                _assert_blocked_by(postgres_engine, pids["purge"], pids["preflight"])
                assert not second.done()
            finally:
                release.set()
            claim = first.result(timeout=10)
            progress = second.result(timeout=10)

    assert progress.state == "deleting_receipts"
    with sessions() as db:
        assert purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=purge_now).state == "purged"
    assert objects.deleted == []
    with sessions() as db:
        assert db.get(ManagedMailInboundReceipt, int(claim["receipt_id"])) is None
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is not None
        assert db.get(ManagedMailEpoch, epoch_id).state == EPOCH_PURGED
        assert db.get(ManagedMailResource, resource_id).lifecycle_state == RESOURCE_PURGED
    with pytest.raises(ManagedMailError):
        _preflight(sessions, principal)
    with sessions() as db:
        assert db.query(ManagedMailInboundReceipt).count() == 0
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is not None


def test_purge_holds_resource_before_preflight_and_fences_late_receipts(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    active_mailbox: tuple[int, int],
    objects: _FakeObjects,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource_id, epoch_id = active_mailbox
    # The real clock still permits preflight. Purge's explicit clock crosses
    # retention without timing-dependent sleeps.
    purge_now = datetime.now(UTC) + timedelta(days=3)
    anchor_id = generate_snowflake_id()
    with sessions.begin() as db:
        db.add(
            ManagedMailInboundReceipt(
                id=anchor_id,
                resource_id=resource_id,
                epoch_id=epoch_id,
                normalized_address=_ADDRESS,
                registry_revision=2,
                storage_backend="r2",
                physical_account=_ACCOUNT,
                bucket=_BUCKET,
                object_key=f"managed/{resource_id}/{epoch_id}/inbound/{anchor_id}.eml",
                expires_at=purge_now - timedelta(minutes=10),
                write_state="unadmitted",
            )
        )

    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}
    original_targets = purge._targets
    pause_once = threading.Event()

    def pause_with_resource_lock(db: Session, *args: Any, **kwargs: Any) -> Any:
        targets = original_targets(db, *args, **kwargs)
        if not pause_once.is_set():
            pause_once.set()
            entered.set()
            assert release.wait(timeout=10), "timed out releasing purge inventory check"
        return targets

    monkeypatch.setattr(purge, "_targets", pause_with_resource_lock)

    def purge_first() -> purge.PurgeProgress:
        with sessions() as db:
            pids["purge"] = _backend_pid(db)
            return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=purge_now)

    def preflight_second() -> None:
        with sessions() as db:
            pids["preflight"] = _backend_pid(db)
            started.set()
            with pytest.raises(ManagedMailError):
                receipt.preflight_inbound_receipt(
                    db, principal=principal, address=_ADDRESS, storage_backend="r2", physical_account=_ACCOUNT, bucket=_BUCKET
                )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(purge_first)
        try:
            assert entered.wait(timeout=10), "purge did not lock the resource before inventory"
            second = pool.submit(preflight_second)
            assert started.wait(timeout=10)
            _assert_blocked_by(postgres_engine, pids["preflight"], pids["purge"])
            assert not second.done()
        finally:
            release.set()
        assert first.result(timeout=10).state == "deleting_receipts"
        second.result(timeout=10)

    with sessions() as db:
        assert purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=purge_now).state == "purged"
    assert objects.deleted == []
    with sessions() as db:
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is not None
        assert db.query(ManagedMailInboundReceipt).count() == 0


def test_admission_commits_before_purge_and_ambiguous_put_blocks_finalization(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    active_mailbox: tuple[int, int],
    objects: _FakeObjects,
) -> None:
    resource_id, epoch_id = active_mailbox
    claim = _preflight(sessions, principal)
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}
    purge_now = datetime.now(UTC) + timedelta(days=3)

    with _pause_after_update(postgres_engine, "managed_mail_inbound_receipts", entered, release) as marker:

        def admit_first() -> dict[str, Any]:
            with sessions() as db:
                pids["admit"] = _backend_pid(db)
                marker.pause = True
                return receipt.admit_inbound_write(db, principal=principal, receipt_id=int(claim["receipt_id"]), claim=claim["signed_claim"])

        def purge_second() -> purge.PurgeProgress:
            with sessions() as db:
                pids["purge"] = _backend_pid(db)
                started.set()
                return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=purge_now)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(admit_first)
            try:
                assert entered.wait(timeout=10), "admission did not durably record the write intent"
                second = pool.submit(purge_second)
                assert started.wait(timeout=10)
                _assert_blocked_by(postgres_engine, pids["purge"], pids["admit"])
            finally:
                release.set()
            assert first.result(timeout=10)["write_state"] == "writing"
            assert second.result(timeout=10).state == "waiting_for_uploads"

    # Crash/timeout with no provider acknowledgement: LIST remains empty even
    # long after expiry, yet a late PUT can still commit. The intent is retained.
    assert _run_purge(sessions, resource_id, epoch_id, now=purge_now + timedelta(days=500)).state == "waiting_for_uploads"
    assert objects.deleted == []
    with sessions() as db:
        row = db.get(ManagedMailInboundReceipt, int(claim["receipt_id"]))
        assert row is not None and row.write_state == "writing"
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is None
        with pytest.raises(ManagedMailError):
            receipt.admit_inbound_write(db, principal=principal, receipt_id=row.id, claim=claim["signed_claim"])
        db.rollback()

    # Once the already-acknowledged PUT is confirmed, a sealed epoch cannot
    # re-index it; purge deletes the late object before compacting inventory.
    objects.keys.add(claim["object_key"])
    with sessions() as db:
        assert (
            receipt.complete_inbound_write(db, principal=principal, receipt_id=int(claim["receipt_id"]), claim=claim["signed_claim"])["write_state"]
            == "stored"
        )
        assert (
            receipt.complete_inbound_write(db, principal=principal, receipt_id=int(claim["receipt_id"]), claim=claim["signed_claim"])["replayed"]
            is True
        )
    with sessions() as db, pytest.raises(ingest.ManagedInboundUnverifiable):
        ingest.ingest_managed_inbound(db, _notification(claim), canonical_address=_ADDRESS)
    assert _run_purge(sessions, resource_id, epoch_id, now=purge_now).state == "deleting_objects"
    assert _run_purge(sessions, resource_id, epoch_id, now=purge_now).state == "deleting_receipts"
    assert _run_purge(sessions, resource_id, epoch_id, now=purge_now).state == "purged"
    assert objects.deleted == [claim["object_key"]]


def test_recovered_write_serializes_with_purge_and_allows_finalization(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    active_mailbox: tuple[int, int],
    objects: _FakeObjects,
) -> None:
    from hysp_mail.features.managed_mail import reconcile

    resource_id, epoch_id = active_mailbox
    claim = _preflight(sessions, principal)
    receipt_id = int(claim["receipt_id"])
    with sessions() as db:
        receipt.admit_inbound_write(db, principal=principal, receipt_id=receipt_id, claim=claim["signed_claim"])
    with sessions() as db:
        row = db.get(ManagedMailInboundReceipt, receipt_id)
        assert row is not None and row.write_admitted_at is not None
        observed_at = row.write_admitted_at + timedelta(seconds=1)
    objects.keys.add(claim["object_key"])
    metadata = {
        "ContentLength": len(_RAW),
        "LastModified": observed_at,
        "Metadata": {
            "managed_receipt_id": claim["receipt_id"],
            "managed_receipt_claim": claim["signed_claim"],
            "managed_resource_id": claim["managed_resource_id"],
            "managed_epoch_id": claim["managed_epoch_id"],
            "registry_revision": str(claim["registry_revision"]),
            "storage_backend": "r2",
            "physical_account": _ACCOUNT,
            "bucket": _BUCKET,
        },
    }
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}
    due = datetime.now(UTC) + timedelta(days=3)

    def held_head(bucket: str, key: str, *, backend: str, physical_account: str) -> dict:
        assert (bucket, key, backend, physical_account) == (_BUCKET, claim["object_key"], "r2", _ACCOUNT)
        entered.set()
        assert release.wait(timeout=10)
        return metadata

    def recover_first() -> str:
        with sessions() as db:
            pids["recover"] = _backend_pid(db)
            return reconcile.recover_admitted_write(db, receipt_id=receipt_id)

    def purge_second() -> purge.PurgeProgress:
        with sessions() as db:
            pids["purge"] = _backend_pid(db)
            started.set()
            return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=due)

    with patch.object(reconcile, "get_object_metadata", held_head), ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(recover_first)
        try:
            assert entered.wait(timeout=10)
            second = pool.submit(purge_second)
            assert started.wait(timeout=10)
            _assert_blocked_by(postgres_engine, pids["purge"], pids["recover"])
        finally:
            release.set()
        assert first.result(timeout=10) == "stored"
        assert second.result(timeout=10).state == "deleting_objects"
    assert _run_purge(sessions, resource_id, epoch_id, now=due).state == "deleting_receipts"
    assert _run_purge(sessions, resource_id, epoch_id, now=due).state == "purged"
    assert objects.deleted == [claim["object_key"]]


def test_purge_holds_resource_before_admission_and_denies_after_seal(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    active_mailbox: tuple[int, int],
    objects: _FakeObjects,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource_id, epoch_id = active_mailbox
    claim = _preflight(sessions, principal)
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}
    original_targets = purge._targets
    pause_once = threading.Event()

    def pause_with_resource_lock(db: Session, *args: Any, **kwargs: Any) -> Any:
        targets = original_targets(db, *args, **kwargs)
        if not pause_once.is_set():
            pause_once.set()
            entered.set()
            assert release.wait(timeout=10), "timed out releasing purge storage targets"
        return targets

    monkeypatch.setattr(purge, "_targets", pause_with_resource_lock)

    def purge_first() -> purge.PurgeProgress:
        with sessions() as db:
            pids["purge"] = _backend_pid(db)
            return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=datetime.now(UTC) + timedelta(days=3))

    def admit_second() -> None:
        with sessions() as db:
            pids["admit"] = _backend_pid(db)
            started.set()
            with pytest.raises(ManagedMailError):
                receipt.admit_inbound_write(db, principal=principal, receipt_id=int(claim["receipt_id"]), claim=claim["signed_claim"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(purge_first)
        try:
            assert entered.wait(timeout=10), "purge did not hold the resource lock"
            second = pool.submit(admit_second)
            assert started.wait(timeout=10)
            _assert_blocked_by(postgres_engine, pids["admit"], pids["purge"])
        finally:
            release.set()
        assert first.result(timeout=10).state == "deleting_receipts"
        second.result(timeout=10)
    assert objects.deleted == []
    with sessions() as db:
        assert db.get(ManagedMailInboundReceipt, int(claim["receipt_id"])) is None
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is None


def test_ingestion_commits_before_purge_then_watermark_prevents_reindexing(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    active_mailbox: tuple[int, int],
    objects: _FakeObjects,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource_id, epoch_id = active_mailbox
    claim = _preflight(sessions, principal)
    _admit_and_complete(sessions, principal, claim)
    _stub_ingest_storage(monkeypatch, sessions, claim, objects)
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}
    purge_now = datetime.now(UTC) + timedelta(days=3)

    with _pause_after_insert(postgres_engine, "mail_messages", entered, release) as marker:

        def ingest_first() -> int | None:
            with sessions() as db:
                pids["ingest"] = _backend_pid(db)
                marker.pause = True
                return ingest.ingest_managed_inbound(db, _notification(claim), canonical_address=_ADDRESS)

        def purge_second() -> purge.PurgeProgress:
            with sessions() as db:
                pids["purge"] = _backend_pid(db)
                started.set()
                return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=purge_now)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(ingest_first)
            try:
                assert entered.wait(timeout=10), "ingest did not insert managed content"
                second = pool.submit(purge_second)
                assert started.wait(timeout=10)
                _assert_blocked_by(postgres_engine, pids["purge"], pids["ingest"])
                assert not second.done()
            finally:
                release.set()
            indexed_id = first.result(timeout=10)
            assert indexed_id is not None
            progress = second.result(timeout=10)

    # Purge works one bounded step per call. The first call removed the committed
    # message; later calls remove its thread, exact object, receipt and finalize.
    states = [progress.state]
    for _ in range(8):
        if states[-1] == "purged":
            break
        states.append(_run_purge(sessions, resource_id, epoch_id, now=purge_now).state)
    assert states[-1] == "purged", states
    assert "deleting_messages" in states
    assert "deleting_threads" in states
    assert claim["object_key"] in objects.deleted
    with sessions() as db:
        assert db.get(MailMessage, indexed_id) is None
        assert db.get(ManagedMailInboundReceipt, int(claim["receipt_id"])) is None
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is not None
        assert db.query(EmailThread).filter_by(managed_resource_id=resource_id, managed_epoch_id=epoch_id).count() == 0
        assert db.query(MailMessage).filter_by(managed_resource_id=resource_id, managed_epoch_id=epoch_id).count() == 0

    with sessions() as db, pytest.raises(ingest.ManagedInboundUnverifiable):
        ingest.ingest_managed_inbound(db, _notification(claim), canonical_address=_ADDRESS)
    with sessions() as db:
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is not None
        assert db.query(MailMessage).count() == 0
        assert db.query(EmailThread).count() == 0
