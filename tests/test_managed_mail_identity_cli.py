"""SQLite tests for managed-mail service identity operator commands."""

from __future__ import annotations

import importlib
import re
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from click.testing import CliRunner
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.cli import cli
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base
from hysp_mail.database.models.managed_mail import PlatformServiceIdentity
from hysp_mail.features.managed_mail.identity_operator import (
    IdentityConflictError,
    IdentityValidationError,
    create_service_identity,
    hash_service_credential,
    revoke_service_identity,
    rotate_service_identity,
)

_CREDENTIAL_RE = re.compile(r"^bms_[A-Za-z0-9_-]{40,}$")


@pytest.fixture
def db_session(monkeypatch: pytest.MonkeyPatch) -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine)
    session = maker()

    @contextmanager
    def fake_db_session():
        yield session

    cli_module = importlib.import_module("hysp_mail.cli.managed_mail")
    monkeypatch.setattr(cli_module, "get_db_session", fake_db_session)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("MAIL_GROUP_DOMAIN", "bizs.app")
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", "bizs.dev")
    get_settings.cache_clear()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()
        get_settings.cache_clear()


def _credential_lines(output: str) -> list[str]:
    return [line for line in output.splitlines() if _CREDENTIAL_RE.fullmatch(line)]


def _invoke_create(runner: CliRunner, name: str, **overrides: str):
    args = [
        "managed-mail",
        "create",
        "--name",
        name,
        "--allowed-domain",
        overrides.get("allowed_domain", "bizs.app"),
        "--scope",
        overrides.get("scope", "managed-mail:claims"),
        "--environment",
        overrides.get("environment", "test"),
    ]
    if "resource_prefix" in overrides:
        args.extend(["--resource-prefix", overrides["resource_prefix"]])
    return runner.invoke(cli, args)


