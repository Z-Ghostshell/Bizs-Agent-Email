"""PostgreSQL-only concurrency tests for the managed-mail control plane."""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import hysp_mail.database.models  # noqa: F401
import hysp_mail.features.managed_mail.service as managed_mail_service
from alembic import command
from hysp_mail.auth.managed_service import ManagedServicePrincipal, hash_service_credential
from hysp_mail.database.connection import Base
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.managed_mail import (
    ADDRESS_ASSIGNED,
    ADDRESS_CLAIM_APPROVED,
    ADDRESS_CLAIM_PENDING,
    COMMAND_COMPLETED,
    COMMAND_FAILED,
    OWNER_USER_ALIAS,
    OWNER_USER_PRIMARY,
    AddressClaim,
    AddressRegistry,
    ManagedMailCommand,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.address_registry import claim_legacy_address
from hysp_mail.features.accounts.mailbox import sync_mailbox_for_user_primary, transfer_user_primary_address
from hysp_mail.features.managed_mail.identity_operator import (
    IdentityConflictError,
    create_service_identity,
    revoke_service_identity,
    rotate_service_identity,
)
from hysp_mail.features.managed_mail.service import (
    ManagedMailError,
    ensure_resource,
    reserve_address,
    transition_claim,
    transition_resource,
)
from hysp_mail.utils.snowflake import generate_snowflake_id

pytestmark = pytest.mark.integration
_POSTGRES_URL_ENV = "HYSP_MAIL_TEST_POSTGRES_URL"


def _postgres_test_url():
    raw_url = os.environ.get(_POSTGRES_URL_ENV)
    if not raw_url:
        pytest.skip(f"set {_POSTGRES_URL_ENV} to run PostgreSQL concurrency tests")
    url = make_url(raw_url)
    if url.get_backend_name() != "postgresql":
        pytest.fail(f"{_POSTGRES_URL_ENV} must use PostgreSQL")
    if url.host not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail(f"{_POSTGRES_URL_ENV} must point to a local test database")
    return url.set(drivername="postgresql+psycopg2").difference_update_query(["options"])


@pytest.fixture
def postgres_engine() -> Iterator[Engine]:
    url = _postgres_test_url()
    schema = f"managed_mail_test_{uuid.uuid4().hex}"
    engine = create_engine(
        url,
        poolclass=NullPool,
        connect_args={
            "connect_timeout": 5,
            "options": f"-csearch_path={schema} -cstatement_timeout=15000 -clock_timeout=10000",
        },
    )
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


def _migration_test_context(monkeypatch: pytest.MonkeyPatch) -> tuple[Engine, Engine, Config, str]:
    url = _postgres_test_url()
    schema = f"managed_mail_migration_test_{uuid.uuid4().hex}"
    admin_engine = create_engine(url, poolclass=NullPool)
    migrated_url = url.update_query_dict({"options": f"-csearch_path={schema}"})
    engine = create_engine(migrated_url, poolclass=NullPool)
    project_root = Path(__file__).resolve().parents[1]
    config = Config(project_root / "alembic.ini")
    config.set_main_option("script_location", str(project_root / "alembic"))
    rendered_url = migrated_url.render_as_string(hide_password=False)
    config.set_main_option("sqlalchemy.url", rendered_url.replace("%", "%%"))
    monkeypatch.setenv("DATABASE_URL", rendered_url)
    return admin_engine, engine, config, schema


@pytest.fixture
def migrated_postgres_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    admin_engine, engine, config, schema = _migration_test_context(monkeypatch)
    created = False
    try:
        with admin_engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_schema()")) == schema
        command.upgrade(config, "head")
        yield engine
    finally:
        try:
            if created:
                with admin_engine.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()
            admin_engine.dispose()


def _assert_migration_upgrade_fails(
    monkeypatch: pytest.MonkeyPatch,
    *,
    setup: Callable[[Any], None],
    match: str,
) -> None:
    admin_engine, engine, config, schema = _migration_test_context(monkeypatch)
    created = False
    try:
        with admin_engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_schema()")) == schema
        command.upgrade(config, "hysp025")
        with engine.begin() as connection:
            setup(connection)
        with pytest.raises(RuntimeError, match=match):
            command.upgrade(config, "head")
    finally:
        try:
            if created:
                with admin_engine.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()
            admin_engine.dispose()


def _identity(session: Session) -> PlatformServiceIdentity:
    identity_id = generate_snowflake_id()
    identity = PlatformServiceIdentity(
        id=identity_id,
        name=f"marketplace-{identity_id}",
        credential_hash=hash_service_credential(f"secret-{identity_id}"),
        credential_prefix=f"bms_{identity_id}"[:20],
        scopes=["managed-mail:claims", "managed-mail:claims:review", "managed-mail:resources"],
        allowed_domain="bizs.app",
        environment="test",
        is_active=True,
    )
    session.add(identity)
    session.commit()
    return identity


def _principal(identity: PlatformServiceIdentity) -> ManagedServicePrincipal:
    return ManagedServicePrincipal(
        identity_id=identity.id,
        name=identity.name,
        scopes=frozenset(identity.scopes),
        allowed_domain=identity.allowed_domain,
        resource_prefix=None,
    )


def _run_together(*calls: Callable[[threading.Barrier], Any]) -> list[Any]:
    barrier = threading.Barrier(len(calls))

    def run(call: Callable[[threading.Barrier], Any]) -> Any:
        try:
            return call(barrier)
        except ManagedMailError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=len(calls)) as executor:
        return list(executor.map(run, calls))


def _synchronize_postgres(session: Session, barrier: threading.Barrier) -> int:
    backend_pid = session.scalar(text("SELECT pg_backend_pid()"))
    assert backend_pid is not None
    barrier.wait(timeout=10)
    return backend_pid


def _provision_resource(
    session_factory: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    *,
    local_part: str,
    resource_ref: str,
) -> int:
    with session_factory() as session:
        claim = reserve_address(
            session,
            principal=principal,
            operation_id=f"setup-claim-{local_part}",
            local_part=local_part,
            organization_ref="org_1",
            beneficiary_ref="person_1",
            actor_ref="actor_1",
        )
        resource = ensure_resource(
            session,
            principal=principal,
            operation_id=f"setup-resource-{local_part}",
            platform_resource_ref=resource_ref,
            claim_id=int(claim.response["claim_id"]),
            organization_ref="org_1",
            beneficiary_ref="person_1",
            actor_ref="actor_1",
        )
        return int(resource.response["resource_id"])


