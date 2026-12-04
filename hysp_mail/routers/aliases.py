"""User email aliases: list, create, update, delete."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from hysp_mail.auth.deps import get_current_user, get_effective_user
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.managed_mail import OWNER_USER_ALIAS
from hysp_mail.database.models.user import USER_ROLE_ADMIN, User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.address_registry import AddressConflictError, claim_legacy_address, release_legacy_address
from hysp_mail.features.accounts.mailbox import clear_mailbox_holder_if_unreferenced, get_or_create_mailbox_for_user
from hysp_mail.features.aliases.validation import validate_display_name, validate_new_alias_email
from hysp_mail.utils.snowflake import generate_snowflake_id

router = APIRouter(prefix="/api/v1/settings/aliases", tags=["aliases"])

_db_session = Depends(get_db)
_current_user = Depends(get_current_user)
_effective_user = Depends(get_effective_user)


class AliasOut(BaseModel):
    id: str
    email: str
    display_name: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class CreateAliasRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    display_name: str | None = Field(default=None, max_length=120)


class UpdateAliasRequest(BaseModel):
    """Set ``display_name`` to a string, or JSON ``null`` to clear (send as address only)."""

    display_name: str | None


def _alias_out(row: UserEmailAlias) -> AliasOut:
    return AliasOut(id=str(row.id), email=row.email, display_name=row.display_name, created_at=row.created_at)


def _require_admin(user: User) -> None:
    if user.role != USER_ROLE_ADMIN:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")


@router.get("", response_model=list[AliasOut])
def list_aliases(
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[AliasOut]:
    rows = db.query(UserEmailAlias).filter(UserEmailAlias.user_id == user.id).order_by(UserEmailAlias.created_at.asc()).all()
    return [_alias_out(r) for r in rows]


@router.post("", response_model=AliasOut)
def create_alias(
    body: CreateAliasRequest,
    db: Session = _db_session,
    user: User = _current_user,
) -> AliasOut:
    _require_admin(user)
    addr = validate_new_alias_email(db, user, body.email)
    row = UserEmailAlias(
        id=generate_snowflake_id(),
        user_id=user.id,
        email=addr,
        display_name=validate_display_name(body.display_name),
    )
    try:
        claim_legacy_address(
            db,
            address=addr,
            owner_kind=OWNER_USER_ALIAS,
            owner_ref=user.id,
            source_ref=row.id,
        )
        db.add(row)
        db.flush()
        get_or_create_mailbox_for_user(db, addr, user.id)
        db.commit()
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email address is already in use.") from exc
    db.refresh(row)
    return _alias_out(row)


@router.patch("/{alias_id}", response_model=AliasOut)
def update_alias(
    alias_id: str,
    body: UpdateAliasRequest,
    db: Session = _db_session,
    user: User = _current_user,
) -> AliasOut:
    _require_admin(user)
    try:
        aid = int(alias_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid alias id.") from None
    row = db.query(UserEmailAlias).filter(UserEmailAlias.id == aid, UserEmailAlias.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alias not found.")
    row.display_name = validate_display_name(body.display_name)
    db.commit()
    db.refresh(row)
    return _alias_out(row)


@router.delete("/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_alias(
    alias_id: str,
    db: Session = _db_session,
    user: User = _current_user,
) -> Response:
    _require_admin(user)
    try:
        aid = int(alias_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid alias id.") from None
    row = db.query(UserEmailAlias).filter(UserEmailAlias.id == aid, UserEmailAlias.user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alias not found.")
    addr = row.email
    try:
        release_legacy_address(
            db,
            address=addr,
            owner_kind=OWNER_USER_ALIAS,
            owner_ref=user.id,
            source_ref=row.id,
        )
        db.delete(row)
        db.flush()
        clear_mailbox_holder_if_unreferenced(db, addr)
        db.commit()
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Address ownership changed; alias was not deleted.",
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
