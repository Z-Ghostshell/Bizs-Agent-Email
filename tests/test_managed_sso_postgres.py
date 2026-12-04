"""Real PostgreSQL migration and serialization tests for managed webmail credentials."""

from __future__ import annotations

import hashlib
import hmac
import os
import threading
import time
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import hysp_mail.database.models  # noqa: F401
from alembic import command
from hysp_mail.auth.managed_service import ManagedServicePrincipal
from hysp_mail.auth.managed_webmail import current_managed_resource, token_hash
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base
from hysp_mail.database.models.managed_mail import (
    AddressClaim,
    AddressRegistry,
    ManagedMailEpoch,
    ManagedMailEpochStorageTarget,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.database.models.managed_sso import ManagedMailSSOExchange, ManagedMailWebSession
from hysp_mail.features.managed_mail.identity_operator import rotate_service_identity
from hysp_mail.features.managed_mail.service import ManagedMailError, transition_resource
from hysp_mail.features.managed_mail.sso import _canonical_proof, consume_exchange, mint_exchange
from hysp_mail.utils.snowflake import generate_snowflake_id

pytestmark = pytest.mark.integration
_SIGNING_KEY = b"managed-sso-postgres-signing-key-unique"
_PROOF_KEY = "marketplace-sso-postgres-redemption-key-unique"
_AUDIENCE = "https://mail.bizs.app"
_RETURN_PATH = "/managed-mail/inbox"


def _local_url():
    raw = os.environ.get("HYSP_MAIL_TEST_POSTGRES_URL")
    if not raw:
        pytest.skip("set HYSP_MAIL_TEST_POSTGRES_URL to run PostgreSQL managed SSO tests")
    url = make_url(raw)
    if url.get_backend_name() != "postgresql" or url.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("HYSP_MAIL_TEST_POSTGRES_URL must point to a local PostgreSQL test database")
    return url.set(drivername="postgresql+psycopg2").difference_update_query(["options"])


@pytest.fixture
def postgres_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    schema = f"managed_sso_race_{uuid.uuid4().hex}"
    engine = create_engine(
        _local_url(),
        poolclass=NullPool,
        connect_args={"connect_timeout": 5, "options": f"-csearch_path={schema} -cstatement_timeout=15000 -clock_timeout=10000"},
    )
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("MANAGED_SSO_REDEMPTION_HMAC_KEY", _PROOF_KEY)
    monkeypatch.setenv("MANAGED_SSO_RETURN_PATHS", _RETURN_PATH)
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
def mailbox(sessions: sessionmaker[Session]) -> tuple[ManagedServicePrincipal, int, int]:
    identity_id, resource_id, epoch_id, claim_id = (generate_snowflake_id() for _ in range(4))
    now = datetime.now(UTC)
    name = f"marketplace-{identity_id}"
    with sessions.begin() as db:
        db.add(
            PlatformServiceIdentity(
                id=identity_id,
                name=name,
                credential_hash="a" * 64,
                credential_prefix="bms_sso_pg",
                scopes=["managed-mail:sso", "managed-mail:resources"],
                allowed_domain="bizs.app",
                environment="test",
            )
        )
        db.flush()
        db.add(
            AddressClaim(
                id=claim_id,
                service_identity_id=identity_id,
                normalized_address="sso-race@bizs.app",
                local_part="sso-race",
                domain="bizs.app",
                organization_ref="org_1",
                beneficiary_ref="person_1",
                status="approved",
                policy_version="v1",
                review_class="ordinary",
            )
        )
        db.flush()
        db.add(
            AddressRegistry(
                normalized_address="sso-race@bizs.app",
                state="assigned",
                address_kind="managed",
                owner_kind="managed_mailbox",
                owner_ref=str(resource_id),
                source_ref="mailbox_1",
                managed_resource_ref="mailbox_1",
                service_identity_id=identity_id,
                organization_ref="org_1",
                beneficiary_ref="person_1",
                policy_version="v1",
            )
        )
        db.add(
            ManagedMailResource(
                id=resource_id,
                service_identity_id=identity_id,
                platform_resource_ref="mailbox_1",
                normalized_address="sso-race@bizs.app",
                provisioning_claim_id=claim_id,
                organization_ref="org_1",
                beneficiary_ref="person_1",
                lifecycle_state="active",
                current_epoch_id=epoch_id,
                revision=1,
                term_expires_at=now + timedelta(days=1),
                read_access_until=now + timedelta(days=2),
                recovery_expires_at=now + timedelta(days=3),
            )
        )
        db.flush()
        db.add(
            ManagedMailEpoch(
                id=epoch_id,
                resource_id=resource_id,
                epoch_number=1,
                beneficiary_ref="person_1",
                state="active",
                opened_at=now,
            )
        )
    principal = ManagedServicePrincipal(identity_id, name, frozenset({"managed-mail:sso", "managed-mail:resources"}), "bizs.app", None, 1, "a" * 64)
    return principal, resource_id, epoch_id


def _exchange(sessions: sessionmaker[Session], mailbox: tuple[ManagedServicePrincipal, int, int]) -> str:
    principal, resource_id, epoch_id = mailbox
    with sessions() as db:
        token, _row = mint_exchange(
            db,
            principal=principal,
            resource_id=resource_id,
            epoch_id=epoch_id,
            subject="person_1",
            return_path=_RETURN_PATH,
            signing_key=_SIGNING_KEY,
            audience=_AUDIENCE,
            allowed_return_paths=frozenset({_RETURN_PATH}),
        )
    return token


def _consume(db: Session, token: str) -> str:
    exchange = db.query(ManagedMailSSOExchange).filter(ManagedMailSSOExchange.token_hash == token_hash(token)).one()
    expiry = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=30)
    nonce = "postgresRaceProofNonce123"
    signature = hmac.new(_PROOF_KEY.encode(), _canonical_proof(exchange, proof_expires_at=expiry, nonce=nonce), hashlib.sha256).hexdigest()
    session_token, _session, _path = consume_exchange(
        db,
        token=token,
        proof_expires_at=expiry,
        nonce=nonce,
        signature=signature,
        signing_key=_SIGNING_KEY,
        audience=_AUDIENCE,
    )
    return session_token