def test_recover_write_cli_redacts_storage_configuration_failure(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from hysp_mail.features.managed_mail import reconcile

    def unconfigured(_db: Session, *, receipt_id: int) -> str:
        assert receipt_id == 123
        raise reconcile.ManagedInboundUnverifiable("private provider diagnostics")

    monkeypatch.setattr(reconcile, "recover_admitted_write", unconfigured)
    result = CliRunner().invoke(cli, ["managed-mail", "recover-write", "--receipt-id", "123"])
    assert result.exit_code != 0
    assert "Write remains unresolved" in result.output
    assert "private provider diagnostics" not in result.output


def test_reconcile_cli_reports_blocked_and_rejects_missing_epoch(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from hysp_mail.features.managed_mail import reconcile

    def blocked(_db: Session, *, resource_id: int, epoch_id: int, batch_size: int, after_id: int) -> reconcile.ReconcileProgress:
        assert (resource_id, epoch_id, batch_size, after_id) == (10, 11, 2, 3)
        return reconcile.ReconcileProgress(scanned=2, indexed=1, blocked=1, next_id=99)

    monkeypatch.setattr(reconcile, "reconcile_stored_receipts", blocked)
    args = ["managed-mail", "reconcile-inbound", "--resource-id", "10", "--epoch-id", "11", "--batch-size", "2", "--after-id", "3"]
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert "Scanned 2; indexed 1; blocked 1; next-id 99" in result.output

    def missing(_db: Session, *, resource_id: int, epoch_id: int, batch_size: int, after_id: int) -> reconcile.ReconcileProgress:
        raise reconcile.ManagedInboundUnverifiable("private receipt evidence")

    monkeypatch.setattr(reconcile, "reconcile_stored_receipts", missing)
    result = CliRunner().invoke(cli, args)
    assert result.exit_code != 0
    assert "Inbound reconciliation failed" in result.output
    assert "private receipt evidence" not in result.output


def test_purge_due_cli_reports_blocks_without_exposing_storage_errors(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from hysp_mail.features.managed_mail import purge

    def blocked(_db: Session, *, batch_size: int, max_epochs: int):
        assert (batch_size, max_epochs) == (2, 3)
        return [purge.PurgeProgress(10, 11, "blocked"), purge.PurgeProgress(12, 13, "purged")]

    monkeypatch.setattr(purge, "purge_due_epochs", blocked)
    result = CliRunner().invoke(cli, ["managed-mail", "purge-due", "--batch-size", "2", "--max-epochs", "3"])
    assert result.exit_code != 0
    assert "Epoch 11: blocked" in result.output
    assert "Epoch 13: purged" in result.output
    assert "inspect and alert operators" in result.output


def test_purge_cli_alerts_on_unresolved_provider_write(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from hysp_mail.features.managed_mail import purge

    monkeypatch.setattr(
        purge, "purge_epoch", lambda _db, *, resource_id, epoch_id, batch_size: purge.PurgeProgress(resource_id, epoch_id, "waiting_for_uploads")
    )
    result = CliRunner().invoke(cli, ["managed-mail", "purge", "--resource-id", "10", "--epoch-id", "11"])
    assert result.exit_code != 0
    assert "Epoch 11: waiting_for_uploads" in result.output
    assert "operator review" in result.output


@pytest.mark.parametrize("state", ["blocked", "waiting_for_uploads"])
def test_purge_due_cli_alerts_on_unresolved_provider_write(db_session: Session, monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    from hysp_mail.features.managed_mail import purge

    monkeypatch.setattr(purge, "purge_due_epochs", lambda _db, *, batch_size, max_epochs: [purge.PurgeProgress(10, 11, state)])
    result = CliRunner().invoke(cli, ["managed-mail", "purge-due"])
    assert result.exit_code != 0
    assert f"Epoch 11: {state}" in result.output
    assert "inspect and alert operators" in result.output


def test_purge_due_cli_succeeds_when_no_epoch_is_blocked(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from hysp_mail.features.managed_mail import purge

    monkeypatch.setattr(purge, "purge_due_epochs", lambda _db, *, batch_size, max_epochs: [])
    result = CliRunner().invoke(cli, ["managed-mail", "purge-due"])
    assert result.exit_code == 0, result.output
    assert "Checked 0 due epoch(s)" in result.output


def test_create_prints_plaintext_once_and_persists_only_hash_and_prefix(db_session: Session) -> None:
    result = _invoke_create(CliRunner(), "marketplace", resource_prefix="mailbox_")

    assert result.exit_code == 0, result.output
    credentials = _credential_lines(result.output)
    assert len(credentials) == 1
    plaintext = credentials[0]

    db_session.expire_all()
    identity = db_session.query(PlatformServiceIdentity).one()
    assert identity.name == "marketplace"
    assert identity.credential_hash == hash_service_credential(plaintext)
    assert identity.credential_hash != plaintext
    assert identity.credential_prefix == plaintext[:12]
    assert identity.scopes == ["managed-mail:claims"]
    assert identity.allowed_domain == "bizs.app"
    assert identity.environment == "test"
    assert identity.resource_prefix == "mailbox_"
    assert identity.revision == 1
    assert plaintext not in repr(identity.__dict__)


def test_rotate_invalidates_old_secret_and_does_not_print_it(db_session: Session) -> None:
    runner = CliRunner()
    create_result = _invoke_create(runner, "marketplace")
    old_plaintext = _credential_lines(create_result.output)[0]
    old_hash = hash_service_credential(old_plaintext)

    rotate_result = runner.invoke(
        cli,
        ["managed-mail", "rotate", "--name", "marketplace", "--expected-revision", "1"],
    )

    assert rotate_result.exit_code == 0, rotate_result.output
    credentials = _credential_lines(rotate_result.output)
    assert len(credentials) == 1
    new_plaintext = credentials[0]
    assert new_plaintext != old_plaintext
    assert old_plaintext not in rotate_result.output

    db_session.expire_all()
    identity = db_session.query(PlatformServiceIdentity).one()
    assert identity.credential_hash == hash_service_credential(new_plaintext)
    assert identity.credential_hash != old_hash
    assert identity.credential_prefix == new_plaintext[:12]
    assert identity.revision == 2


def test_rotation_and_revocation_require_revision_fence(db_session: Session) -> None:
    runner = CliRunner()
    create_result = _invoke_create(runner, "marketplace")
    plaintext = _credential_lines(create_result.output)[0]

    rotate_without_fence = runner.invoke(cli, ["managed-mail", "rotate", "--name", "marketplace"])
    revoke_without_fence = runner.invoke(cli, ["managed-mail", "revoke", "--name", "marketplace"])

    assert rotate_without_fence.exit_code != 0
    assert "Missing option '--expected-revision'" in rotate_without_fence.output
    assert revoke_without_fence.exit_code != 0
    assert "Missing option '--expected-revision'" in revoke_without_fence.output
    db_session.expire_all()
    identity = db_session.query(PlatformServiceIdentity).one()
    assert identity.revision == 1
    assert identity.credential_hash == hash_service_credential(plaintext)
    assert identity.is_active is True


def test_revoke_is_independent_and_list_never_exposes_hashes(db_session: Session) -> None:
    runner = CliRunner()
    first = _invoke_create(runner, "marketplace-a")
    second = _invoke_create(runner, "marketplace-b", scope="managed-mail:read")
    first_plaintext = _credential_lines(first.output)[0]
    second_plaintext = _credential_lines(second.output)[0]

    revoke_result = runner.invoke(
        cli,
        ["managed-mail", "revoke", "--name", "marketplace-a", "--expected-revision", "1"],
    )
    assert revoke_result.exit_code == 0, revoke_result.output

    db_session.expire_all()
    identities = {identity.name: identity for identity in db_session.query(PlatformServiceIdentity).order_by(PlatformServiceIdentity.name).all()}
    assert identities["marketplace-a"].is_active is False
    assert identities["marketplace-a"].revoked_at is not None
    assert identities["marketplace-a"].revision == 2
    assert identities["marketplace-b"].is_active is True
    assert identities["marketplace-b"].revoked_at is None

    list_result = runner.invoke(cli, ["managed-mail", "list"])
    assert list_result.exit_code == 0, list_result.output
    assert "marketplace-a" in list_result.output
    assert "revoked" in list_result.output
    assert "marketplace-b" in list_result.output
    assert "active" in list_result.output
    assert identities["marketplace-a"].credential_prefix in list_result.output
    assert identities["marketplace-b"].credential_prefix in list_result.output
    assert first_plaintext not in list_result.output
    assert second_plaintext not in list_result.output
    assert identities["marketplace-a"].credential_hash not in list_result.output
    assert identities["marketplace-b"].credential_hash not in list_result.output


def test_failed_commit_rolls_back_and_never_prints_generated_credential(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_commit() -> None:
        raise SQLAlchemyError("simulated failure")

    monkeypatch.setattr(db_session, "commit", fail_commit)
    result = _invoke_create(CliRunner(), "marketplace")

    assert result.exit_code != 0
    assert "database error" in result.output
    assert _credential_lines(result.output) == []
    assert db_session.query(PlatformServiceIdentity).count() == 0


def test_cli_rejects_invalid_policy_without_persisting(db_session: Session) -> None:
    runner = CliRunner()
    unsupported_domain = _invoke_create(runner, "bad-domain", allowed_domain="example.com")
    invalid_environment = _invoke_create(runner, "bad-env", environment="Production West")
    invalid_prefix = _invoke_create(runner, "bad-prefix", resource_prefix="mailbox/../../")
    unsupported_scope = runner.invoke(
        cli,
        [
            "managed-mail",
            "create",
            "--name",
            "bad-scope",
            "--allowed-domain",
            "bizs.app",
            "--scope",
            "mail:send",
            "--environment",
            "test",
        ],
    )

    assert unsupported_domain.exit_code != 0
    assert "must use bizs.app" in unsupported_domain.output
    assert invalid_environment.exit_code != 0
    assert "environment" in invalid_environment.output
    assert invalid_prefix.exit_code != 0
    assert "resource prefix" in invalid_prefix.output
    unsupported_managed_domain = _invoke_create(runner, "dev-domain", allowed_domain="bizs.dev")

    assert unsupported_scope.exit_code != 0
    assert "Invalid value for '--scope'" in unsupported_scope.output
    assert unsupported_managed_domain.exit_code != 0
    assert "must use bizs.app" in unsupported_managed_domain.output
    assert db_session.query(PlatformServiceIdentity).count() == 0


def test_service_helpers_require_commit_and_reject_revoked_rotation(db_session: Session) -> None:
    issued = create_service_identity(
        db_session,
        name="marketplace",
        allowed_domain="BIZS.APP.",
        scopes=("managed-mail:read", "managed-mail:read"),
        environment="TEST",
        resource_prefix=None,
        supported_domains={"bizs.app"},
    )
    assert issued.identity.allowed_domain == "bizs.app"
    assert issued.identity.scopes == ["managed-mail:read"]
    assert issued.identity.environment == "test"
    db_session.rollback()
    assert db_session.query(PlatformServiceIdentity).count() == 0

    issued = create_service_identity(
        db_session,
        name="marketplace",
        allowed_domain="bizs.app",
        scopes=("managed-mail:read",),
        environment="test",
        resource_prefix=None,
        supported_domains={"bizs.app"},
    )
    db_session.commit()
    with pytest.raises(IdentityConflictError, match="revision changed"):
        rotate_service_identity(db_session, name="marketplace", expected_revision=999)
    db_session.rollback()

    revoke_service_identity(
        db_session,
        name="marketplace",
        now=datetime(2026, 9, 26, tzinfo=UTC),
        expected_revision=1,
    )
    db_session.commit()

    with pytest.raises(IdentityConflictError, match="revision changed"):
        rotate_service_identity(db_session, name="marketplace", expected_revision=1)
    with pytest.raises(IdentityConflictError, match="revision changed"):
        revoke_service_identity(db_session, name="marketplace", expected_revision=1)
    with pytest.raises(IdentityValidationError, match="unsupported scope"):
        create_service_identity(
            db_session,
            name="other",
            allowed_domain="bizs.app",
            scopes=("managed-mail:admin",),
            environment="test",
            resource_prefix=None,
            supported_domains={"bizs.app"},
        )
