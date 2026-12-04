"""Operator commands for managed-mail service identities."""

from __future__ import annotations

from contextlib import contextmanager

import click
from azure.core.exceptions import AzureError
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db_session
from hysp_mail.features.managed_mail.identity_operator import (
    IdentityConflictError,
    IdentityNotFoundError,
    IdentityValidationError,
    create_service_identity,
    list_service_identities,
    revoke_service_identity,
    rotate_service_identity,
)
from hysp_mail.features.managed_mail.policy import MANAGED_MAIL_SCOPES
from hysp_mail.storage.physical_account import UnknownPhysicalAccount


@contextmanager
def _transaction_error(operation: str):
    """Map expected lifecycle and database failures to content-free CLI errors."""
    try:
        yield
    except (IdentityConflictError, IdentityNotFoundError, IdentityValidationError) as exc:
        raise click.ClickException(str(exc)) from None
    except IntegrityError as exc:
        raise click.ClickException(f"database conflict; {operation} was not applied") from exc
    except SQLAlchemyError as exc:
        raise click.ClickException(f"database error; {operation} was not applied") from exc


_SCOPE_OPTION = click.option(
    "--scope",
    "scopes",
    multiple=True,
    type=click.Choice(sorted(MANAGED_MAIL_SCOPES), case_sensitive=False),
    required=True,
    help="Allowed managed-mail scope; repeat for multiple scopes.",
)


@click.group("managed-mail")
def managed_mail() -> None:
    """Manage managed-mail service identities."""


@managed_mail.command("create")
@click.option("--name", required=True, help="Unique service identity name.")
@click.option("--allowed-domain", required=True, help="Configured mail domain this identity may manage.")
@_SCOPE_OPTION
@click.option("--environment", default=None, help="Deployment environment (defaults to ENVIRONMENT).")
@click.option("--resource-prefix", default=None, help="Optional required prefix for platform resource references.")
def create_identity(
    name: str,
    allowed_domain: str,
    scopes: tuple[str, ...],
    environment: str | None,
    resource_prefix: str | None,
) -> None:
    """Create an identity and print its credential exactly once."""
    settings = get_settings()
    with _transaction_error("service identity creation"):
        with get_db_session() as db:
            try:
                issued = create_service_identity(
                    db,
                    name=name,
                    allowed_domain=allowed_domain,
                    scopes=scopes,
                    environment=environment or settings.ENVIRONMENT,
                    resource_prefix=resource_prefix,
                    supported_domains=settings.all_supported_domains(),
                )
                identity_name = issued.identity.name
                plaintext = issued.plaintext
                db.commit()
            except Exception:
                db.rollback()
                raise

    click.echo(f"Created service identity {identity_name}.", err=True)
    click.echo(plaintext)


@managed_mail.command("rotate")
@click.option("--name", required=True, help="Service identity name.")
@click.option("--expected-revision", type=click.IntRange(min=1), required=True, help="Required optimistic concurrency fence.")
def rotate_identity(name: str, expected_revision: int) -> None:
    """Rotate an active identity and print the replacement credential once."""
    with _transaction_error("credential rotation"):
        with get_db_session() as db:
            try:
                issued = rotate_service_identity(db, name=name, expected_revision=expected_revision)
                identity_name = issued.identity.name
                plaintext = issued.plaintext
                db.commit()
            except Exception:
                db.rollback()
                raise

    click.echo(f"Rotated service identity {identity_name}.", err=True)
    click.echo(plaintext)


@managed_mail.command("revoke")
@click.option("--name", required=True, help="Service identity name.")
@click.option("--expected-revision", type=click.IntRange(min=1), required=True, help="Required optimistic concurrency fence.")
def revoke_identity(name: str, expected_revision: int) -> None:
    """Revoke one service identity."""
    with _transaction_error("service identity revocation"):
        with get_db_session() as db:
            try:
                identity = revoke_service_identity(db, name=name, expected_revision=expected_revision)
                identity_name = identity.name
                db.commit()
            except Exception:
                db.rollback()
                raise

    click.echo(f"Revoked service identity {identity_name}.")