def _blocked_by(engine: Engine, waiter_pid: int, blocker_pid: int) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with engine.connect() as monitor:
            blockers, wait_type = monitor.execute(
                text("SELECT pg_blocking_pids(:pid), wait_event_type FROM pg_stat_activity WHERE pid = :pid"), {"pid": waiter_pid}
            ).one()
        if blocker_pid in blockers and wait_type == "Lock":
            return
        time.sleep(0.02)
    pytest.fail(f"backend {waiter_pid} did not block on backend {blocker_pid}")


@contextmanager
def _pause_exchange_update(engine: Engine, entered: threading.Event, release: threading.Event) -> Iterator[threading.local]:
    worker = threading.local()

    def pause(_conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _executemany: bool) -> None:
        if getattr(worker, "pause", False) and statement.lstrip().lower().startswith("update managed_mail_sso_exchanges"):
            worker.pause = False
            entered.set()
            assert release.wait(timeout=10), "timed out releasing exchange update"

    event.listen(engine, "after_cursor_execute", pause)
    try:
        yield worker
    finally:
        release.set()
        event.remove(engine, "after_cursor_execute", pause)


def test_concurrent_redemption_creates_exactly_one_session(
    sessions: sessionmaker[Session], mailbox: tuple[ManagedServicePrincipal, int, int]
) -> None:
    token = _exchange(sessions, mailbox)
    barrier = threading.Barrier(2)

    def redeem() -> str | None:
        with sessions() as db:
            db.scalar(text("SELECT pg_backend_pid()"))
            barrier.wait(timeout=10)
            try:
                return _consume(db, token)
            except Exception as exc:
                from hysp_mail.features.managed_mail.service import ManagedMailError

                if not isinstance(exc, ManagedMailError) or exc.code != "invalid_exchange":
                    raise
                db.rollback()
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result(timeout=15) for future in (pool.submit(redeem), pool.submit(redeem))]
    assert len([result for result in results if result is not None]) == 1
    with sessions() as db:
        assert db.query(ManagedMailWebSession).count() == 1
        row = db.query(ManagedMailSSOExchange).one()
        assert row.consumed_at is not None
        assert row.redemption_proof_hash is not None