def _transition(
    session_factory: sessionmaker[Session],
    principal: ManagedServicePrincipal,
    *,
    operation_id: str,
    resource_id: int,
    expected_revision: int,
    action: str = "suspend",
):
    with session_factory() as session:
        return transition_resource(
            session,
            principal=principal,
            operation_id=operation_id,
            resource_id=resource_id,
            action=action,
            expected_revision=expected_revision,
            entitlement_revision=None,
            actor_ref="actor_1",
            reason_code="concurrency_test" if action == "suspend" else None,
            beneficiary_ref=None,
            safety_suspension_mode="all" if action == "suspend" else None,
            term_expires_at=None,
            read_access_until=None,
            recovery_expires_at=None,
            old_epoch_purge_at=None,
        )


def test_concurrent_identical_command_replays_one_result(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))

    backend_pids: list[int] = []

    def reserve(barrier: threading.Barrier):
        with session_factory() as session:
            backend_pids.append(_synchronize_postgres(session, barrier))
            return reserve_address(
                session,
                principal=principal,
                operation_id="same-operation",
                local_part="concurrent",
                organization_ref="org_1",
                beneficiary_ref="person_1",
                actor_ref="actor_1",
            )

    results = _run_together(reserve, reserve)

    assert len(set(backend_pids)) == 2
    successes = [result for result in results if not isinstance(result, Exception)]
    errors = [result for result in results if isinstance(result, ManagedMailError)]
    assert errors == [] or [error.code for error in errors] == ["operation_in_progress"]
    assert len(successes) in {1, 2}
    if len(successes) == 2:
        assert successes[0].response == successes[1].response
        assert sorted(result.replayed for result in successes) == [False, True]
    with session_factory() as session:
        replay = reserve_address(
            session,
            principal=principal,
            operation_id="same-operation",
            local_part="concurrent",
            organization_ref="org_1",
            beneficiary_ref="person_1",
            actor_ref="actor_1",
        )
        assert replay.replayed is True
        assert replay.response == successes[0].response
        assert session.scalar(select(func.count()).select_from(ManagedMailCommand)) == 1


def test_concurrent_pending_command_returns_promptly(postgres_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))

    entered = threading.Event()
    release = threading.Event()
    original_insert = managed_mail_service._insert_registry_reservation

    def pause_winner(*args, **kwargs):
        entered.set()
        assert release.wait(timeout=10)
        return original_insert(*args, **kwargs)

    monkeypatch.setattr(managed_mail_service, "_insert_registry_reservation", pause_winner)

    def winner() -> Any:
        with session_factory() as session:
            return reserve_address(
                session,
                principal=principal,
                operation_id="pending-operation",
                local_part="pending-operation",
                organization_ref="org_1",
                beneficiary_ref="person_1",
                actor_ref="actor_1",
            )

    with ThreadPoolExecutor(max_workers=1) as executor:
        winner_future = executor.submit(winner)
        assert entered.wait(timeout=10)
        started = time.monotonic()
        with session_factory() as retry_session:
            with pytest.raises(ManagedMailError) as exc_info:
                reserve_address(
                    retry_session,
                    principal=principal,
                    operation_id="pending-operation",
                    local_part="pending-operation",
                    organization_ref="org_1",
                    beneficiary_ref="person_1",
                    actor_ref="actor_1",
                )
        elapsed = time.monotonic() - started
        assert exc_info.value.code == "operation_in_progress"
        assert elapsed < 1
        release.set()
        assert winner_future.result(timeout=10).response["status"] == "approved"


def test_concurrent_changed_request_conflicts(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))

    def reserve(beneficiary_ref: str):
        def call(barrier: threading.Barrier):
            with session_factory() as session:
                _synchronize_postgres(session, barrier)
                return reserve_address(
                    session,
                    principal=principal,
                    operation_id="changed-request",
                    local_part="changed-request",
                    organization_ref="org_1",
                    beneficiary_ref=beneficiary_ref,
                    actor_ref="actor_1",
                )

        return call

    results = _run_together(reserve("person_1"), reserve("person_2"))

    errors = [result for result in results if isinstance(result, ManagedMailError)]
    successes = [result for result in results if not isinstance(result, Exception)]
    assert len(successes) == 1
    assert len(errors) == 1
    assert errors[0].code in {"operation_in_progress", "idempotency_conflict"}

    with session_factory() as session:
        winning_claim = session.get(AddressClaim, int(successes[0].response["claim_id"]))
        assert winning_claim is not None
        changed_beneficiary = "person_2" if winning_claim.beneficiary_ref == "person_1" else "person_1"
        with pytest.raises(ManagedMailError) as exc_info:
            reserve_address(
                session,
                principal=principal,
                operation_id="changed-request",
                local_part="changed-request",
                organization_ref="org_1",
                beneficiary_ref=changed_beneficiary,
                actor_ref="actor_1",
            )
    assert exc_info.value.code == "idempotency_conflict"


def test_concurrent_failed_command_replays_failure(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))
    resource_id = _provision_resource(
        session_factory,
        principal,
        local_part="failed-replay",
        resource_ref="resource-failed-replay",
    )

    def fail(barrier: threading.Barrier):
        with session_factory() as session:
            _synchronize_postgres(session, barrier)
        return _transition(
            session_factory,
            principal,
            operation_id="same-failure",
            resource_id=resource_id,
            expected_revision=999,
        )

    results = _run_together(fail, fail)

    result_codes = sorted(result.code for result in results)
    assert result_codes in [
        ["operation_in_progress", "revision_conflict"],
        ["revision_conflict", "revision_conflict"],
    ]
    with session_factory() as session:
        command = session.get(ManagedMailCommand, (principal.identity_id, "same-failure"))
        assert command is not None
        assert command.status == COMMAND_FAILED
        assert command.response_status == 409
        with pytest.raises(ManagedMailError) as exc_info:
            _transition(
                session_factory,
                principal,
                operation_id="same-failure",
                resource_id=resource_id,
                expected_revision=999,
            )
    assert exc_info.value.code == "revision_conflict"