@managed_mail.command("purge")
@click.option("--resource-id", type=click.IntRange(min=1), required=True)
@click.option("--epoch-id", type=click.IntRange(min=1), required=True)
@click.option("--batch-size", type=click.IntRange(min=1, max=1000), default=100, show_default=True)
def purge_ownership_epoch(resource_id: int, epoch_id: int, batch_size: int) -> None:
    """Run one bounded purge step; repeat until the epoch reports purged."""
    from hysp_mail.features.managed_mail.purge import PurgeBlocked, purge_epoch

    try:
        with get_db_session() as db:
            result = purge_epoch(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=batch_size)
    except (PurgeBlocked, UnknownPhysicalAccount, SQLAlchemyError, OSError, BotoCoreError, ClientError, AzureError) as exc:
        raise click.ClickException("Epoch purge did not complete; inventory/state/storage must be checked before retry") from exc
    click.echo(f"Epoch {result.epoch_id}: {result.state}; processed {result.deleted} rows/objects")
    if result.state == "waiting_for_uploads":
        raise click.ClickException("Unresolved provider write intent requires operator review; epoch purge remains blocked")


@managed_mail.command("purge-due")
@click.option("--batch-size", type=click.IntRange(min=1, max=1000), default=100, show_default=True)
@click.option("--max-epochs", type=click.IntRange(min=1, max=1000), default=10, show_default=True)
def purge_due_ownership_epochs(batch_size: int, max_epochs: int) -> None:
    """Run one bounded step per due epoch; schedule externally and review blocks."""
    from hysp_mail.features.managed_mail.purge import purge_due_epochs

    try:
        with get_db_session() as db:
            results = purge_due_epochs(db, batch_size=batch_size, max_epochs=max_epochs)
    except (UnknownPhysicalAccount, SQLAlchemyError, OSError, BotoCoreError, ClientError, AzureError) as exc:
        raise click.ClickException("Due-epoch purge failed; check database and storage before retry") from exc
    for result in results:
        click.echo(f"Epoch {result.epoch_id}: {result.state}; processed {result.deleted} rows/objects")
    if any(result.state in {"blocked", "waiting_for_uploads"} for result in results):
        raise click.ClickException("One or more due epochs are blocked by inventory or unresolved writes; inspect and alert operators")
    click.echo(f"Checked {len(results)} due epoch(s)")


@managed_mail.command("recover-write")
@click.option("--receipt-id", type=click.IntRange(min=1), required=True)
def recover_write(receipt_id: int) -> None:
    """Confirm one admitted PUT from exact provider HEAD; never clear an absent write."""
    from hysp_mail.features.managed_mail.ingest import ManagedInboundUnverifiable
    from hysp_mail.features.managed_mail.reconcile import recover_admitted_write

    try:
        with get_db_session() as db:
            state = recover_admitted_write(db, receipt_id=receipt_id)
    except (ManagedInboundUnverifiable, UnknownPhysicalAccount, SQLAlchemyError, OSError, BotoCoreError, ClientError, AzureError) as exc:
        raise click.ClickException("Write remains unresolved; inspect its captured target and provider evidence") from exc
    click.echo(f"Receipt {receipt_id}: {state}")


@managed_mail.command("reconcile-inbound")
@click.option("--resource-id", type=click.IntRange(min=1), required=True)
@click.option("--epoch-id", type=click.IntRange(min=1), required=True)
@click.option("--batch-size", type=click.IntRange(min=1, max=1000), default=100, show_default=True)
@click.option("--after-id", type=click.IntRange(min=0), default=0, show_default=True)
def reconcile_inbound(resource_id: int, epoch_id: int, batch_size: int, after_id: int) -> None:
    """Index one bounded page of stored pending receipts; retry blocked rows later."""
    from hysp_mail.features.managed_mail.ingest import ManagedInboundUnverifiable
    from hysp_mail.features.managed_mail.reconcile import reconcile_stored_receipts

    try:
        with get_db_session() as db:
            result = reconcile_stored_receipts(db, resource_id=resource_id, epoch_id=epoch_id, batch_size=batch_size, after_id=after_id)
    except (ManagedInboundUnverifiable, UnknownPhysicalAccount, SQLAlchemyError, OSError, BotoCoreError, ClientError, AzureError) as exc:
        raise click.ClickException("Inbound reconciliation failed; inspect inventory and storage") from exc
    click.echo(f"Scanned {result.scanned}; indexed {result.indexed}; blocked {result.blocked}; next-id {result.next_id or 0}")
    if result.blocked:
        raise click.ClickException("Stored receipts remain unindexed; inspect provider evidence and retry")


