"""PostgreSQL resource-lock races between managed status marks and epoch purge."""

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

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.managed_content import MarketplaceAssertion
from hysp_mail.auth.managed_service import ManagedServicePrincipal
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    EPOCH_ACTIVE,
    EPOCH_PURGED,
    RESOURCE_ACTIVE,
    AddressClaim,
    AddressRegistry,
    ManagedMailCommand,
    ManagedMailEpoch,
    ManagedMailEpochPhysicalTarget,
    ManagedMailEpochStorageTarget,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.features.managed_mail import purge
from hysp_mail.features.managed_mail.content import mark_message
from hysp_mail.features.managed_mail.policy import CONTENT_STATUS_SCOPE
from hysp_mail.features.managed_mail.service import ManagedMailError
from hysp_mail.utils.snowflake import generate_snowflake_id

pytestmark = pytest.mark.integration
_ADDRESS = "mark-race@bizs.app"
_BUCKET = "test-inbound"
_ACCOUNT = "a" * 32


@pytest.fixture
def postgres_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    raw_url = os.environ.get("HYSP_MAIL_TEST_POSTGRES_URL")
    if not raw_url:
        pytest.skip("set HYSP_MAIL_TEST_POSTGRES_URL to run PostgreSQL mark/purge races")
    url = make_url(raw_url)
    if url.get_backend_name() != "postgresql" or url.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("HYSP_MAIL_TEST_POSTGRES_URL must point to a local PostgreSQL test database")
    url = url.set(drivername="postgresql+psycopg2").difference_update_query(["options"])
    schema = f"managed_mark_race_{uuid.uuid4().hex}"
    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 5, "options": f"-csearch_path={schema} -cstatement_timeout=15000 -clock_timeout=10000"},
    )
    monkeypatch.setenv("ENVIRONMENT", "test")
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
def mailbox(sessions: sessionmaker[Session]) -> tuple[ManagedServicePrincipal, MarketplaceAssertion, int, int, int]:
    identity_id, claim_id, resource_id, epoch_id, receipt_id, thread_id, message_id = (generate_snowflake_id() for _ in range(7))
    now = datetime.now(UTC)
    credential_hash = "b" * 64
    name = f"mark-race-{identity_id}"
    principal = ManagedServicePrincipal(identity_id, name, frozenset({CONTENT_STATUS_SCOPE}), "bizs.app", None, 1, credential_hash)
    assertion = MarketplaceAssertion(
        subject="agent_1",
        subject_kind="agent",
        beneficiary_ref="person_1",
        organization_ref="org_1",
        platform_resource_ref="mailbox_1",
        resource_id=resource_id,
        epoch_id=epoch_id,
        service_identity_id=identity_id,
        operation="message.mark/v1",
        scope="mail:status:write",
        grant_revision=1,
        expires_at=int((now + timedelta(minutes=1)).timestamp()),
    )
    with sessions.begin() as db:
        db.add(
            PlatformServiceIdentity(
                id=identity_id,
                name=name,
                credential_hash=credential_hash,
                credential_prefix=f"mark_{identity_id}"[:20],
                scopes=[CONTENT_STATUS_SCOPE],
                allowed_domain="bizs.app",
                environment="test",
            )
        )
        db.flush()
        db.add(
            AddressClaim(
                id=claim_id,
                service_identity_id=identity_id,
                normalized_address=_ADDRESS,
                local_part="mark-race",
                domain="bizs.app",
                organization_ref="org_1",
                beneficiary_ref="person_1",
                status="approved",
                policy_version="v1",
                review_class="automatic",
            )
        )
        db.flush()
        db.add(
            AddressRegistry(
                normalized_address=_ADDRESS,
                state=ADDRESS_ASSIGNED,
                address_kind="managed",
                owner_kind="managed_mailbox",
                owner_ref=str(resource_id),
                source_ref="mailbox_1",
                service_identity_id=identity_id,
                organization_ref="org_1",
                beneficiary_ref="person_1",
                claim_id=claim_id,
                managed_resource_ref="mailbox_1",
                revision=1,
                policy_version="v1",
            )
        )
        db.flush()
        db.add(
            ManagedMailResource(
                id=resource_id,
                service_identity_id=identity_id,
                platform_resource_ref="mailbox_1",
                normalized_address=_ADDRESS,
                provisioning_claim_id=claim_id,
                organization_ref="org_1",
                beneficiary_ref="person_1",
                lifecycle_state=RESOURCE_ACTIVE,
                current_epoch_id=epoch_id,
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
        db.flush()
        db.add(ManagedMailEpochStorageTarget(resource_id=resource_id, epoch_id=epoch_id, storage_backend="r2", bucket=_BUCKET))
        db.add(
            ManagedMailEpochPhysicalTarget(
                resource_id=resource_id, epoch_id=epoch_id, storage_backend="r2", physical_account=_ACCOUNT, bucket=_BUCKET
            )
        )
        db.flush()
        object_key = f"managed/{resource_id}/{epoch_id}/inbound/{receipt_id}.eml"
        db.add(
            ManagedMailInboundReceipt(
                id=receipt_id,
                resource_id=resource_id,
                epoch_id=epoch_id,
                normalized_address=_ADDRESS,
                registry_revision=1,
                storage_backend="r2",
                physical_account=_ACCOUNT,
                bucket=_BUCKET,
                object_key=object_key,
                status="indexed",
                indexed_at=now,
                write_state="stored",
                write_completed_at=now,
                expires_at=now + timedelta(days=1),
            )
        )
        db.flush()
        db.add(
            EmailThread(
                id=thread_id,
                is_managed=True,
                managed_resource_id=resource_id,
                managed_epoch_id=epoch_id,
                subject="Mark then purge",
                participants=[_ADDRESS],
                last_activity_at=now,
                message_count=1,
                status="active",
            )
        )
        db.flush()
        db.add(
            MailMessage(
                id=message_id,
                thread_id=thread_id,
                is_managed=True,
                managed_resource_id=resource_id,
                managed_epoch_id=epoch_id,
                managed_receipt_id=receipt_id,
                direction="inbound",
                from_address="sender@example.net",
                to_address=_ADDRESS,
                text_body="sensitive content",
                r2_bucket=_BUCKET,
                r2_object_key=object_key,
                occurred_at=now,
            )
        )
    return principal, assertion, resource_id, epoch_id, message_id


@pytest.fixture
def empty_objects(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provider object has already been deleted; no external R2 request is allowed."""

    def list_page(bucket: str, prefix: str, *, limit: int, backend: str, physical_account: str, **_kwargs: Any) -> tuple[list[str], None]:
        assert (bucket, backend, physical_account) == (_BUCKET, "r2", _ACCOUNT)
        assert prefix.startswith("managed/") and limit == 2
        return [], None

    monkeypatch.setattr(purge.object_store, "list_object_keys_page", list_page)
    monkeypatch.setattr(purge.object_store, "delete_object", lambda *args, **kwargs: pytest.fail("unexpected object delete"))


@contextmanager
def _pause_after_command_insert(engine: Engine, entered: threading.Event, release: threading.Event) -> Iterator[threading.local]:
    marker = threading.local()

    def after_insert(_conn: Any, _cursor: Any, statement: str, _params: Any, _context: Any, _executemany: bool) -> None:
        if getattr(marker, "pause", False) and statement.lstrip().lower().startswith("insert into managed_mail_commands"):
            marker.pause = False
            entered.set()
            assert release.wait(timeout=10), "timed out releasing mark command insert"

    event.listen(engine, "after_cursor_execute", after_insert)
    try:
        yield marker
    finally:
        release.set()
        event.remove(engine, "after_cursor_execute", after_insert)


def _backend_pid(db: Session) -> int:
    pid = db.scalar(text("SELECT pg_backend_pid()"))
    assert pid is not None
    return pid


def _assert_blocked_by(engine: Engine, waiter_pid: int, blocker_pid: int) -> None:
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
    pytest.fail(f"backend {waiter_pid} did not wait for the resource lock held by {blocker_pid}; observed {last}")


def _mark(
    sessions: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    assertion: MarketplaceAssertion,
    resource_id: int,
    message_id: int,
    operation: str,
) -> dict:
    with sessions() as db:
        return mark_message(
            db,
            principal=principal,
            assertion=assertion,
            resource_id=resource_id,
            message_id=message_id,
            new_status="read",
            operation_id=operation,
        )


def _purge(sessions: sessionmaker[Session], resource_id: int, epoch_id: int, now: datetime) -> purge.PurgeProgress:
    with sessions() as db:
        return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=now)


def _finish_purge(sessions: sessionmaker[Session], resource_id: int, epoch_id: int, now: datetime, initial_state: str) -> list[str]:
    states = [initial_state]
    for _ in range(8):
        if states[-1] == "purged":
            break
        states.append(_purge(sessions, resource_id, epoch_id, now).state)
    assert states[-1] == "purged", states
    with sessions() as db:
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is not None
        assert db.get(ManagedMailEpoch, epoch_id).state == EPOCH_PURGED
        assert db.query(MailMessage).filter_by(managed_resource_id=resource_id, managed_epoch_id=epoch_id).count() == 0
    return states


def test_mark_holds_resource_lock_until_command_commit_then_purge_removes_mark(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    mailbox: tuple[ManagedServicePrincipal, MarketplaceAssertion, int, int, int],
    empty_objects: None,
) -> None:
    principal, assertion, resource_id, epoch_id, message_id = mailbox
    purge_now = datetime.now(UTC) + timedelta(days=3)
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}

    with _pause_after_command_insert(postgres_engine, entered, release) as marker:

        def mark_first() -> dict:
            with sessions() as db:
                pids["mark"] = _backend_pid(db)
                marker.pause = True
                return mark_message(
                    db,
                    principal=principal,
                    assertion=assertion,
                    resource_id=resource_id,
                    message_id=message_id,
                    new_status="read",
                    operation_id="mark-first",
                )

        def purge_second() -> purge.PurgeProgress:
            with sessions() as db:
                pids["purge"] = _backend_pid(db)
                started.set()
                return purge.purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=2, now=purge_now)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(mark_first)
            try:
                assert entered.wait(timeout=10), "mark did not claim its command under the resource lock"
                second = pool.submit(purge_second)
                assert started.wait(timeout=10)
                _assert_blocked_by(postgres_engine, pids["purge"], pids["mark"])
                assert not second.done()
            finally:
                release.set()
            assert first.result(timeout=10) == {"message_id": str(message_id), "status": "read", "replayed": False}
            progress = second.result(timeout=10)

    states = _finish_purge(sessions, resource_id, epoch_id, purge_now, progress.state)
    assert "deleting_mark_commands" in states
    with sessions() as db:
        assert db.query(ManagedMailCommand).filter_by(command_kind="message.mark", resource_id=resource_id, epoch_id=epoch_id).count() == 0


def test_purge_holds_resource_lock_before_mark_claim_and_never_leaves_failed_command(
    postgres_engine: Engine,
    sessions: sessionmaker[Session],
    mailbox: tuple[ManagedServicePrincipal, MarketplaceAssertion, int, int, int],
    empty_objects: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    principal, assertion, resource_id, epoch_id, message_id = mailbox
    purge_now = datetime.now(UTC) + timedelta(days=3)
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}
    original_targets = purge._targets
    pause_once = threading.Event()

    def pause_with_resource_lock(*args: Any, **kwargs: Any) -> Any:
        targets = original_targets(*args, **kwargs)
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

    def mark_second() -> str:
        with sessions() as db:
            pids["mark"] = _backend_pid(db)
            started.set()
            with pytest.raises(ManagedMailError) as caught:
                mark_message(
                    db,
                    principal=principal,
                    assertion=assertion,
                    resource_id=resource_id,
                    message_id=message_id,
                    new_status="read",
                    operation_id="mark-late",
                )
            db.rollback()
        return caught.value.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(purge_first)
        try:
            assert entered.wait(timeout=10), "purge did not lock the resource before inspecting inventory"
            second = pool.submit(mark_second)
            assert started.wait(timeout=10)
            _assert_blocked_by(postgres_engine, pids["mark"], pids["purge"])
            assert not second.done()
        finally:
            release.set()
        progress = first.result(timeout=10)
        assert second.result(timeout=10) == "content_not_found"

    _finish_purge(sessions, resource_id, epoch_id, purge_now, progress.state)
    # The persisted watermark is permanent: later retries cannot record a failed
    # command (with an epoch-bound message ID) behind it.
    with pytest.raises(ManagedMailError) as caught:
        _mark(sessions, principal, assertion, resource_id, message_id, "after-watermark")
    assert caught.value.code == "content_not_found"
    with sessions() as db:
        assert db.query(ManagedMailCommand).filter_by(command_kind="message.mark").count() == 0
        assert db.get(ManagedMailPurgeWatermark, (resource_id, epoch_id)) is not None