def test_concurrent_reservations_have_one_winner(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))

    def reserve(operation_id: str, beneficiary_ref: str):
        def call(barrier: threading.Barrier):
            with session_factory() as session:
                _synchronize_postgres(session, barrier)
                return reserve_address(
                    session,
                    principal=principal,
                    operation_id=operation_id,
                    local_part="one-winner",
                    organization_ref="org_1",
                    beneficiary_ref=beneficiary_ref,
                    actor_ref="actor_1",
                )

        return call

    results = _run_together(reserve("reserve-1", "person_1"), reserve("reserve-2", "person_2"))

    errors = [result for result in results if isinstance(result, ManagedMailError)]
    successes = [result for result in results if not isinstance(result, Exception)]
    assert len(successes) == 1
    assert [error.code for error in errors] == ["address_unavailable"]
    with session_factory() as session:
        statuses = session.scalars(select(ManagedMailCommand.status).where(ManagedMailCommand.operation_id.in_(["reserve-1", "reserve-2"]))).all()
        assert sorted(statuses) == [COMMAND_COMPLETED, COMMAND_FAILED]


def test_concurrent_revision_updates_have_one_winner(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))
    resource_id = _provision_resource(
        session_factory,
        principal,
        local_part="revision-race",
        resource_ref="resource-revision-race",
    )

    def suspend(operation_id: str):
        def call(barrier: threading.Barrier):
            with session_factory() as session:
                _synchronize_postgres(session, barrier)
            return _transition(
                session_factory,
                principal,
                operation_id=operation_id,
                resource_id=resource_id,
                expected_revision=1,
            )

        return call

    results = _run_together(suspend("suspend-1"), suspend("suspend-2"))

    errors = [result for result in results if isinstance(result, ManagedMailError)]
    successes = [result for result in results if not isinstance(result, Exception)]
    assert len(successes) == 1
    assert [error.code for error in errors] == ["revision_conflict"]
    with session_factory() as session:
        resource = session.get(ManagedMailResource, resource_id)
        assert resource is not None
        assert resource.revision == 2
        assert resource.safety_suspension_mode == "all"


def test_concurrent_distinct_claim_approvals_have_one_winner(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))
        claim_ids = []
        for index in (1, 2):
            claim_id = generate_snowflake_id()
            setup.add(
                AddressClaim(
                    id=claim_id,
                    service_identity_id=principal.identity_id,
                    normalized_address="support-team@bizs.app",
                    local_part="support-team",
                    domain="bizs.app",
                    organization_ref="org_1",
                    beneficiary_ref=f"person_{index}",
                    status=ADDRESS_CLAIM_PENDING,
                    policy_version="managed-mail-v1",
                    review_class="protected",
                )
            )
            claim_ids.append(claim_id)
        setup.commit()

    def approve(operation_id: str, claim_id: int):
        def call(barrier: threading.Barrier):
            with session_factory() as session:
                _synchronize_postgres(session, barrier)
                return transition_claim(
                    session,
                    principal=principal,
                    operation_id=operation_id,
                    claim_id=claim_id,
                    action="approve",
                    actor_ref="reviewer_1",
                    reason_code="reviewed",
                )

        return call

    results = _run_together(approve("approve-distinct-1", claim_ids[0]), approve("approve-distinct-2", claim_ids[1]))

    errors = [result for result in results if isinstance(result, ManagedMailError)]
    successes = [result for result in results if not isinstance(result, Exception)]
    assert len(successes) == 1
    assert [error.code for error in errors] == ["address_unavailable"]
    with session_factory() as session:
        statuses = session.scalars(select(AddressClaim.status).where(AddressClaim.id.in_(claim_ids))).all()
        assert sorted(statuses) == [ADDRESS_CLAIM_APPROVED, ADDRESS_CLAIM_PENDING]
        command_statuses = session.scalars(
            select(ManagedMailCommand.status).where(ManagedMailCommand.operation_id.in_(["approve-distinct-1", "approve-distinct-2"]))
        ).all()
        assert sorted(command_statuses) == [COMMAND_COMPLETED, COMMAND_FAILED]


def test_concurrent_resource_ref_conflict_is_deterministic(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))
        claim_ids: list[int] = []
        for index in (1, 2):
            claim = reserve_address(
                setup,
                principal=principal,
                operation_id=f"resource-ref-claim-{index}",
                local_part=f"resource-ref-{index}",
                organization_ref="org_1",
                beneficiary_ref=f"person_{index}",
                actor_ref="actor_1",
            )
            claim_ids.append(int(claim.response["claim_id"]))

    backend_pids: list[int] = []

    def provision(index: int):
        def call(barrier: threading.Barrier):
            with session_factory() as session:
                backend_pids.append(_synchronize_postgres(session, barrier))
                return ensure_resource(
                    session,
                    principal=principal,
                    operation_id=f"resource-ref-ensure-{index}",
                    platform_resource_ref="shared-resource-ref",
                    claim_id=claim_ids[index - 1],
                    organization_ref="org_1",
                    beneficiary_ref=f"person_{index}",
                    actor_ref="actor_1",
                )

        return call

    results = _run_together(provision(1), provision(2))

    assert len(set(backend_pids)) == 2
    errors = [result for result in results if isinstance(result, ManagedMailError)]
    successes = [result for result in results if not isinstance(result, Exception)]
    assert len(successes) == 1
    assert [error.code for error in errors] == ["resource_identity_conflict"]
    with session_factory() as session:
        assert (
            session.scalar(
                select(func.count()).select_from(ManagedMailResource).where(ManagedMailResource.platform_resource_ref == "shared-resource-ref")
            )
            == 1
        )
        command_statuses = session.scalars(
            select(ManagedMailCommand.status).where(ManagedMailCommand.operation_id.in_(["resource-ref-ensure-1", "resource-ref-ensure-2"]))
        ).all()
        assert sorted(command_statuses) == [COMMAND_COMPLETED, COMMAND_FAILED]


