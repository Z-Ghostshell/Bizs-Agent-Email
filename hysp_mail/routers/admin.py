"""Admin router: system-level operations (backfill, user management, group management)."""

from __future__ import annotations

import hmac
import json
import logging
import time
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from hysp_mail.auth.deps import get_current_user, reject_impersonation_header
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import GROUP_ROLE_OWNER, MailGroup, MailGroupAlias, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.managed_mail import OWNER_GROUP_ALIAS, OWNER_GROUP_PRIMARY, OWNER_USER_ALIAS, OWNER_USER_PRIMARY
from hysp_mail.database.models.system_outbound_operation_log import (
    OPERATION_AUTO_FORWARD,
    OPERATION_VERIFICATION,
)
from hysp_mail.database.models.user import USER_ROLE_ADMIN, USER_ROLE_USER, User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.database.models.user_forward_settings import UserForwardSettings
from hysp_mail.features.accounts.address_registry import (
    AddressConflictError,
    claim_legacy_address,
    release_legacy_address,
)
from hysp_mail.features.accounts.mailbox import sync_mailbox_for_user_primary
from hysp_mail.features.aliases.validation import validate_display_name, validate_new_group_alias_email
from hysp_mail.features.maintenance.audit import (
    OPERATION_DELETED_MAIL_BLOB_PURGE,
    OPERATION_PERSONAL_MAIL_ORPHANS,
    OPERATION_R2_BACKFILL,
    get_admin_operation,
    list_admin_operations,
    record_admin_operation,
    sanitize_audit_result,
)
from hysp_mail.features.maintenance.jobs.blob_purge import run_blob_purge
from hysp_mail.features.maintenance.jobs.inbound_backfill import (
    backfill_result_for_api,
    list_backfill_targets,
    mailbox_addresses_for_group,
    mailbox_addresses_for_user,
    run_backfill,
)
from hysp_mail.features.maintenance.jobs.orphans import prune_orphan_personal_threads
from hysp_mail.features.maintenance.system_log import list_system_outbound_logs
from hysp_mail.protocol.addressing import InvalidAddressError, canonicalize_address, domain_of
from hysp_mail.routers.delegations import _delegation_out, add_delegation_for_grantor
from hysp_mail.routers.group_aliases import CreateGroupAliasRequest, GroupAliasOut, UpdateGroupAliasRequest, group_alias_out
from hysp_mail.routers.groups import (
    MemberAdd,
    MemberOut,
    MemberUpdate,
    _get_group_or_404,
    add_group_member_impl,
    list_group_members_impl,
    remove_group_member_impl,
    update_group_member_impl,
)
from hysp_mail.schemas.delegations import DelegationOut
from hysp_mail.utils.snowflake import generate_snowflake_id

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(reject_impersonation_header)],
)

_db_session = Depends(get_db)
_current_user = Depends(get_current_user)
_security = HTTPBearer(auto_error=False)


def _require_admin(user: User) -> None:
    if user.role != USER_ROLE_ADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")


def _dt_param(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.isoformat()


def _commit_audit(
    db: Session,
    *,
    actor: User,
    operation: str,
    request_params: dict,
    result: dict | None,
    success: bool,
    error_detail: str | None,
    duration_ms: int,
) -> None:
    try:
        record_admin_operation(
            db,
            actor=actor,
            operation=operation,
            request_params=request_params,
            result=result,
            success=success,
            error_detail=error_detail,
            duration_ms=duration_ms,
        )
        db.commit()
    except Exception:
        logger.exception("Failed to write admin operation audit for %s", operation)
        db.rollback()


def _require_admin_or_api_key(
    db: Session = Depends(get_db),  # noqa: B008
    creds: HTTPAuthorizationCredentials | None = Depends(_security),  # noqa: B008
    x_api_key: str | None = Header(default=None),
) -> None:
    """Allow access via static ADMIN_API_KEY header or a valid admin JWT."""
    settings = get_settings()

    # Path 1: static API key (for machine-to-machine calls, e.g. sync scripts)
    if x_api_key is not None and settings.ADMIN_API_KEY:
        if hmac.compare_digest(x_api_key, settings.ADMIN_API_KEY):
            return
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")

    # Path 2: JWT bearer token with admin role
    try:
        user = get_current_user(creds, db)
    except HTTPException:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    _require_admin(user)


class AdminUserOut(BaseModel):
    id: str
    email: str
    name: str
    role: str
    is_active: bool
    created_at: datetime
    i_am_delegate: bool = False

    model_config = {"from_attributes": True}


class CreateUserRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)
    name: str = ""
    role: str = USER_ROLE_USER


class UpdateUserRequest(BaseModel):
    role: str | None = None
    is_active: bool | None = None


