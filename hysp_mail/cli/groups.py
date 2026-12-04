"""CLI commands for managing mail groups."""

import click
from fastapi import HTTPException

from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db_session
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_MANAGER,
    GROUP_ROLE_MEMBER,
    GROUP_ROLE_OWNER,
    GROUP_ROLE_VIEWER,
    MailGroup,
    MailGroupAlias,
    MailGroupMember,
)
from hysp_mail.database.models.managed_mail import OWNER_GROUP_ALIAS, OWNER_GROUP_PRIMARY
from hysp_mail.database.models.user import USER_ROLE_ADMIN, User
from hysp_mail.features.accounts.address_registry import AddressConflictError, claim_legacy_address, release_legacy_address
from hysp_mail.features.aliases.validation import validate_new_group_alias_email
from hysp_mail.protocol.addressing import (
    InvalidAddressError,
    canonicalize_address,
    canonicalize_or_legacy_address,
    domain_of,
)
from hysp_mail.utils.snowflake import generate_snowflake_id

_VALID_MEMBER_ROLES = (GROUP_ROLE_OWNER, GROUP_ROLE_MANAGER, GROUP_ROLE_MEMBER, GROUP_ROLE_VIEWER)


def _canonical_email(address: str) -> str:
    """Validate and canonicalize a full account address."""
    try:
        return canonicalize_address(address)
    except InvalidAddressError as exc:
        raise click.ClickException(str(exc)) from exc


def _resolve_group_email(address: str, default_domain: str) -> str:
    """Ensure address is a canonical full email; append default_domain if needed."""
    candidate = address if "@" in address else f"{address}@{default_domain}"
    return _canonical_email(candidate)


@click.group("groups")
def groups() -> None:
    """Manage mail groups."""


@groups.command("create")
@click.option("--email", required=True, help="Group address (e.g. dev-group or dev-group@bizs.dev)")
@click.option("--name", required=True, help="Display name (e.g. 'Dev Team')")
@click.option("--owner", required=True, help="Owner's email (must be an admin user)")
@click.option("--description", default="", help="Optional description")
def create_group(email: str, name: str, owner: str, description: str) -> None:
    """Create a new mail group (requires admin owner)."""
    owner_email = _canonical_email(owner)

    with get_db_session() as db:
        owner_user = db.query(User).filter(User.email == owner_email, User.is_active.is_(True)).first()
        if not owner_user:
            raise click.ClickException(f"User not found or inactive: {owner_email}")
        if owner_user.role != USER_ROLE_ADMIN:
            raise click.ClickException(f"User {owner_email} is not an admin")

        owner_domain = domain_of(owner_user.email)
        if not owner_domain:
            raise click.ClickException(f"Invalid owner email domain: {owner_email}")
        group_email = _resolve_group_email(email, owner_domain)
        if domain_of(group_email) != owner_domain:
            raise click.ClickException(
                f"Group address must use the owner's domain (@{owner_domain})",
            )

        if db.query(MailGroup).filter(MailGroup.email == group_email).first():
            raise click.ClickException(f"Group already exists: {group_email}")

        group = MailGroup(
            id=generate_snowflake_id(),
            email=group_email,
            name=name.strip(),
            description=description.strip() or None,
            owner_id=owner_user.id,
            is_active=True,
        )
        db.add(group)
        try:
            db.flush()
            claim_legacy_address(
                db,
                address=group_email,
                owner_kind=OWNER_GROUP_PRIMARY,
                owner_ref=group.id,
                source_ref=group.id,
            )
            member = MailGroupMember(
                id=generate_snowflake_id(),
                group_id=group.id,
                user_id=owner_user.id,
                role=GROUP_ROLE_OWNER,
            )
            db.add(member)
            db.commit()
        except AddressConflictError as exc:
            db.rollback()
            raise click.ClickException(str(exc)) from exc

    click.echo(f"Created group {group_email} (owner={owner_email})")


@groups.command("list")
def list_groups() -> None:
    """List all mail groups."""
    with get_db_session() as db:
        rows = db.query(MailGroup).order_by(MailGroup.created_at.asc()).all()
    if not rows:
        click.echo("No groups found.")
        return
    click.echo(f"{'EMAIL':<40} {'NAME':<20} {'ACTIVE'}")
    click.echo("-" * 65)
    for g in rows:
        click.echo(f"{g.email:<40} {g.name:<20} {'yes' if g.is_active else 'no'}")


@groups.command("members")
@click.option("--group", required=True, help="Group address")
def list_members(group: str) -> None:
    """List members of a group."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        rows = (
            db.query(MailGroupMember, User)
            .join(User, User.id == MailGroupMember.user_id)
            .filter(MailGroupMember.group_id == grp.id)
            .order_by(MailGroupMember.created_at.asc())
            .all()
        )
    if not rows:
        click.echo("No members.")
        return
    click.echo(f"{'EMAIL':<40} {'ROLE'}")
    click.echo("-" * 52)
    for m, u in rows:
        click.echo(f"{u.email:<40} {m.role}")


@groups.command("add-member")
@click.option("--group", required=True, help="Group address")
@click.option("--email", required=True, help="User email to add")
@click.option("--role", default=GROUP_ROLE_MEMBER, type=click.Choice(_VALID_MEMBER_ROLES), help="Member role")
def add_member(group: str, email: str, role: str) -> None:
    """Add a user to a group."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    user_email = _canonical_email(email)

    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        user = db.query(User).filter(User.email == user_email, User.is_active.is_(True)).first()
        if not user:
            raise click.ClickException(f"User not found or inactive: {user_email}")
        if domain_of(user.email) != domain_of(grp.email):
            raise click.ClickException(
                f"Member must use the same domain as the group (@{domain_of(grp.email)})",
            )
        existing = db.query(MailGroupMember).filter(MailGroupMember.group_id == grp.id, MailGroupMember.user_id == user.id).first()
        if existing:
            raise click.ClickException(f"{user_email} is already a member of {group_email} (role={existing.role})")
        member = MailGroupMember(
            id=generate_snowflake_id(),
            group_id=grp.id,
            user_id=user.id,
            role=role,
        )
        db.add(member)
        db.commit()
    click.echo(f"Added {user_email} to {group_email} (role={role})")