def test_concurrent_identical_resource_ensures_converge(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))
        claim = reserve_address(
            setup,
            principal=principal,
            operation_id="same-resource-claim",
            local_part="same-resource",
            organization_ref="org_1",
            beneficiary_ref="person_1",
            actor_ref="actor_1",
        )
        claim_id = int(claim.response["claim_id"])

    def provision(operation_id: str):
        def call(barrier: threading.Barrier):
            with session_factory() as session:
                _synchronize_postgres(session, barrier)
                return ensure_resource(
                    session,
                    principal=principal,
                    operation_id=operation_id,
                    platform_resource_ref="same-resource-ref",
                    claim_id=claim_id,
                    organization_ref="org_1",
                    beneficiary_ref="person_1",
                    actor_ref="actor_1",
                )

        return call

    results = _run_together(
        provision("same-resource-ensure-1"),
        provision("same-resource-ensure-2"),
    )

    assert all(not isinstance(result, Exception) for result in results)
    assert {result.response["resource_id"] for result in results} == {results[0].response["resource_id"]}
    with session_factory() as session:
        assert (
            session.scalar(
                select(func.count()).select_from(ManagedMailResource).where(ManagedMailResource.platform_resource_ref == "same-resource-ref")
            )
            == 1
        )
        command_statuses = session.scalars(
            select(ManagedMailCommand.status).where(ManagedMailCommand.operation_id.in_(["same-resource-ensure-1", "same-resource-ensure-2"]))
        ).all()
        assert command_statuses == [COMMAND_COMPLETED, COMMAND_COMPLETED]