_VALID_ROLES = {USER_ROLE_USER, USER_ROLE_ADMIN}


@router.get("/users", response_model=list[AdminUserOut])
def list_users(
    db: Session = _db_session,
    current_user: User = _current_user,
) -> list[AdminUserOut]:
    """List all users. Requires admin role."""
    _require_admin(current_user)
    rows = db.query(User).order_by(User.created_at.asc()).all()
    delegated_grantor_ids = {
        gid for (gid,) in db.query(AccountDelegation.grantor_user_id).filter(AccountDelegation.delegate_user_id == current_user.id).all()
    }
    return [
        AdminUserOut(
            id=str(u.id),
            email=u.email,
            name=u.name,
            role=u.role,
            is_active=u.is_active,
            created_at=u.created_at,
            i_am_delegate=u.id in delegated_grantor_ids,
        )
        for u in rows
    ]


@router.post("/users", response_model=AdminUserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    body: CreateUserRequest,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> AdminUserOut:
    """Create a new user. Requires admin role."""
    _require_admin(current_user)

    if body.role not in _VALID_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(_VALID_ROLES)}")

    try:
        normalized = canonicalize_address(str(body.email))
    except InvalidAddressError as exc:
        raise HTTPException(status_code=400, detail="Invalid email address") from exc
    dom = normalized.rsplit("@", 1)[-1] if "@" in normalized else ""
    if dom not in get_settings().all_supported_domains():
        raise HTTPException(
            status_code=400,
            detail=f"Domain '{dom}' not in MAIL_GROUP_DOMAIN or MAIL_EXTRA_DOMAINS",
        )
    if db.query(User).filter(User.email == normalized).first():
        raise HTTPException(status_code=409, detail=f"User already exists: {normalized}")

    user = User(
        id=generate_snowflake_id(),
        email=normalized,
        name=body.name.strip() or normalized.split("@")[0],
        hashed_password=get_password_hash(body.password),
        is_active=True,
        role=body.role,
    )
    db.add(user)
    try:
        db.flush()
        sync_mailbox_for_user_primary(db, user)
        db.commit()
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This email address is already in use.") from exc
    db.refresh(user)
    logger.info("Admin %s created user %s (role=%s)", current_user.email, user.email, user.role)
    return AdminUserOut(
        id=str(user.id),
        email=user.email,
        name=user.name,
        role=user.role,
        is_active=user.is_active,
        created_at=user.created_at,
    )