@groups.command("remove-member")
@click.option("--group", required=True, help="Group address")
@click.option("--email", required=True, help="User email to remove")
def remove_member(group: str, email: str) -> None:
    """Remove a user from a group (cannot remove the owner)."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    user_email = _canonical_email(email)

    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        user = db.query(User).filter(User.email == user_email).first()
        if not user:
            raise click.ClickException(f"User not found: {user_email}")
        member = db.query(MailGroupMember).filter(MailGroupMember.group_id == grp.id, MailGroupMember.user_id == user.id).first()
        if not member:
            raise click.ClickException(f"{user_email} is not a member of {group_email}")
        if member.role == GROUP_ROLE_OWNER:
            raise click.ClickException("Cannot remove the group owner. Transfer ownership first.")
        db.delete(member)
        db.commit()
    click.echo(f"Removed {user_email} from {group_email}")


@groups.command("set-member-role")
@click.option("--group", required=True, help="Group address")
@click.option("--email", required=True, help="User email")
@click.option("--role", required=True, type=click.Choice(_VALID_MEMBER_ROLES), help="New role")
def set_member_role(group: str, email: str, role: str) -> None:
    """Change a member's role within a group."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    user_email = _canonical_email(email)

    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        user = db.query(User).filter(User.email == user_email).first()
        if not user:
            raise click.ClickException(f"User not found: {user_email}")
        member = db.query(MailGroupMember).filter(MailGroupMember.group_id == grp.id, MailGroupMember.user_id == user.id).first()
        if not member:
            raise click.ClickException(f"{user_email} is not a member of {group_email}")
        if member.role == GROUP_ROLE_OWNER and role != GROUP_ROLE_OWNER:
            raise click.ClickException("Cannot demote the owner. Transfer ownership instead.")
        member.role = role
        db.commit()
    click.echo(f"Updated {user_email} in {group_email} → role={role}")


@groups.command("deactivate")
@click.option("--group", required=True, help="Group address")
def deactivate_group(group: str) -> None:
    """Deactivate a group (stops receiving new mail)."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        if not grp.is_active:
            click.echo(f"Group {group_email} is already inactive.")
            return
        grp.is_active = False
        db.commit()
    click.echo(f"Deactivated group {group_email}")


@groups.group("alias")
def alias_cmd() -> None:
    """Manage group email aliases."""


@alias_cmd.command("list")
@click.option("--group", required=True, help="Group address")
def alias_list(group: str) -> None:
    """List aliases for a mail group."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        rows = db.query(MailGroupAlias).filter(MailGroupAlias.group_id == grp.id).order_by(MailGroupAlias.created_at.asc()).all()
    if not rows:
        click.echo("No aliases.")
        return
    for r in rows:
        click.echo(r.email)


@alias_cmd.command("add")
@click.option("--group", required=True, help="Group address")
@click.option("--email", required=True, help="Alias email address (full address on MAIL_GROUP_DOMAIN)")
def alias_add(group: str, email: str) -> None:
    """Add an alias to a mail group."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        try:
            addr = validate_new_group_alias_email(db, grp, email)
        except HTTPException as e:
            detail = e.detail
            msg = detail if isinstance(detail, str) else str(detail)
            raise click.ClickException(msg) from None
        row = MailGroupAlias(id=generate_snowflake_id(), group_id=grp.id, email=addr)
        try:
            claim_legacy_address(
                db,
                address=addr,
                owner_kind=OWNER_GROUP_ALIAS,
                owner_ref=grp.id,
                source_ref=row.id,
            )
            db.add(row)
            db.flush()
            db.commit()
        except AddressConflictError as exc:
            db.rollback()
            raise click.ClickException(str(exc)) from exc
    click.echo(f"Added alias {addr} to {group_email}")


@alias_cmd.command("remove")
@click.option("--group", required=True, help="Group address")
@click.option("--email", required=True, help="Alias email to remove")
def alias_remove(group: str, email: str) -> None:
    """Remove an alias from a mail group."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    addr = canonicalize_or_legacy_address(email)
    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        row = db.query(MailGroupAlias).filter(MailGroupAlias.group_id == grp.id, MailGroupAlias.email == addr).first()
        if not row:
            raise click.ClickException(f"Alias not found: {addr}")
        try:
            release_legacy_address(
                db,
                address=row.email,
                owner_kind=OWNER_GROUP_ALIAS,
                owner_ref=grp.id,
                source_ref=row.id,
            )
            db.delete(row)
            db.commit()
        except AddressConflictError as exc:
            db.rollback()
            raise click.ClickException(str(exc)) from exc
    click.echo(f"Removed alias {addr} from {group_email}")


@groups.command("activate")
@click.option("--group", required=True, help="Group address")
def activate_group(group: str) -> None:
    """Reactivate an inactive group."""
    group_email = _resolve_group_email(group, get_settings().MAIL_GROUP_DOMAIN)
    with get_db_session() as db:
        grp = db.query(MailGroup).filter(MailGroup.email == group_email).first()
        if not grp:
            raise click.ClickException(f"Group not found: {group_email}")
        if grp.is_active:
            click.echo(f"Group {group_email} is already active.")
            return
        grp.is_active = True
        db.commit()
    click.echo(f"Activated group {group_email}")
