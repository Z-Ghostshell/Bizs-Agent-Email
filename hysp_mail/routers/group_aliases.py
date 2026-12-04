"""Group email aliases: list, create, update, delete (per mail group)."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from hysp_mail.auth.deps import get_effective_user
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.mail_group import MANAGE_ROLES, VIEWABLE_ROLES, MailGroupAlias
from hysp_mail.database.models.managed_mail import OWNER_GROUP_ALIAS
from hysp_mail.database.models.user import User
from hysp_mail.features.accounts.address_registry import AddressConflictError, claim_legacy_address, release_legacy_address
from hysp_mail.features.aliases.validation import validate_display_name, validate_new_group_alias_email
from hysp_mail.routers.groups import _get_group_or_404, _get_membership_or_403, _require_role
from hysp_mail.utils.snowflake import generate_snowflake_id

router = APIRouter(prefix="/api/v1/groups", tags=["group-aliases"])

_db_session = Depends(get_db)
_effective_user = Depends(get_effective_user)


class GroupAliasOut(BaseModel):
    id: str
    email: str
    display_name: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class CreateGroupAliasRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    display_name: str | None = Field(default=None, max_length=120)


class UpdateGroupAliasRequest(BaseModel):
    """Set ``display_name`` to a string, or JSON ``null`` to clear (send as address only)."""

    display_name: str | None


def group_alias_out(row: MailGroupAlias) -> GroupAliasOut:
    return GroupAliasOut(id=str(row.id), email=row.email, display_name=row.display_name, created_at=row.created_at)


@router.get("/{group_id}/aliases", response_model=list[GroupAliasOut])
def list_group_aliases(
    group_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[GroupAliasOut]:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, VIEWABLE_ROLES)
    rows = db.query(MailGroupAlias).filter(MailGroupAlias.group_id == group.id).order_by(MailGroupAlias.created_at.asc()).all()
    return [group_alias_out(r) for r in rows]


@router.post("/{group_id}/aliases", response_model=GroupAliasOut)
def create_group_alias(
    group_id: str,
    body: CreateGroupAliasRequest,
    db: Session = _db_session,
    user: User = _effective_user,
) -> GroupAliasOut:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, MANAGE_ROLES)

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
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email address is already in use.") from exc
    db.refresh(row)
    return group_alias_out(row)


@router.patch("/{group_id}/aliases/{alias_id}", response_model=GroupAliasOut)
def update_group_alias(
    group_id: str,
    alias_id: str,
    body: UpdateGroupAliasRequest,
    db: Session = _db_session,
    user: User = _effective_user,
) -> GroupAliasOut:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, MANAGE_ROLES)
    try:
        aid = int(alias_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid alias id.") from None
    row = db.query(MailGroupAlias).filter(MailGroupAlias.id == aid, MailGroupAlias.group_id == group.id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alias not found.")
    row.display_name = validate_display_name(body.display_name)
    db.commit()
    db.refresh(row)
    return group_alias_out(row)


@router.delete("/{group_id}/aliases/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group_alias(
    group_id: str,
    alias_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, MANAGE_ROLES)

    try:
        aid = int(alias_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid alias id.") from None

    row = db.query(MailGroupAlias).filter(MailGroupAlias.id == aid, MailGroupAlias.group_id == group.id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alias not found.")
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