@router.patch("/users/{user_id}", response_model=AdminUserOut)
def update_user(
    user_id: str,
    body: UpdateUserRequest,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> AdminUserOut:
    """Update a user's role or active status. Requires admin role.
    An admin cannot change their own role.
    """
    _require_admin(current_user)

    try:
        uid = int(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user id") from None

    target = db.query(User).filter(User.id == uid).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if body.role is not None:
        if body.role not in _VALID_ROLES:
            raise HTTPException(status_code=400, detail=f"Invalid role. Must be one of: {', '.join(_VALID_ROLES)}")
        if target.id == current_user.id:
            raise HTTPException(status_code=403, detail="Cannot change your own role")
        target.role = body.role

    if body.is_active is not None:
        if target.id == current_user.id and not body.is_active:
            raise HTTPException(status_code=403, detail="Cannot deactivate your own account")
        target.is_active = body.is_active

    db.commit()
    db.refresh(target)
    logger.info("Admin %s updated user %s: role=%s is_active=%s", current_user.email, target.email, target.role, target.is_active)
    return AdminUserOut(
        id=str(target.id),
        email=target.email,
        name=target.name,
        role=target.role,
        is_active=target.is_active,
        created_at=target.created_at,
    )


@router.post(
    "/users/{user_id}/delegate-self",
    response_model=DelegationOut,
    status_code=status.HTTP_201_CREATED,
)
def admin_delegate_self(
    user_id: str,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> DelegationOut:
    """Add the calling admin as a delegate of a non-admin user mailbox.

    Creates the same ``account_delegations`` row a grantor would create in Settings,
    so the admin can impersonate that user. Only ``role=user`` targets are allowed
    (not other admins, not self).
    """
    _require_admin(current_user)

    try:
        uid = int(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user id") from None

    target = db.query(User).filter(User.id == uid).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if target.id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot become delegate of yourself")
    if target.role != USER_ROLE_USER:
        raise HTTPException(
            status_code=400,
            detail="Can only become delegate of users with the user role (not admins)",
        )
    if not target.is_active:
        raise HTTPException(status_code=400, detail="Target user is inactive")

    row = add_delegation_for_grantor(db, grantor=target, delegate=current_user)
    logger.info(
        "Admin %s became delegate of user %s (delegation_id=%s)",
        current_user.email,
        target.email,
        row.id,
    )
    return _delegation_out(row, current_user)


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: str,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> Response:
    """Hard-delete a user. Requires admin role.

    Refuses if the user owns any mail groups (transfer or delete groups first).
    Nullifies the user's references in threads and messages before removal.
    """
    _require_admin(current_user)

    try:
        uid = int(user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user id") from None

    if uid == current_user.id:
        raise HTTPException(status_code=403, detail="Cannot delete your own account")

    target = db.query(User).filter(User.id == uid).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    owned_rows = db.query(MailGroup.name, MailGroup.email).filter(MailGroup.owner_id == uid).order_by(MailGroup.email.asc()).all()
    if owned_rows:
        max_in_message = 12
        parts = [f'"{name}" ({email})' for name, email in owned_rows[:max_in_message]]
        remainder = len(owned_rows) - max_in_message
        list_str = ", ".join(parts)
        if remainder > 0:
            list_str = f"{list_str} …and {remainder} more"
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot delete this user: they are the owner of {len(owned_rows)} mail group(s): {list_str}. "
                "Delete those groups in Group management first, then try again."
            ),
        )

    aliases = db.query(UserEmailAlias).filter(UserEmailAlias.user_id == uid).all()
    try:
        release_legacy_address(
            db,
            address=target.email,
            owner_kind=OWNER_USER_PRIMARY,
            owner_ref=target.id,
            source_ref=target.id,
        )
        for alias in aliases:
            release_legacy_address(
                db,
                address=alias.email,
                owner_kind=OWNER_USER_ALIAS,
                owner_ref=target.id,
                source_ref=alias.id,
            )
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Address ownership changed; user was not deleted.",
        ) from exc

    # Nullify / remove FK references so hard-delete does not violate constraints
    db.query(Mailbox).filter(Mailbox.current_user_id == uid).update({"current_user_id": None})
    db.query(UserEmailAlias).filter(UserEmailAlias.user_id == uid).delete()
    db.query(UserForwardSettings).filter(UserForwardSettings.user_id == uid).delete()
    db.query(EmailThread).filter(EmailThread.user_id == uid).update({"user_id": None})
    db.query(MailMessage).filter(MailMessage.user_id == uid).update({"user_id": None})
    db.query(MailMessage).filter(MailMessage.sender_user_id == uid).update({"sender_user_id": None})
    db.query(MailGroupMember).filter(MailGroupMember.user_id == uid).delete()

    db.delete(target)
    db.commit()
    logger.info("Admin %s deleted user %s", current_user.email, target.email)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Admin: group management (global — no membership check)
# ---------------------------------------------------------------------------


class AdminGroupOut(BaseModel):
    id: str
    email: str
    name: str
    description: str | None
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class AdminGroupCreate(BaseModel):
    email: str = Field(description="Local-part or full address, e.g. 'support' or 'support@bizs.dev'")
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class AdminGroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    is_active: bool | None = None


def _resolve_group_email(address: str, default_domain: str) -> str:
    candidate = address if "@" in address else f"{address}@{default_domain}"
    try:
        return canonicalize_address(candidate)
    except InvalidAddressError as exc:
        raise HTTPException(status_code=400, detail="Invalid group email address") from exc


@router.get("/groups", response_model=list[AdminGroupOut])
def list_admin_groups(
    db: Session = _db_session,
    current_user: User = _current_user,
) -> list[AdminGroupOut]:
    """List all mail groups. Requires admin role."""
    _require_admin(current_user)
    rows = db.query(MailGroup).order_by(MailGroup.created_at.asc()).all()
    return [
        AdminGroupOut(
            id=str(g.id),
            email=g.email,
            name=g.name,
            description=g.description,
            is_active=g.is_active,
            created_at=g.created_at,
        )
        for g in rows
    ]


@router.post("/groups", response_model=AdminGroupOut, status_code=status.HTTP_201_CREATED)
def create_admin_group(
    body: AdminGroupCreate,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> AdminGroupOut:
    """Create a mail group. Admin becomes the initial owner. Requires admin role."""
    _require_admin(current_user)

    admin_domain = domain_of(current_user.email)
    if not admin_domain:
        raise HTTPException(status_code=400, detail="Invalid admin email domain")
    group_email = _resolve_group_email(body.email, admin_domain)
    domain = domain_of(group_email)
    if domain != admin_domain:
        raise HTTPException(
            status_code=400,
            detail=f"Group address must use your account domain (@{admin_domain})",
        )

    if db.query(MailGroup).filter(MailGroup.email == group_email).first():
        raise HTTPException(status_code=409, detail=f"Group already exists: {group_email}")

    group = MailGroup(
        id=generate_snowflake_id(),
        email=group_email,
        name=body.name.strip(),
        description=body.description,
        owner_id=current_user.id,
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
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This email address is already in use.") from exc

    member = MailGroupMember(
        id=generate_snowflake_id(),
        group_id=group.id,
        user_id=current_user.id,
        role=GROUP_ROLE_OWNER,
    )
    db.add(member)
    db.commit()
    db.refresh(group)
    logger.info("Admin %s created group %s", current_user.email, group.email)
    return AdminGroupOut(
        id=str(group.id),
        email=group.email,
        name=group.name,
        description=group.description,
        is_active=group.is_active,
        created_at=group.created_at,
    )


@router.patch("/groups/{group_id}", response_model=AdminGroupOut)
def update_admin_group(
    group_id: str,
    body: AdminGroupUpdate,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> AdminGroupOut:
    """Update a group's name, description, or active status. Requires admin role."""
    _require_admin(current_user)

    try:
        gid = int(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group id") from None

    group = db.query(MailGroup).filter(MailGroup.id == gid).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    if body.name is not None:
        group.name = body.name.strip()
    if body.description is not None:
        group.description = body.description or None
    if body.is_active is not None:
        group.is_active = body.is_active

    db.commit()
    db.refresh(group)
    logger.info("Admin %s updated group %s: is_active=%s", current_user.email, group.email, group.is_active)
    return AdminGroupOut(
        id=str(group.id),
        email=group.email,
        name=group.name,
        description=group.description,
        is_active=group.is_active,
        created_at=group.created_at,
    )


@router.delete("/groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_admin_group(
    group_id: str,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> Response:
    """Hard-delete a mail group. Nullifies thread/message references before removal. Requires admin role."""
    _require_admin(current_user)

    try:
        gid = int(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group id") from None

    group = db.query(MailGroup).filter(MailGroup.id == gid).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")

    aliases = db.query(MailGroupAlias).filter(MailGroupAlias.group_id == gid).all()
    try:
        release_legacy_address(
            db,
            address=group.email,
            owner_kind=OWNER_GROUP_PRIMARY,
            owner_ref=group.id,
            source_ref=group.id,
        )
        for alias in aliases:
            release_legacy_address(
                db,
                address=alias.email,
                owner_kind=OWNER_GROUP_ALIAS,
                owner_ref=group.id,
                source_ref=alias.id,
            )
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Address ownership changed; group was not deleted.",
        ) from exc

    # Nullify FK references in threads and messages so hard-delete does not violate constraints
    db.query(EmailThread).filter(EmailThread.group_id == gid).update({"group_id": None})
    db.query(MailMessage).filter(MailMessage.group_id == gid).update({"group_id": None})
    db.query(MailGroupMember).filter(MailGroupMember.group_id == gid).delete()

    db.delete(group)
    db.commit()
    logger.info("Admin %s deleted group %s", current_user.email, group.email)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/groups/{group_id}/aliases", response_model=list[GroupAliasOut])
def admin_list_group_aliases(
    group_id: str,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> list[GroupAliasOut]:
    """List aliases for any mail group. Requires admin role."""
    _require_admin(current_user)
    try:
        gid = int(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group id") from None
    group = db.query(MailGroup).filter(MailGroup.id == gid).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    rows = db.query(MailGroupAlias).filter(MailGroupAlias.group_id == group.id).order_by(MailGroupAlias.created_at.asc()).all()
    return [group_alias_out(r) for r in rows]


@router.post("/groups/{group_id}/aliases", response_model=GroupAliasOut)
def admin_create_group_alias(
    group_id: str,
    body: CreateGroupAliasRequest,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> GroupAliasOut:
    """Add a group email alias. Requires admin role."""
    _require_admin(current_user)
    try:
        gid = int(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group id") from None
    group = db.query(MailGroup).filter(MailGroup.id == gid).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    addr = validate_new_group_alias_email(db, group, body.email)
    row = MailGroupAlias(
        id=generate_snowflake_id(),
        group_id=group.id,
        email=addr,
        display_name=validate_display_name(body.display_name),
    )
    try:
        claim_legacy_address(
            db,
            address=addr,
            owner_kind=OWNER_GROUP_ALIAS,
            owner_ref=group.id,
            source_ref=row.id,
        )
        db.add(row)
        db.flush()
        db.commit()
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="This email address is already in use.") from exc
    db.refresh(row)
    return group_alias_out(row)


@router.patch("/groups/{group_id}/aliases/{alias_id}", response_model=GroupAliasOut)
def admin_update_group_alias(
    group_id: str,
    alias_id: str,
    body: UpdateGroupAliasRequest,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> GroupAliasOut:
    """Update group alias display name. Requires admin role."""
    _require_admin(current_user)
    try:
        gid = int(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group id") from None
    group = db.query(MailGroup).filter(MailGroup.id == gid).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    try:
        aid = int(alias_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid alias id.") from None
    row = db.query(MailGroupAlias).filter(MailGroupAlias.id == aid, MailGroupAlias.group_id == group.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Alias not found.")
    row.display_name = validate_display_name(body.display_name)
    db.commit()
    db.refresh(row)
    return group_alias_out(row)


@router.delete("/groups/{group_id}/aliases/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_group_alias(
    group_id: str,
    alias_id: str,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> Response:
    """Remove a group email alias. Requires admin role."""
    _require_admin(current_user)
    try:
        gid = int(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group id") from None
    group = db.query(MailGroup).filter(MailGroup.id == gid).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    try:
        aid = int(alias_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid alias id.") from None
    row = db.query(MailGroupAlias).filter(MailGroupAlias.id == aid, MailGroupAlias.group_id == group.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Alias not found.")
    try:
        release_legacy_address(
            db,
            address=row.email,
            owner_kind=OWNER_GROUP_ALIAS,
            owner_ref=group.id,
            source_ref=row.id,
        )
        db.delete(row)
        db.commit()
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Address ownership changed; alias was not deleted.",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Admin: group members (site admin — no group membership required)
# ---------------------------------------------------------------------------


@router.get("/groups/{group_id}/members", response_model=list[MemberOut])
def admin_list_group_members(
    group_id: str,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> list[MemberOut]:
    """List members for any mail group. Requires admin role (not group membership)."""
    _require_admin(current_user)
    group = _get_group_or_404(db, group_id)
    return list_group_members_impl(db, group)


@router.post("/groups/{group_id}/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
def admin_add_group_member(
    group_id: str,
    body: MemberAdd,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> MemberOut:
    """Add a group member. Effective actor is owner for rank rules. Requires admin role."""
    _require_admin(current_user)
    group = _get_group_or_404(db, group_id)
    return add_group_member_impl(db, group, body, GROUP_ROLE_OWNER)


@router.patch("/groups/{group_id}/members/{target_user_id}", response_model=MemberOut)
def admin_update_group_member(
    group_id: str,
    target_user_id: str,
    body: MemberUpdate,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> MemberOut:
    """Update a member's role. Requires admin role."""
    _require_admin(current_user)
    group = _get_group_or_404(db, group_id)
    return update_group_member_impl(db, group, target_user_id, body, GROUP_ROLE_OWNER)


@router.delete("/groups/{group_id}/members/{target_user_id}", status_code=status.HTTP_204_NO_CONTENT)
def admin_remove_group_member(
    group_id: str,
    target_user_id: str,
    db: Session = _db_session,
    current_user: User = _current_user,
) -> Response:
    """Remove a member from a group. Requires admin role."""
    _require_admin(current_user)
    group = _get_group_or_404(db, group_id)
    remove_group_member_impl(db, group, target_user_id, GROUP_ROLE_OWNER)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class BackfillEmlEntryOut(BaseModel):
    object_key: str
    direction: str
    outcome: str
    stored_at_ms: int | None = None
    mail_message_id: str | None = None
    error: str | None = None


class BackfillResult(BaseModel):
    dry_run: bool = False
    scanned: int
    ingested: int
    skipped: int
    errors: int
    overwritten: int = 0
    inbound_scanned: int = 0
    outbound_scanned: int = 0
    inbound_ingested: int = 0
    outbound_ingested: int = 0
    eml_total: int = 0
    eml_entries_capped: bool = False
    sample: list[BackfillEmlEntryOut] = Field(default_factory=list)


class BackfillTargetUserOut(BaseModel):
    id: str
    email: str
    name: str | None
    is_active: bool
    domain: str
    mailbox_addresses: list[str]


class BackfillTargetGroupOut(BaseModel):
    id: str
    email: str
    name: str
    is_active: bool
    domain: str
    mailbox_addresses: list[str]


class BackfillTargetsOut(BaseModel):
    primary_domain: str
    supported_domains: list[str]
    users: list[BackfillTargetUserOut]
    groups: list[BackfillTargetGroupOut]


@router.get("/backfill/targets", response_model=BackfillTargetsOut)
def backfill_targets(
    db: Session = _db_session,
    user: User = _current_user,
) -> BackfillTargetsOut:
    """List users and groups eligible for scoped R2 backfill across all configured domains."""
    _require_admin(user)
    data = list_backfill_targets(db)
    return BackfillTargetsOut(**data)


@router.post("/backfill", response_model=BackfillResult)
def backfill_from_r2(
    db: Session = _db_session,
    user: User = _current_user,
    user_id: str | None = Query(None, description="Scope backfill to this user's mailboxes (primary + aliases)."),
    group_id: str | None = Query(None, description="Scope backfill to this group's mailboxes (primary + aliases)."),
    since: datetime | None = Query(None, description="Inclusive lower bound (UTC) for R2 key timestamp."),
    until: datetime | None = Query(None, description="Inclusive upper bound (UTC) for R2 key timestamp."),
    dry_run: bool = Query(False, description="When true, only return counts without ingesting."),
    overwrite: bool = Query(
        False,
        description="When true, delete existing DB rows for each R2 key and re-import from .eml.",
    ),
    direction: str = Query(
        "both",
        description="Which archives to sync: inbound, outbound, or both (default both).",
    ),
) -> BackfillResult:
    """Scan object storage and re-ingest .eml objects into the database.

    With no ``user_id`` or ``group_id``, scans the entire bucket (legacy behavior).
    Scoped backfill lists keys under the mailbox prefixes and optional time range.

    Sync includes inbound .eml and mailbox outbound archives under ``outbound/{domain}/{handle}/``.
    System outbound (``outbound/_system/``) is excluded.

    By default only keys not yet stored are imported. With ``overwrite=true``,
    existing rows for the same object key are removed first, then re-imported.

    Forwarding is intentionally disabled for backfilled messages.
    """
    _require_admin(user)
    if user_id is not None and group_id is not None:
        raise HTTPException(status_code=400, detail="Specify at most one of user_id or group_id")
    if since is not None and until is not None and since > until:
        raise HTTPException(status_code=400, detail="since must be before or equal to until")
    if direction not in ("inbound", "outbound", "both"):
        raise HTTPException(status_code=400, detail="direction must be inbound, outbound, or both")

    mailbox_emails: list[str] | None = None
    if user_id is not None:
        try:
            uid = int(user_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid user id") from None
        target = db.query(User).filter(User.id == uid).first()
        if not target:
            raise HTTPException(status_code=404, detail="User not found")
        if not target.is_active:
            raise HTTPException(status_code=400, detail="User is not active")
        mailbox_emails = mailbox_addresses_for_user(db, target)
    elif group_id is not None:
        try:
            gid = int(group_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid group id") from None
        group = db.query(MailGroup).filter(MailGroup.id == gid).first()
        if not group:
            raise HTTPException(status_code=404, detail="Group not found")
        if not group.is_active:
            raise HTTPException(status_code=400, detail="Group is not active")
        mailbox_emails = mailbox_addresses_for_group(db, group)

    audit_params = {
        "dry_run": dry_run,
        "user_id": user_id,
        "group_id": group_id,
        "since": _dt_param(since),
        "until": _dt_param(until),
        "overwrite": overwrite,
        "direction": direction,
    }
    started = time.monotonic()

    try:
        data = run_backfill(
            db,
            mailbox_emails=mailbox_emails,
            since=since,
            until=until,
            dry_run=dry_run,
            overwrite=overwrite,
            direction=direction,  # type: ignore[arg-type]
        )
    except RuntimeError as exc:
        _commit_audit(
            db,
            actor=user,
            operation=OPERATION_R2_BACKFILL,
            request_params=audit_params,
            result=None,
            success=False,
            error_detail=str(exc),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except Exception as exc:
        _commit_audit(
            db,
            actor=user,
            operation=OPERATION_R2_BACKFILL,
            request_params=audit_params,
            result=None,
            success=False,
            error_detail=str(exc),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        logger.exception("Failed to run backfill")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f"Backfill failed: {exc}") from exc

    _commit_audit(
        db,
        actor=user,
        operation=OPERATION_R2_BACKFILL,
        request_params=audit_params,
        result=data,
        success=True,
        error_detail=None,
        duration_ms=int((time.monotonic() - started) * 1000),
    )

    logger.info(
        "Backfill complete: dry_run=%s mailboxes=%s scanned=%d ingested=%d skipped=%d errors=%d overwritten=%d overwrite=%s",
        data.get("dry_run"),
        mailbox_emails or "(all)",
        data["scanned"],
        data["ingested"],
        data["skipped"],
        data["errors"],
        data.get("overwritten", 0),
        overwrite,
    )
    return BackfillResult.model_validate(backfill_result_for_api(data))


class PersonalMailOrphansOut(BaseModel):
    dry_run: bool
    would_delete_threads: int = 0
    would_delete_messages: int = 0
    deleted_threads: int = 0
    deleted_messages: int = 0
    sample_thread_ids: list[str] = Field(default_factory=list)


@router.post("/personal-mail-orphans", response_model=PersonalMailOrphansOut)
def personal_mail_orphans(
    db: Session = _db_session,
    user: User = _current_user,
    dry_run: bool = Query(
        True,
        description="When true, only return counts and sample thread ids without deleting.",
    ),
) -> PersonalMailOrphansOut:
    """Scan for personal threads with no valid mailbox claim; optionally delete rows (admin only).

    Orphan personal threads are non-group rows where ``mailbox_id`` is null, the mailbox row is
    missing, or the mailbox's ``normalized_address`` does not appear in ``users.email`` or
    ``user_email_aliases.email``. Deletes ``mail_messages`` first, then ``email_threads``.
    """
    _require_admin(user)
    audit_params = {"dry_run": dry_run}
    started = time.monotonic()
    try:
        data = prune_orphan_personal_threads(db, dry_run=dry_run)
    except Exception as exc:
        _commit_audit(
            db,
            actor=user,
            operation=OPERATION_PERSONAL_MAIL_ORPHANS,
            request_params=audit_params,
            result=None,
            success=False,
            error_detail=str(exc),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise
    _commit_audit(
        db,
        actor=user,
        operation=OPERATION_PERSONAL_MAIL_ORPHANS,
        request_params=audit_params,
        result=data,
        success=True,
        error_detail=None,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return PersonalMailOrphansOut(**data)


class BlobPurgeSampleOut(BaseModel):
    id: str
    occurred_at: str
    direction: str
    mailbox: str | None
    subject: str | None
    r2_object_key: str | None


class BlobPurgeResult(BaseModel):
    dry_run: bool
    matched: int
    with_blob: int
    without_blob: int
    skipped_live_reference: int = 0
    by_direction: dict[str, int] = Field(default_factory=dict)
    purged_keys: int = 0
    purged_rows: int = 0
    errors: int = 0
    sample: list[BlobPurgeSampleOut] = Field(default_factory=list)


@router.post("/deleted-mail/purge", response_model=BlobPurgeResult)
def purge_deleted_mail_blobs(
    db: Session = _db_session,
    user: User = _current_user,
    user_id: str | None = Query(None, description="Scope purge to this user's mailboxes."),
    group_id: str | None = Query(None, description="Scope purge to this group's mailboxes."),
    since: datetime | None = Query(None, description="Inclusive lower bound (UTC) on message occurred_at."),
    until: datetime | None = Query(None, description="Inclusive upper bound (UTC) on message occurred_at."),
    dry_run: bool = Query(True, description="When true, only return counts without deleting blobs."),
) -> BlobPurgeResult:
    """Delete object-storage blobs for tombstoned deleted mail messages (admin only)."""
    _require_admin(user)
    if user_id is not None and group_id is not None:
        raise HTTPException(status_code=400, detail="Specify at most one of user_id or group_id")
    if since is not None and until is not None and since > until:
        raise HTTPException(status_code=400, detail="since must be before or equal to until")

    mailbox_emails: list[str] | None = None
    scoped_user_id: int | None = None
    scoped_group_id: int | None = None
    if user_id is not None:
        try:
            scoped_user_id = int(user_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid user id") from None
        target = db.query(User).filter(User.id == scoped_user_id).first()
        if not target:
            raise HTTPException(status_code=404, detail="User not found")
        mailbox_emails = mailbox_addresses_for_user(db, target)
    elif group_id is not None:
        try:
            scoped_group_id = int(group_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid group id") from None
        group = db.query(MailGroup).filter(MailGroup.id == scoped_group_id).first()
        if not group:
            raise HTTPException(status_code=404, detail="Group not found")
        mailbox_emails = mailbox_addresses_for_group(db, group)

    audit_params = {
        "dry_run": dry_run,
        "user_id": user_id,
        "group_id": group_id,
        "since": _dt_param(since),
        "until": _dt_param(until),
        "overwrite": None,
    }
    started = time.monotonic()
    try:
        data = run_blob_purge(
            db,
            mailbox_addresses=mailbox_emails,
            user_id=scoped_user_id,
            group_id=scoped_group_id,
            since=since,
            until=until,
            dry_run=dry_run,
        )
    except Exception as exc:
        _commit_audit(
            db,
            actor=user,
            operation=OPERATION_DELETED_MAIL_BLOB_PURGE,
            request_params=audit_params,
            result=None,
            success=False,
            error_detail=str(exc),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    _commit_audit(
        db,
        actor=user,
        operation=OPERATION_DELETED_MAIL_BLOB_PURGE,
        request_params=audit_params,
        result=data,
        success=True,
        error_detail=None,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
    return BlobPurgeResult(**data)


class AdminOperationAuditOut(BaseModel):
    id: str
    created_at: datetime
    actor_user_id: str
    actor_email: str
    operation: str
    request_params: dict
    result: dict | None
    success: bool
    error_detail: str | None
    duration_ms: int | None


class AdminOperationAuditsOut(BaseModel):
    total: int
    items: list[AdminOperationAuditOut]


@router.get("/operation-audits", response_model=AdminOperationAuditsOut)
def list_operation_audits(
    db: Session = _db_session,
    user: User = _current_user,
    operation: str | None = Query(None, description="Filter by operation type."),
    since: datetime | None = Query(None, description="Inclusive lower bound on audit created_at."),
    until: datetime | None = Query(None, description="Inclusive upper bound on audit created_at."),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> AdminOperationAuditsOut:
    """List admin maintenance operation audit log entries."""
    _require_admin(user)
    if operation is not None and operation not in {
        OPERATION_R2_BACKFILL,
        OPERATION_PERSONAL_MAIL_ORPHANS,
        OPERATION_DELETED_MAIL_BLOB_PURGE,
    }:
        raise HTTPException(status_code=400, detail="Invalid operation filter")
    rows, total = list_admin_operations(
        db,
        operation=operation,
        since=since,
        until=until,
        limit=limit,
        offset=offset,
    )
    items = [
        AdminOperationAuditOut(
            id=str(r.id),
            created_at=r.created_at,
            actor_user_id=str(r.actor_user_id),
            actor_email=r.actor_email,
            operation=r.operation,
            request_params=r.request_params,
            result=sanitize_audit_result(r.operation, r.result),
            success=r.success,
            error_detail=r.error_detail,
            duration_ms=r.duration_ms,
        )
        for r in rows
    ]
    return AdminOperationAuditsOut(total=total, items=items)


@router.get("/operation-audits/{audit_id}/result/download")
def download_operation_audit_result(
    audit_id: str,
    db: Session = _db_session,
    user: User = _current_user,
) -> Response:
    """Download the full JSON result for an audit entry (includes all EML detail rows)."""
    _require_admin(user)
    try:
        aid = int(audit_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid audit id") from None

    row = get_admin_operation(db, aid)
    if row is None:
        raise HTTPException(status_code=404, detail="Audit entry not found")

    body = json.dumps(row.result, indent=2, default=str)
    return Response(
        content=body,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="audit-{aid}-result.json"'},
    )


class SystemOutboundOperationLogOut(BaseModel):
    id: str
    created_at: datetime
    operation: str
    trigger: str
    user_id: str | None
    user_email: str
    group_id: str | None
    group_email: str | None
    destination_email: str
    inbound_message_id: str | None
    subject: str | None
    send_success: bool
    storage_success: bool
    resend_id: str | None
    message_id: str | None
    r2_bucket: str | None
    r2_object_key: str | None
    error_detail: str | None


class SystemOutboundOperationLogsOut(BaseModel):
    total: int
    items: list[SystemOutboundOperationLogOut]


@router.get("/system-operation-logs", response_model=SystemOutboundOperationLogsOut)
def list_system_operation_logs(
    db: Session = _db_session,
    user: User = _current_user,
    operation: str | None = Query(None, description="Filter by operation: verification or auto_forward."),
    user_id: str | None = Query(None, description="Filter by mailbox user id."),
    group_id: str | None = Query(None, description="Filter by group id."),
    since: datetime | None = Query(None, description="Inclusive lower bound on log created_at."),
    until: datetime | None = Query(None, description="Inclusive upper bound on log created_at."),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> SystemOutboundOperationLogsOut:
    """List system outbound operation logs (verification and auto-forward)."""
    _require_admin(user)
    if operation is not None and operation not in {OPERATION_VERIFICATION, OPERATION_AUTO_FORWARD}:
        raise HTTPException(status_code=400, detail="Invalid operation filter")
    uid: int | None = None
    gid: int | None = None
    if user_id is not None:
        try:
            uid = int(user_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid user_id") from None
    if group_id is not None:
        try:
            gid = int(group_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid group_id") from None
    rows, total = list_system_outbound_logs(
        db,
        operation=operation,
        user_id=uid,
        group_id=gid,
        since=since,
        until=until,
        limit=limit,
        offset=offset,
    )
    items = [
        SystemOutboundOperationLogOut(
            id=str(r.id),
            created_at=r.created_at,
            operation=r.operation,
            trigger=r.trigger,
            user_id=str(r.user_id) if r.user_id is not None else None,
            user_email=r.user_email,
            group_id=str(r.group_id) if r.group_id is not None else None,
            group_email=r.group_email,
            destination_email=r.destination_email,
            inbound_message_id=str(r.inbound_message_id) if r.inbound_message_id is not None else None,
            subject=r.subject,
            send_success=r.send_success,
            storage_success=r.storage_success,
            resend_id=r.resend_id,
            message_id=r.message_id,
            r2_bucket=r.r2_bucket,
            r2_object_key=r.r2_object_key,
            error_detail=r.error_detail,
        )
        for r in rows
    ]
    return SystemOutboundOperationLogsOut(total=total, items=items)
