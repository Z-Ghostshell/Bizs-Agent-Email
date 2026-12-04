import click

from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db_session
from hysp_mail.database.models.user import USER_ROLE_ADMIN, USER_ROLE_USER, User
from hysp_mail.features.accounts.address_registry import AddressConflictError
from hysp_mail.features.accounts.mailbox import sync_mailbox_for_user_primary
from hysp_mail.protocol.addressing import InvalidAddressError, canonicalize_address
from hysp_mail.utils.snowflake import generate_snowflake_id

_VALID_ROLES = (USER_ROLE_USER, USER_ROLE_ADMIN)


@click.group("users")
def users() -> None:
    """Manage users (no public registration)."""


@users.command("create")
@click.option("--email", required=True, help="User email (mailbox address)")
@click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
@click.option("--name", default="", help="Display name")
@click.option("--role", default=USER_ROLE_USER, type=click.Choice(_VALID_ROLES), help="User role")
def create_user(email: str, password: str, name: str, role: str) -> None:
    """Create a user with email/password login."""
    try:
        normalized = canonicalize_address(email)
    except InvalidAddressError as exc:
        raise click.ClickException(str(exc)) from exc
    dom = normalized.rsplit("@", 1)[-1] if "@" in normalized else ""
    if dom not in get_settings().all_supported_domains():
        raise click.ClickException(f"Domain '{dom}' not in MAIL_GROUP_DOMAIN or MAIL_EXTRA_DOMAINS")
    with get_db_session() as db:
        if db.query(User).filter(User.email == normalized).first():
            raise click.ClickException(f"User already exists: {normalized}")
        user = User(
            id=generate_snowflake_id(),
            email=normalized,
            name=name.strip() or normalized.split("@")[0],
            hashed_password=get_password_hash(password),
            is_active=True,
            role=role,
        )
        db.add(user)
        try:
            db.flush()
            sync_mailbox_for_user_primary(db, user)
            db.commit()
        except (AddressConflictError, InvalidAddressError) as exc:
            db.rollback()
            raise click.ClickException(str(exc)) from exc
    click.echo(f"Created user {normalized} (role={role})")


@users.command("set-role")
@click.option("--email", required=True, help="User email")
@click.option("--role", required=True, type=click.Choice(_VALID_ROLES), help="New role")
def set_role(email: str, role: str) -> None:
    """Change a user's system role (admin/user)."""
    try:
        normalized = canonicalize_address(email)
    except InvalidAddressError as exc:
        raise click.ClickException(str(exc)) from exc
    with get_db_session() as db:
        user = db.query(User).filter(User.email == normalized).first()
        if not user:
            raise click.ClickException(f"User not found: {normalized}")
        user.role = role
        db.commit()
    click.echo(f"Updated {normalized} → role={role}")


@users.command("list")
def list_users() -> None:
    """List all users."""
    with get_db_session() as db:
        rows = db.query(User).order_by(User.created_at.asc()).all()
    if not rows:
        click.echo("No users found.")
        return
    click.echo(f"{'EMAIL':<40} {'NAME':<20} {'ROLE':<8} {'ACTIVE'}")
    click.echo("-" * 80)
    for u in rows:
        click.echo(f"{u.email:<40} {u.name:<20} {u.role:<8} {'yes' if u.is_active else 'no'}")