def test_concurrent_identity_rotations_require_revision_fence(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        issued = create_service_identity(
            setup,
            name="rotation-race",
            allowed_domain="bizs.app",
            scopes=("managed-mail:read",),
            environment="test",
            resource_prefix=None,
            supported_domains={"bizs.app"},
        )
        identity_id = issued.identity.id
        setup.commit()

    def rotate(barrier: threading.Barrier):
        with session_factory() as session:
            _synchronize_postgres(session, barrier)
            try:
                rotated = rotate_service_identity(session, name="rotation-race", expected_revision=1)
                session.commit()
                return rotated.plaintext
            except IdentityConflictError as exc:
                session.rollback()
                return exc

    results = _run_together(rotate, rotate)

    assert len([result for result in results if isinstance(result, str)]) == 1
    errors = [result for result in results if isinstance(result, IdentityConflictError)]
    assert len(errors) == 1
    assert "revision changed" in str(errors[0])
    with session_factory() as session:
        identity = session.get(PlatformServiceIdentity, identity_id)
        assert identity is not None
        assert identity.revision == 2


def test_concurrent_rotate_and_revoke_require_revision_fence(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        issued = create_service_identity(
            setup,
            name="rotation-revocation-race",
            allowed_domain="bizs.app",
            scopes=("managed-mail:read",),
            environment="test",
            resource_prefix=None,
            supported_domains={"bizs.app"},
        )
        identity_id = issued.identity.id
        setup.commit()

    def rotate(barrier: threading.Barrier):
        with session_factory() as session:
            _synchronize_postgres(session, barrier)
            try:
                rotated = rotate_service_identity(session, name="rotation-revocation-race", expected_revision=1)
                session.commit()
                return ("rotated", rotated.plaintext)
            except IdentityConflictError as exc:
                session.rollback()
                return exc

    def revoke(barrier: threading.Barrier):
        with session_factory() as session:
            _synchronize_postgres(session, barrier)
            try:
                identity = revoke_service_identity(session, name="rotation-revocation-race", expected_revision=1)
                session.commit()
                return ("revoked", identity.id)
            except IdentityConflictError as exc:
                session.rollback()
                return exc

    results = _run_together(rotate, revoke)

    successes = [result for result in results if isinstance(result, tuple)]
    errors = [result for result in results if isinstance(result, IdentityConflictError)]
    assert len(successes) == 1
    assert len(errors) == 1
    assert "revision changed" in str(errors[0]) or "revoked" in str(errors[0])
    with session_factory() as session:
        identity = session.get(PlatformServiceIdentity, identity_id)
        assert identity is not None
        assert identity.revision == 2
        if successes[0][0] == "revoked":
            assert identity.is_active is False
            assert identity.revoked_at is not None
        else:
            assert identity.is_active is True
            assert identity.revoked_at is None


def test_concurrent_primary_address_transfers_serialize(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    user_id = generate_snowflake_id()
    with session_factory() as setup:
        user = User(
            id=user_id,
            email="transfer-old@bizs.app",
            name="Transfer",
            hashed_password=None,
            is_active=True,
            role="user",
        )
        setup.add(user)
        setup.flush()
        sync_mailbox_for_user_primary(setup, user)
        setup.commit()

    backend_pids: list[int] = []

    def transfer(new_address: str):
        def call(barrier: threading.Barrier):
            with session_factory() as session:
                user = session.get(User, user_id)
                assert user is not None
                backend_pids.append(_synchronize_postgres(session, barrier))
                projection = transfer_user_primary_address(session, user, new_address)
                session.commit()
                return projection.normalized_address

        return call

    results = _run_together(transfer("transfer-first@bizs.app"), transfer("transfer-second@bizs.app"))

    assert len(set(backend_pids)) == 2
    assert not any(isinstance(result, Exception) for result in results)
    with session_factory() as session:
        user = session.get(User, user_id)
        assert user is not None
        assert user.email in {"transfer-first@bizs.app", "transfer-second@bizs.app"}
        registry_rows = session.scalars(
            select(AddressRegistry).where(
                AddressRegistry.owner_kind == OWNER_USER_PRIMARY,
                AddressRegistry.owner_ref == str(user_id),
            )
        ).all()
        assert [(row.normalized_address, row.state, row.source_ref) for row in registry_rows] == [(user.email, ADDRESS_ASSIGNED, str(user_id))]
        projections = session.scalars(select(Mailbox).where(Mailbox.current_user_id == user_id)).all()
        assert [row.normalized_address for row in projections] == [user.email]


def test_migration_rejects_preexisting_non_ascii_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = generate_snowflake_id()

    def setup(connection: Any) -> None:
        connection.execute(
            text(
                """
                INSERT INTO users (id, email, name, hashed_password, is_active, role)
                VALUES (:id, 'user@bücher.de', 'Unicode User', NULL, true, 'user')
                """
            ),
            {"id": user_id},
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"non-ASCII legacy addresses: users\.email",
    )


def test_migration_rejects_preexisting_non_ascii_mailbox_projection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def setup(connection: Any) -> None:
        connection.execute(
            text(
                """
                INSERT INTO mailboxes (id, normalized_address, current_user_id)
                VALUES (:id, 'user@bücher.de', NULL)
                """
            ),
            {"id": generate_snowflake_id()},
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"non-ASCII legacy addresses: mailboxes\.normalized_address",
    )


def test_migration_rejects_mailbox_projection_holder_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice_id = generate_snowflake_id()
    bob_id = generate_snowflake_id()
    mailbox_id = generate_snowflake_id()

    def setup(connection: Any) -> None:
        connection.execute(
            text(
                """
                INSERT INTO users (id, email, name, hashed_password, is_active, role)
                VALUES
                    (:alice_id, 'alice@bizs.app', 'Alice', NULL, true, 'user'),
                    (:bob_id, 'bob@bizs.app', 'Bob', NULL, true, 'user')
                """
            ),
            {"alice_id": alice_id, "bob_id": bob_id},
        )
        connection.execute(
            text(
                """
                INSERT INTO mailboxes (id, normalized_address, current_user_id)
                VALUES (:mailbox_id, 'alice@bizs.app', :bob_id)
                """
            ),
            {"mailbox_id": mailbox_id, "bob_id": bob_id},
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"mailbox projection ownership mismatch for alice@bizs\.app",
    )


def test_migration_rejects_personal_mailbox_without_holder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = generate_snowflake_id()
    mailbox_id = generate_snowflake_id()

    def setup(connection: Any) -> None:
        connection.execute(
            text(
                """
                INSERT INTO users (id, email, name, hashed_password, is_active, role)
                VALUES (:user_id, 'owner@bizs.app', 'Owner', NULL, true, 'user')
                """
            ),
            {"user_id": user_id},
        )
        connection.execute(
            text(
                """
                INSERT INTO mailboxes (id, normalized_address, current_user_id)
                VALUES (:mailbox_id, 'owner@bizs.app', NULL)
                """
            ),
            {"mailbox_id": mailbox_id},
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"mailbox projection ownership mismatch for owner@bizs\.app",
    )


def test_migration_rejects_unowned_mailbox_with_holder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = generate_snowflake_id()
    mailbox_id = generate_snowflake_id()

    def setup(connection: Any) -> None:
        connection.execute(
            text(
                """
                INSERT INTO users (id, email, name, hashed_password, is_active, role)
                VALUES (:user_id, 'owner@bizs.app', 'Owner', NULL, true, 'user')
                """
            ),
            {"user_id": user_id},
        )
        connection.execute(
            text(
                """
                INSERT INTO mailboxes (id, normalized_address, current_user_id)
                VALUES (:mailbox_id, 'stale@bizs.app', :user_id)
                """
            ),
            {"mailbox_id": mailbox_id, "user_id": user_id},
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"mailbox projection ownership mismatch for stale@bizs\.app",
    )


def test_migration_rejects_canonical_mailbox_projection_collision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def setup(connection: Any) -> None:
        connection.execute(
            text(
                """
                INSERT INTO mailboxes (id, normalized_address, current_user_id)
                VALUES
                    (:first_id, ' Duplicate@BIZS.APP ', NULL),
                    (:second_id, 'duplicate@bizs.app', NULL)
                """
            ),
            {
                "first_id": generate_snowflake_id(),
                "second_id": generate_snowflake_id(),
            },
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"Cannot canonicalize mailbox projections; duplicate addresses: duplicate@bizs\.app \(2\)",
    )


def _insert_user(connection: Any, user_id: int, email: str, name: str) -> None:
    connection.execute(
        text(
            """
            INSERT INTO users (id, email, name, hashed_password, is_active, role)
            VALUES (:id, :email, :name, NULL, true, 'user')
            """
        ),
        {"id": user_id, "email": email, "name": name},
    )


def test_migration_retires_empty_group_copies_of_personal_addresses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_engine, engine, config, schema = _migration_test_context(monkeypatch)
    created = False
    hiram_id = generate_snowflake_id()
    platform_id = generate_snowflake_id()
    support_group_id = generate_snowflake_id()
    team_group_id = generate_snowflake_id()
    try:
        with admin_engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        command.upgrade(config, "hysp025")
        with engine.begin() as connection:
            _insert_user(connection, hiram_id, "hiram@bizs.app", "Hiram")
            _insert_user(connection, platform_id, "platform@bizs.app", "Platform")
            connection.execute(
                text(
                    """
                    INSERT INTO user_email_aliases (id, user_id, email)
                    VALUES
                        (:support_alias, :platform_id, 'support@bizs.app'),
                        (:billing_alias, :platform_id, 'billing@bizs.app'),
                        (:shared_alias, :platform_id, 'shared@bizs.app')
                    """
                ),
                {
                    "support_alias": generate_snowflake_id(),
                    "billing_alias": generate_snowflake_id(),
                    "shared_alias": generate_snowflake_id(),
                    "platform_id": platform_id,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO mailboxes (id, normalized_address, current_user_id)
                    VALUES
                        (:support_box, 'support@bizs.app', :platform_id),
                        (:billing_box, 'billing@bizs.app', :platform_id),
                        (:shared_box, 'shared@bizs.app', :platform_id)
                    """
                ),
                {
                    "support_box": generate_snowflake_id(),
                    "billing_box": generate_snowflake_id(),
                    "shared_box": generate_snowflake_id(),
                    "platform_id": platform_id,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO mail_groups (id, email, name, owner_id, is_active)
                    VALUES
                        (:support_group_id, 'support@bizs.app', 'Support', :hiram_id, true),
                        (:team_group_id, 'team@bizs.app', 'Team', :hiram_id, true)
                    """
                ),
                {
                    "support_group_id": support_group_id,
                    "team_group_id": team_group_id,
                    "hiram_id": hiram_id,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO mail_group_members (id, group_id, user_id, role)
                    VALUES (:member_id, :support_group_id, :hiram_id, 'owner')
                    """
                ),
                {
                    "member_id": generate_snowflake_id(),
                    "support_group_id": support_group_id,
                    "hiram_id": hiram_id,
                },
            )
            connection.execute(
                text(
                    """
                    INSERT INTO mail_group_aliases (id, group_id, email)
                    VALUES
                        (:billing_alias, :support_group_id, 'billing@bizs.app'),
                        (:shared_alias, :team_group_id, 'shared@bizs.app')
                    """
                ),
                {
                    "billing_alias": generate_snowflake_id(),
                    "shared_alias": generate_snowflake_id(),
                    "support_group_id": support_group_id,
                    "team_group_id": team_group_id,
                },
            )

        command.upgrade(config, "head")

        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM mail_groups WHERE id = :id"), {"id": support_group_id}) == 0
            assert connection.scalar(text("SELECT count(*) FROM mail_group_members WHERE group_id = :id"), {"id": support_group_id}) == 0
            assert connection.scalar(text("SELECT email FROM mail_groups WHERE id = :id"), {"id": team_group_id}) == "team@bizs.app"
            assert connection.scalar(text("SELECT count(*) FROM mail_group_aliases")) == 0
            owners = connection.execute(
                text(
                    """
                    SELECT normalized_address, owner_kind, owner_ref
                      FROM address_registry
                     ORDER BY normalized_address
                    """
                )
            ).all()
        assert owners == [
            ("billing@bizs.app", OWNER_USER_ALIAS, str(platform_id)),
            ("hiram@bizs.app", OWNER_USER_PRIMARY, str(hiram_id)),
            ("platform@bizs.app", OWNER_USER_PRIMARY, str(platform_id)),
            ("shared@bizs.app", OWNER_USER_ALIAS, str(platform_id)),
            ("support@bizs.app", OWNER_USER_ALIAS, str(platform_id)),
            ("team@bizs.app", "group_primary", str(team_group_id)),
        ]
    finally:
        try:
            if created:
                with admin_engine.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()
            admin_engine.dispose()


def test_migration_keeps_group_collision_when_the_group_has_mail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hiram_id = generate_snowflake_id()
    platform_id = generate_snowflake_id()
    support_group_id = generate_snowflake_id()

    def setup(connection: Any) -> None:
        _insert_user(connection, hiram_id, "hiram@bizs.app", "Hiram")
        _insert_user(connection, platform_id, "platform@bizs.app", "Platform")
        connection.execute(
            text(
                """
                INSERT INTO user_email_aliases (id, user_id, email)
                VALUES (:alias_id, :platform_id, 'support@bizs.app')
                """
            ),
            {"alias_id": generate_snowflake_id(), "platform_id": platform_id},
        )
        connection.execute(
            text(
                """
                INSERT INTO mailboxes (id, normalized_address, current_user_id)
                VALUES (:mailbox_id, 'support@bizs.app', :platform_id)
                """
            ),
            {"mailbox_id": generate_snowflake_id(), "platform_id": platform_id},
        )
        connection.execute(
            text(
                """
                INSERT INTO mail_groups (id, email, name, owner_id, is_active)
                VALUES (:group_id, 'support@bizs.app', 'Support', :hiram_id, true)
                """
            ),
            {"group_id": support_group_id, "hiram_id": hiram_id},
        )
        connection.execute(
            text(
                """
                INSERT INTO email_threads (
                    id, user_id, group_id, subject, participants, message_count, status
                ) VALUES (
                    :thread_id, NULL, :group_id, 'hello', '[]'::json, 0, 'active'
                )
                """
            ),
            {"thread_id": generate_snowflake_id(), "group_id": support_group_id},
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"duplicate canonical owners: support@bizs\.app \(2\)",
    )


def test_migration_canonicalizes_linked_tombstone_mailbox_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin_engine, engine, config, schema = _migration_test_context(monkeypatch)
    created = False
    user_id = generate_snowflake_id()
    mailbox_id = generate_snowflake_id()
    tombstone_id = generate_snowflake_id()
    try:
        with admin_engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        command.upgrade(config, "hysp025")
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO users (id, email, name, hashed_password, is_active, role)
                    VALUES (:user_id, ' User@BIZS.APP ', 'User', NULL, true, 'user')
                    """
                ),
                {"user_id": user_id},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO mailboxes (id, normalized_address, current_user_id)
                    VALUES (:mailbox_id, ' USER@BIZS.APP ', :user_id)
                    """
                ),
                {"mailbox_id": mailbox_id, "user_id": user_id},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO deleted_mail_messages (
                        id, deletion_source, original_message_id, thread_id,
                        user_id, mailbox_id, mailbox_normalized_address,
                        direction, from_address, to_address, occurred_at, raw_size
                    ) VALUES (
                        :id, 'user_thread', :message_id, :thread_id,
                        :user_id, :mailbox_id, ' USER@BIZS.APP ',
                        'inbound', 'sender@example.com', 'user@bizs.app', now(), 0
                    )
                    """
                ),
                {
                    "id": tombstone_id,
                    "message_id": generate_snowflake_id(),
                    "thread_id": generate_snowflake_id(),
                    "user_id": user_id,
                    "mailbox_id": mailbox_id,
                },
            )

        command.upgrade(config, "head")

        with engine.connect() as connection:
            assert (
                connection.scalar(
                    text("SELECT mailbox_normalized_address FROM deleted_mail_messages WHERE id = :id"),
                    {"id": tombstone_id},
                )
                == "user@bizs.app"
            )
    finally:
        try:
            if created:
                with admin_engine.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            engine.dispose()
            admin_engine.dispose()


def test_migration_rejects_linked_tombstone_address_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id = generate_snowflake_id()
    mailbox_id = generate_snowflake_id()

    def setup(connection: Any) -> None:
        connection.execute(
            text(
                """
                INSERT INTO users (id, email, name, hashed_password, is_active, role)
                VALUES (:user_id, 'owner@bizs.app', 'Owner', NULL, true, 'user')
                """
            ),
            {"user_id": user_id},
        )
        connection.execute(
            text(
                """
                INSERT INTO mailboxes (id, normalized_address, current_user_id)
                VALUES (:mailbox_id, 'owner@bizs.app', :user_id)
                """
            ),
            {"mailbox_id": mailbox_id, "user_id": user_id},
        )
        connection.execute(
            text(
                """
                INSERT INTO deleted_mail_messages (
                    id, deletion_source, original_message_id, thread_id,
                    user_id, mailbox_id, mailbox_normalized_address,
                    direction, from_address, to_address, occurred_at, raw_size
                ) VALUES (
                    :id, 'user_thread', :message_id, :thread_id,
                    :user_id, :mailbox_id, 'different@bizs.app',
                    'inbound', 'sender@example.com', 'owner@bizs.app', now(), 0
                )
                """
            ),
            {
                "id": generate_snowflake_id(),
                "message_id": generate_snowflake_id(),
                "thread_id": generate_snowflake_id(),
                "user_id": user_id,
                "mailbox_id": mailbox_id,
            },
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"linked mailbox address mismatch",
    )


def test_migration_rejects_non_ascii_tombstone_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def setup(connection: Any) -> None:
        connection.execute(
            text(
                """
                INSERT INTO deleted_mail_messages (
                    id, deletion_source, original_message_id, thread_id,
                    mailbox_normalized_address, direction, from_address,
                    to_address, occurred_at, raw_size
                ) VALUES (
                    :id, 'orphan_prune', :message_id, :thread_id,
                    'user@bücher.de', 'inbound', 'sender@example.com',
                    'user@bücher.de', now(), 0
                )
                """
            ),
            {
                "id": generate_snowflake_id(),
                "message_id": generate_snowflake_id(),
                "thread_id": generate_snowflake_id(),
            },
        )

    _assert_migration_upgrade_fails(
        monkeypatch,
        setup=setup,
        match=r"non-ASCII legacy addresses: deleted_mail_messages\.mailbox_normalized_address",
    )


def test_migration_triggers_protect_legacy_writers(migrated_postgres_engine: Engine) -> None:
    with migrated_postgres_engine.begin() as connection:
        trigger_rows = connection.execute(
            text(
                """
                SELECT tgname, tgdeferrable, tginitdeferred
                  FROM pg_trigger
                 WHERE tgname IN (
                    'trg_users_address_registry',
                    'trg_users_address_canonical',
                    'trg_user_aliases_address_registry',
                    'trg_user_aliases_address_canonical',
                    'trg_mail_groups_address_registry',
                    'trg_mail_groups_address_canonical',
                    'trg_group_aliases_address_registry',
                    'trg_group_aliases_address_canonical',
                    'trg_mailboxes_address_canonical',
                    'trg_tombstones_address_canonical'
                 )
                 ORDER BY tgname
                """
            )
        ).all()
        assert trigger_rows == [
            ("trg_group_aliases_address_canonical", False, False),
            ("trg_group_aliases_address_registry", True, True),
            ("trg_mail_groups_address_canonical", False, False),
            ("trg_mail_groups_address_registry", True, True),
            ("trg_mailboxes_address_canonical", False, False),
            ("trg_tombstones_address_canonical", False, False),
            ("trg_user_aliases_address_canonical", False, False),
            ("trg_user_aliases_address_registry", True, True),
            ("trg_users_address_canonical", False, False),
            ("trg_users_address_registry", True, True),
        ]

        user_id = generate_snowflake_id()
        connection.execute(
            text(
                """
                INSERT INTO users (id, email, name, hashed_password, is_active, role)
                VALUES (:id, ' Old-Writer@BIZS.APP ', 'Old Writer', NULL, true, 'user')
                """
            ),
            {"id": user_id},
        )
        mailbox_id = generate_snowflake_id()
        connection.execute(
            text(
                """
                INSERT INTO mailboxes (id, normalized_address, current_user_id)
                VALUES (:id, ' OLD-WRITER@BIZS.APP ', :user_id)
                """
            ),
            {"id": mailbox_id, "user_id": user_id},
        )
        tombstone_id = generate_snowflake_id()
        connection.execute(
            text(
                """
                INSERT INTO deleted_mail_messages (
                    id, deletion_source, original_message_id, thread_id,
                    user_id, mailbox_id, mailbox_normalized_address,
                    direction, from_address, to_address, occurred_at, raw_size
                ) VALUES (
                    :id, 'user_thread', :message_id, :thread_id,
                    :user_id, :mailbox_id, ' OLD-WRITER@BIZS.APP ',
                    'inbound', 'sender@example.com', 'old-writer@bizs.app', now(), 0
                )
                """
            ),
            {
                "id": tombstone_id,
                "message_id": generate_snowflake_id(),
                "thread_id": generate_snowflake_id(),
                "user_id": user_id,
                "mailbox_id": mailbox_id,
            },
        )

    with migrated_postgres_engine.connect() as connection:
        assert (
            connection.scalar(
                text("SELECT email FROM users WHERE id = :id"),
                {"id": user_id},
            )
            == "old-writer@bizs.app"
        )
        assert (
            connection.scalar(
                text("SELECT normalized_address FROM mailboxes WHERE current_user_id = :id"),
                {"id": user_id},
            )
            == "old-writer@bizs.app"
        )
        assert (
            connection.scalar(
                text("SELECT mailbox_normalized_address FROM deleted_mail_messages WHERE id = :id"),
                {"id": tombstone_id},
            )
            == "old-writer@bizs.app"
        )
        row = connection.execute(
            text(
                """
                SELECT state, address_kind, owner_kind, owner_ref, source_ref
                  FROM address_registry
                 WHERE normalized_address = 'old-writer@bizs.app'
                """
            )
        ).one()
        assert row == (ADDRESS_ASSIGNED, "legacy", OWNER_USER_PRIMARY, str(user_id), str(user_id))

    with migrated_postgres_engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET email = 'old-writer-new@bizs.app' WHERE id = :id"),
            {"id": user_id},
        )

    with migrated_postgres_engine.connect() as connection:
        addresses = connection.scalars(
            text("SELECT normalized_address FROM address_registry WHERE owner_ref = :owner_ref ORDER BY normalized_address"),
            {"owner_ref": str(user_id)},
        ).all()
        assert addresses == ["old-writer-new@bizs.app"]

    conflict_id = generate_snowflake_id()
    with migrated_postgres_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO address_registry (
                    normalized_address, state, address_kind, revision, policy_version
                ) VALUES ('retired@bizs.app', 'retired', 'managed', 1, 'managed-mail-v1')
                """
            )
        )
    with pytest.raises(Exception, match="already occupied"):
        with migrated_postgres_engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO users (id, email, name, hashed_password, is_active, role)
                    VALUES (:id, 'retired@bizs.app', 'Conflict', NULL, true, 'user')
                    """
                ),
                {"id": conflict_id},
            )
    with migrated_postgres_engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM users WHERE id = :id"), {"id": conflict_id}) == 0