@managed_mail.command("reconcile-inbound-due")
@click.option("--batch-size", type=click.IntRange(min=1, max=1000), default=100, show_default=True)
@click.option("--max-epochs", type=click.IntRange(min=1, max=1000), default=10, show_default=True)
def reconcile_inbound_due(batch_size: int, max_epochs: int) -> None:
    """Index one page on every epoch that still has a stored pending receipt."""
    from hysp_mail.features.managed_mail.ingest import ManagedInboundUnverifiable
    from hysp_mail.features.managed_mail.reconcile import reconcile_pending_receipts

    try:
        with get_db_session() as db:
            result = reconcile_pending_receipts(db, batch_size=batch_size, max_epochs=max_epochs)
    except (ManagedInboundUnverifiable, UnknownPhysicalAccount, SQLAlchemyError, OSError, BotoCoreError, ClientError, AzureError) as exc:
        raise click.ClickException("Inbound reconciliation sweep failed; inspect inventory and storage") from exc
    click.echo(f"Epochs {result.epochs}; scanned {result.scanned}; indexed {result.indexed}; blocked {result.blocked}")
    if result.blocked:
        raise click.ClickException("Stored receipts remain unindexed; inspect provider evidence and retry")


@managed_mail.command("publish-events")
@click.option("--batch-size", type=click.IntRange(min=1, max=100), default=50, show_default=True)
def publish_events(batch_size: int) -> None:
    """Publish one bounded outbox batch; schedule this command continuously."""
    from hysp_mail.features.managed_mail.publish_events import publish_once

    try:
        result = publish_once(get_settings(), limit=batch_size)
    except (ValueError, SQLAlchemyError) as exc:
        raise click.ClickException("Managed-mail event publisher is unconfigured or unavailable") from exc
    click.echo(f"Claimed {result.claimed}; published {result.published}; pending {result.pending}")
    if result.pending:
        raise click.ClickException("Mail facts remain pending; delivery must be retried and monitored")


@managed_mail.command("dispatch-outbound")
@click.option("--limit", type=click.IntRange(min=1, max=50), default=10, show_default=True)
def dispatch_outbound(limit: int) -> None:
    """Dispatch prepared managed sends with their snapshotted provider idempotency keys."""
    from hysp_mail.features.managed_mail.outbound import dispatch_once

    try:
        delivered = dispatch_once(limit=limit)
    except (ValueError, SQLAlchemyError) as exc:
        raise click.ClickException("Managed outbound dispatch is unconfigured or unavailable") from exc
    click.echo(f"Delivered {delivered}")


@managed_mail.command("process-exports")
@click.option("--limit", type=click.IntRange(min=1, max=20), default=5, show_default=True)
def process_exports_command(limit: int) -> None:
    """Build one page of queued epoch exports."""
    from hysp_mail.features.managed_mail.exporting import process_once

    try:
        done = process_once(limit=limit)
    except (ValueError, SQLAlchemyError) as exc:
        raise click.ClickException("Managed export worker is unconfigured or unavailable") from exc
    click.echo(f"Ready {done}")


@managed_mail.command("expire-exports")
@click.option("--limit", type=click.IntRange(min=1, max=100), default=20, show_default=True)
def expire_exports_command(limit: int) -> None:
    """Expire ready exports and emit export.expired."""
    from hysp_mail.features.managed_mail.exporting import expire_once

    try:
        expired = expire_once(limit=limit)
    except (ValueError, SQLAlchemyError) as exc:
        raise click.ClickException("Managed export expiry is unavailable") from exc
    click.echo(f"Expired {expired}")


@managed_mail.command("list")
def list_identities() -> None:
    """List service identities using safe credential prefixes only."""
    try:
        with get_db_session() as db:
            rows = list_service_identities(db)
    except SQLAlchemyError as exc:
        raise click.ClickException("database error; service identities could not be listed") from exc

    if not rows:
        click.echo("No managed-mail service identities found.")
        return

    click.echo(f"{'NAME':<28} {'PREFIX':<12} {'DOMAIN':<24} {'ENVIRONMENT':<16} {'REV':<5} {'STATUS':<8} SCOPES")
    click.echo("-" * 120)
    for identity in rows:
        status = "active" if identity.is_active and identity.revoked_at is None else "revoked"
        environment = identity.environment or "-"
        scopes = ",".join(sorted(str(scope) for scope in (identity.scopes or [])))
        click.echo(
            f"{identity.name:<28} {identity.credential_prefix:<12} {identity.allowed_domain:<24} "
            f"{environment:<16} {identity.revision:<5} {status:<8} {scopes}",
        )