def test_redemption_serializes_before_suspension(
    postgres_engine: Engine, sessions: sessionmaker[Session], mailbox: tuple[ManagedServicePrincipal, int, int]
) -> None:
    principal, resource_id, epoch_id = mailbox
    token = _exchange(sessions, mailbox)
    entered, release, started = threading.Event(), threading.Event(), threading.Event()
    pids: dict[str, int] = {}
    with _pause_exchange_update(postgres_engine, entered, release) as marker:

        def redeem() -> str:
            with sessions() as db:
                pids["redeem"] = db.scalar(text("SELECT pg_backend_pid()"))
                marker.pause = True
                return _consume(db, token)

        def suspend() -> None:
            with sessions() as db:
                pids["suspend"] = db.scalar(text("SELECT pg_backend_pid()"))
                started.set()
                transition_resource(
                    db,
                    principal=principal,
                    operation_id="race-suspend",
                    resource_id=resource_id,
                    action="suspend",
                    expected_revision=1,
                    entitlement_revision=None,
                    actor_ref="operator",
                    reason_code="safety_review",
                    beneficiary_ref=None,
                    safety_suspension_mode="all",
                    term_expires_at=None,
                    read_access_until=None,
                    recovery_expires_at=None,
                    old_epoch_purge_at=None,
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(redeem)
            try:
                assert entered.wait(timeout=10), "redemption did not update exchange"
                second = pool.submit(suspend)
                assert started.wait(timeout=10)
                _blocked_by(postgres_engine, pids["suspend"], pids["redeem"])
                assert not second.done()
            finally:
                release.set()
            session_token = first.result(timeout=10)
            second.result(timeout=10)

    with sessions() as db:
        resource = db.get(ManagedMailResource, resource_id)
        assert resource is not None and resource.sso_revocation_version == 2
        assert db.query(ManagedMailWebSession).count() == 1
        assert db.query(ManagedMailWebSession).one().token_hash == token_hash(session_token)
        assert (
            current_managed_resource(
                db,
                resource_id=resource_id,
                epoch_id=epoch_id,
                service_identity_id=principal.identity_id,
                issuer=principal.name,
                subject="person_1",
                revocation_version=1,
                identity_revision=1,
                now=datetime.now(UTC),
            )
            is None
        )


def test_credential_rotation_after_authentication_blocks_exchange_issuance(
    postgres_engine: Engine, sessions: sessionmaker[Session], mailbox: tuple[ManagedServicePrincipal, int, int]
) -> None:
    principal, resource_id, epoch_id = mailbox
    entered, release, started = threading.Event(), threading.Event(), threading.Event()

    def pause_after_resource_lock(_conn: Any, _cursor: Any, statement: str, _parameters: Any, _context: Any, _executemany: bool) -> None:
        if getattr(marker, "pause", False) and "FROM managed_mail_resources" in statement and "FOR SHARE" in statement:
            marker.pause = False
            entered.set()
            assert release.wait(timeout=10), "timed out releasing resource lock"

    marker = threading.local()
    event.listen(postgres_engine, "after_cursor_execute", pause_after_resource_lock)
    try:

        def issue() -> str | None:
            with sessions() as db:
                db.scalar(text("SELECT pg_backend_pid()"))
                marker.pause = True
                try:
                    token, _exchange = mint_exchange(
                        db,
                        principal=principal,
                        resource_id=resource_id,
                        epoch_id=epoch_id,
                        subject="person_1",
                        return_path=_RETURN_PATH,
                        signing_key=_SIGNING_KEY,
                        audience=_AUDIENCE,
                        allowed_return_paths=frozenset({_RETURN_PATH}),
                    )
                    return token
                except ManagedMailError as exc:
                    assert exc.code == "sso_scope_denied"
                    db.rollback()
                    return None

        def rotate() -> None:
            with sessions() as db:
                db.scalar(text("SELECT pg_backend_pid()"))
                started.set()
                rotate_service_identity(db, name=principal.name, expected_revision=principal.identity_revision)
                db.commit()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(issue)
            try:
                assert entered.wait(timeout=10), "issuance did not lock the resource"
                second = pool.submit(rotate)
                assert started.wait(timeout=10)
                second.result(timeout=10)
            finally:
                release.set()
            assert first.result(timeout=10) is None
    finally:
        release.set()
        event.remove(postgres_engine, "after_cursor_execute", pause_after_resource_lock)
    with sessions() as db:
        assert db.query(ManagedMailSSOExchange).count() == 0
        assert db.get(PlatformServiceIdentity, principal.identity_id).revision == principal.identity_revision + 1


def test_hysp029_unknown_historical_targets_and_safe_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    url = _local_url()
    schema = f"managed_targets_migration_{uuid.uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    scoped_url = url.update_query_dict({"options": f"-csearch_path={schema} -cstatement_timeout=15000"})
    engine = create_engine(scoped_url, poolclass=NullPool)
    project_root = Path(__file__).resolve().parents[1]
    config = Config(project_root / "alembic.ini")
    config.set_main_option("script_location", str(project_root / "alembic"))
    rendered_url = scoped_url.render_as_string(hide_password=False)
    config.set_main_option("sqlalchemy.url", rendered_url.replace("%", "%%"))
    monkeypatch.setenv("DATABASE_URL", rendered_url)
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        command.upgrade(config, "hysp028")
        with engine.begin() as connection:
            identity_id, claim_id, resource_id, epoch_id = (generate_snowflake_id() for _ in range(4))
            connection.execute(
                text("""INSERT INTO platform_service_identities
                        (id, name, credential_hash, credential_prefix, allowed_domain, environment)
                        VALUES (:id, 'target-migration', :hash, 'bms_migration', 'bizs.app', 'test')"""),
                {"id": identity_id, "hash": "a" * 64},
            )
            connection.execute(
                text("""INSERT INTO address_claims
                        (id, service_identity_id, normalized_address, local_part, domain, organization_ref,
                         beneficiary_ref, status, policy_version, review_class)
                        VALUES (:id, :identity, 'target-migration@bizs.app', 'target-migration', 'bizs.app',
                                'org', 'person', 'approved', 'v1', 'ordinary')"""),
                {"id": claim_id, "identity": identity_id},
            )
            connection.execute(
                text("""INSERT INTO address_registry (normalized_address, state, address_kind, owner_kind, owner_ref, policy_version)
                        VALUES ('target-migration@bizs.app', 'assigned', 'managed', 'managed_mailbox', :resource, 'v1')"""),
                {"resource": str(resource_id)},
            )
            connection.execute(
                text("""INSERT INTO managed_mail_resources
                        (id, service_identity_id, platform_resource_ref, normalized_address,
                         provisioning_claim_id, organization_ref, beneficiary_ref, lifecycle_state)
                        VALUES (:id, :identity, 'mailbox_migration', 'target-migration@bizs.app',
                                :claim, 'org', 'person', 'active')"""),
                {"id": resource_id, "identity": identity_id, "claim": claim_id},
            )
            connection.execute(
                text("""INSERT INTO managed_mail_epochs (id, resource_id, epoch_number, beneficiary_ref, state, opened_at)
                        VALUES (:id, :resource, 1, 'person', 'active', now())"""),
                {"id": epoch_id, "resource": resource_id},
            )
        command.upgrade(config, "hysp029")
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT storage_targets_initialized FROM managed_mail_epochs WHERE id = :id"), {"id": epoch_id}) is False
            assert connection.scalar(text("SELECT last_purge_attempt_at FROM managed_mail_epochs WHERE id = :id"), {"id": epoch_id}) is None
            assert connection.scalar(text("SELECT count(*) FROM managed_mail_epoch_storage_targets")) == 0
        command.downgrade(config, "hysp028")
        command.upgrade(config, "hysp029")
        with sessionmaker(bind=engine).begin() as db:
            db.add(ManagedMailEpochStorageTarget(resource_id=resource_id, epoch_id=epoch_id, storage_backend="r2", bucket="historical"))
        with pytest.raises(RuntimeError, match="Refusing to discard managed epoch storage provenance"):
            command.downgrade(config, "hysp028")
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT count(*) FROM managed_mail_epoch_storage_targets")) == 1
            connection.execute(text("DELETE FROM managed_mail_epoch_storage_targets"))
            connection.execute(text("UPDATE managed_mail_epochs SET last_purge_attempt_at = now() WHERE id = :id"), {"id": epoch_id})
        with pytest.raises(RuntimeError, match="Refusing to discard managed epoch storage provenance"):
            command.downgrade(config, "hysp028")
        with engine.begin() as connection:
            connection.execute(text("UPDATE managed_mail_epochs SET last_purge_attempt_at = NULL WHERE id = :id"), {"id": epoch_id})
            connection.execute(text("UPDATE managed_mail_epochs SET storage_targets_initialized = true WHERE id = :id"), {"id": epoch_id})
        with pytest.raises(RuntimeError, match="Refusing to discard managed epoch storage provenance"):
            command.downgrade(config, "hysp028")
    finally:
        try:
            if created:
                with admin.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()
            admin.dispose()


def test_hysp028_migration_and_safe_downgrade(monkeypatch: pytest.MonkeyPatch) -> None:
    url = _local_url()
    schema = f"managed_sso_migration_{uuid.uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    scoped_url = url.update_query_dict({"options": f"-csearch_path={schema} -cstatement_timeout=15000"})
    engine = create_engine(scoped_url, poolclass=NullPool)
    project_root = Path(__file__).resolve().parents[1]
    config = Config(project_root / "alembic.ini")
    config.set_main_option("script_location", str(project_root / "alembic"))
    rendered_url = scoped_url.render_as_string(hide_password=False)
    config.set_main_option("sqlalchemy.url", rendered_url.replace("%", "%%"))
    monkeypatch.setenv("DATABASE_URL", rendered_url)
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        command.upgrade(config, "hysp027")
        command.upgrade(config, "hysp028")
        with engine.begin() as connection:
            assert "sso_revocation_version" in {column["name"] for column in inspect(connection).get_columns("managed_mail_resources")}
            assert connection.scalar(text("SELECT count(*) FROM managed_mail_sso_exchanges")) == 0
        command.downgrade(config, "hysp027")
        with engine.connect() as connection:
            assert "sso_revocation_version" not in {column["name"] for column in inspect(connection).get_columns("managed_mail_resources")}
        command.upgrade(config, "hysp028")
        identity_id, resource_id, epoch_id, claim_id, exchange_id = (generate_snowflake_id() for _ in range(5))
        with engine.begin() as connection:
            connection.execute(
                text("""INSERT INTO platform_service_identities
                        (id, name, credential_hash, credential_prefix, allowed_domain, environment)
                        VALUES (:id, 'sso-migration', :hash, 'bms_migration', 'bizs.app', 'test')"""),
                {"id": identity_id, "hash": "a" * 64},
            )
            connection.execute(
                text("""INSERT INTO address_claims
                        (id, service_identity_id, normalized_address, local_part, domain, organization_ref,
                         beneficiary_ref, status, policy_version, review_class)
                        VALUES (:id, :identity, 'sso-migration@bizs.app', 'sso-migration', 'bizs.app',
                                'org', 'person', 'approved', 'v1', 'ordinary')"""),
                {"id": claim_id, "identity": identity_id},
            )
            connection.execute(
                text("""INSERT INTO address_registry (normalized_address, state, address_kind, owner_kind, owner_ref, policy_version)
                        VALUES ('sso-migration@bizs.app', 'assigned', 'managed', 'managed_mailbox', :resource, 'v1')"""),
                {"resource": str(resource_id)},
            )
            connection.execute(
                text("""INSERT INTO managed_mail_resources
                        (id, service_identity_id, platform_resource_ref, normalized_address,
                         provisioning_claim_id, organization_ref, beneficiary_ref, lifecycle_state)
                        VALUES (:id, :identity, 'mailbox_migration', 'sso-migration@bizs.app',
                                :claim, 'org', 'person', 'active')"""),
                {"id": resource_id, "identity": identity_id, "claim": claim_id},
            )
            connection.execute(
                text("""INSERT INTO managed_mail_epochs (id, resource_id, epoch_number, beneficiary_ref, state, opened_at)
                        VALUES (:id, :resource, 1, 'person', 'active', now())"""),
                {"id": epoch_id, "resource": resource_id},
            )
            connection.execute(
                text("""INSERT INTO managed_mail_sso_exchanges
                        (id, token_hash, service_identity_id, issuer, subject, resource_id, epoch_id,
                         audience, return_path, revocation_version, identity_revision, expires_at)
                        VALUES (:id, :digest, :identity, 'sso-migration', 'person', :resource, :epoch,
                                :audience, :path, 1, 1, now() + interval '1 minute')"""),
                {
                    "id": exchange_id,
                    "digest": "b" * 64,
                    "identity": identity_id,
                    "resource": resource_id,
                    "epoch": epoch_id,
                    "audience": _AUDIENCE,
                    "path": _RETURN_PATH,
                },
            )
        with pytest.raises(RuntimeError, match="Refusing to discard managed SSO credentials"):
            command.downgrade(config, "hysp027")
        with engine.begin() as connection:
            assert connection.scalar(text("SELECT count(*) FROM managed_mail_sso_exchanges")) == 1
            connection.execute(text("DELETE FROM managed_mail_sso_exchanges WHERE id = :id"), {"id": exchange_id})
            connection.execute(text("UPDATE managed_mail_resources SET sso_revocation_version = 2 WHERE id = :id"), {"id": resource_id})
        with pytest.raises(RuntimeError, match="Refusing to discard managed SSO credentials"):
            command.downgrade(config, "hysp027")
        with engine.begin() as connection:
            connection.execute(text("UPDATE managed_mail_resources SET sso_revocation_version = 1 WHERE id = :id"), {"id": resource_id})
        command.downgrade(config, "hysp027")
    finally:
        try:
            if created:
                with admin.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()
            admin.dispose()