@pytest.mark.parametrize(
    ("table", "column", "insert_sql", "parameters"),
    [
        (
            "users",
            "email",
            """
            INSERT INTO users (id, email, name, hashed_password, is_active, role)
            VALUES (:id, :address, 'Unicode User', NULL, true, 'user')
            """,
            {},
        ),
        (
            "user_email_aliases",
            "email",
            """
            INSERT INTO user_email_aliases (id, user_id, email)
            VALUES (:id, :owner_id, :address)
            """,
            {"owner_id": None},
        ),
        (
            "mail_groups",
            "email",
            """
            INSERT INTO mail_groups (
                id, email, name, description, owner_id, is_active
            ) VALUES (:id, :address, 'Unicode Group', NULL, :owner_id, true)
            """,
            {"owner_id": None},
        ),
        (
            "mail_group_aliases",
            "email",
            """
            INSERT INTO mail_group_aliases (id, group_id, email)
            VALUES (:id, :group_id, :address)
            """,
            {"group_id": None},
        ),
        (
            "mailboxes",
            "normalized_address",
            """
            INSERT INTO mailboxes (id, normalized_address, current_user_id)
            VALUES (:id, :address, NULL)
            """,
            {},
        ),
        (
            "deleted_mail_messages",
            "mailbox_normalized_address",
            """
            INSERT INTO deleted_mail_messages (
                id, deletion_source, original_message_id, thread_id,
                mailbox_normalized_address, direction, from_address,
                to_address, occurred_at, raw_size
            ) VALUES (
                :id, 'orphan_prune', :message_id, :thread_id,
                :address, 'inbound', 'sender@example.com',
                'user@bizs.app', now(), 0
            )
            """,
            {"message_id": None, "thread_id": None},
        ),
    ],
)
def test_migration_triggers_reject_non_ascii_old_writer_addresses(
    migrated_postgres_engine: Engine,
    table: str,
    column: str,
    insert_sql: str,
    parameters: dict[str, int | None],
) -> None:
    owner_id = generate_snowflake_id()
    group_id = generate_snowflake_id()
    with migrated_postgres_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO users (id, email, name, hashed_password, is_active, role)
                VALUES (:id, :email, 'Owner', NULL, true, 'user')
                """
            ),
            {"id": owner_id, "email": f"owner-{owner_id}@bizs.app"},
        )
        connection.execute(
            text(
                """
                INSERT INTO mail_groups (
                    id, email, name, description, owner_id, is_active
                ) VALUES (:id, :email, 'Group', NULL, :owner_id, true)
                """
            ),
            {
                "id": group_id,
                "email": f"group-{group_id}@bizs.app",
                "owner_id": owner_id,
            },
        )

    values = {
        "id": generate_snowflake_id(),
        "address": "user@bücher.de",
        "owner_id": owner_id,
        "group_id": group_id,
        "message_id": generate_snowflake_id(),
        "thread_id": generate_snowflake_id(),
        **{key: value for key, value in parameters.items() if value is not None},
    }
    with pytest.raises(Exception, match="must contain only ASCII characters"):
        with migrated_postgres_engine.begin() as connection:
            connection.execute(text(insert_sql), values)

    with migrated_postgres_engine.connect() as connection:
        assert (
            connection.scalar(
                text(f"SELECT count(*) FROM {table} WHERE {column} = :address"),
                {"address": "user@bücher.de"},
            )
            == 0
        )


def test_migration_triggers_allow_current_dual_write(migrated_postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=migrated_postgres_engine)
    user_id = generate_snowflake_id()
    with session_factory() as session:
        user = User(
            id=user_id,
            email="dual-write@bizs.app",
            name="Dual Write",
            hashed_password=None,
            is_active=True,
            role="user",
        )
        session.add(user)
        session.flush()
        claim_legacy_address(
            session,
            address=user.email,
            owner_kind=OWNER_USER_PRIMARY,
            owner_ref=user.id,
            source_ref=user.id,
        )
        sync_mailbox_for_user_primary(session, user)
        session.commit()

    with session_factory() as session:
        user = session.get(User, user_id)
        assert user is not None
        transfer_user_primary_address(session, user, "dual-write-new@bizs.app")
        session.commit()

    with session_factory() as session:
        user = session.get(User, user_id)
        assert user is not None
        assert user.email == "dual-write-new@bizs.app"
        registry = session.get(AddressRegistry, user.email)
        assert registry is not None
        assert registry.owner_kind == OWNER_USER_PRIMARY
        assert registry.owner_ref == str(user_id)


def test_concurrent_claim_transitions_serialize(postgres_engine: Engine) -> None:
    session_factory = sessionmaker(bind=postgres_engine)
    with session_factory() as setup:
        principal = _principal(_identity(setup))
        claim = reserve_address(
            setup,
            principal=principal,
            operation_id="protected-claim",
            local_part="support-team",
            organization_ref="org_1",
            beneficiary_ref="person_1",
            actor_ref="actor_1",
        )
        claim_id = int(claim.response["claim_id"])

    def transition(operation_id: str, action: str):
        def call(barrier: threading.Barrier):
            with session_factory() as session:
                _synchronize_postgres(session, barrier)
                return transition_claim(
                    session,
                    principal=principal,
                    operation_id=operation_id,
                    claim_id=claim_id,
                    action=action,
                    actor_ref="reviewer_1",
                    reason_code="reviewed",
                )

        return call

    results = _run_together(transition("approve-claim", "approve"), transition("reject-claim", "reject"))

    errors = [result for result in results if isinstance(result, ManagedMailError)]
    successes = [result for result in results if not isinstance(result, Exception)]
    assert len(successes) == 1
    assert [error.code for error in errors] == ["invalid_claim_transition"]
