"""Mailbox provisioning API for bizs-app (claim, password, reset, aliases)."""

from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from hysp_mail.auth.api_key import create_user_api_key, rotate_user_api_keys
from hysp_mail.auth.login_tokens import mint_login_exchange_token
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.auth.provision import require_provision_api_key
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import OWNER_USER_ALIAS
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_api_key import SOURCE_PROVISION, UserApiKey
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.address_registry import AddressConflictError, claim_legacy_address
from hysp_mail.features.accounts.mailbox import (
    get_or_create_mailbox_for_user,
    sync_mailbox_for_user_primary,
    transfer_user_primary_address,
)
from hysp_mail.features.aliases.validation import validate_display_name, validate_new_alias_email
from hysp_mail.features.threads.visibility import legacy_message_filter, legacy_thread_filter
from hysp_mail.protocol.addressing import (
    InvalidAddressError,
    canonicalize_address,
)
from hysp_mail.utils.snowflake import generate_snowflake_id

router = APIRouter(prefix="/api/v1/ext/mailbox", tags=["ext-mailbox"])

_db = Depends(get_db)
_auth = Depends(require_provision_api_key)


class ClaimMailboxRequest(BaseModel):
    external_ref: str = Field(min_length=1)
    address: str = Field(min_length=1, max_length=320)
    display_name: str = ""


class ClaimMailboxResponse(BaseModel):
    api_key: str
    user_id: str
    address: str


class LoginTokenResponse(BaseModel):
    token: str


class PasswordResponse(BaseModel):
    password: str


class PatchAddressRequest(BaseModel):
    address: str = Field(min_length=1, max_length=320)


class AliasItem(BaseModel):
    address: str = Field(min_length=1, max_length=320)
    display_name: str = ""


class AliasesRequest(BaseModel):
    aliases: list[AliasItem] = Field(max_length=100)


class MailboxApiKeyOut(BaseModel):
    id: str
    name: str
    key_prefix: str
    scopes: list[str]
    is_active: bool
    created_at: str | None = None


class MailboxDetailsResponse(BaseModel):
    provisioned: bool
    address: str | None = None
    status: str | None = None
    password_set: bool = False
    api_keys: list[MailboxApiKeyOut] = []


def _get_user_by_ref(db: Session, external_ref: str) -> User | None:
    return db.query(User).filter(User.external_ref == external_ref).first()


def _canonical_account_address(raw: str) -> str:
    try:
        return canonicalize_address(raw)
    except InvalidAddressError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email address",
        ) from exc


@router.post("/claim", response_model=ClaimMailboxResponse)
def claim_mailbox(
    body: ClaimMailboxRequest,
    db: Session = _db,
    _: None = _auth,
) -> ClaimMailboxResponse:
    addr = _canonical_account_address(str(body.address))
    user = _get_user_by_ref(db, body.external_ref)
    try:
        if user is None:
            user = User(
                id=generate_snowflake_id(),
                email=addr,
                name=body.display_name or body.external_ref,
                external_ref=body.external_ref,
                hashed_password=None,
                is_active=True,
            )
            db.add(user)
            db.flush()
            sync_mailbox_for_user_primary(db, user)
            api_key = create_user_api_key(db, user.id)
        else:
            transfer_user_primary_address(db, user, addr)
            user.name = body.display_name or user.name
            user.is_active = True
            user.hashed_password = None
            api_key = rotate_user_api_keys(db, user.id)
        db.commit()
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email address is already in use") from exc
    return ClaimMailboxResponse(api_key=api_key, user_id=str(user.id), address=addr)


@router.get("/{external_ref}", response_model=MailboxDetailsResponse)
def get_mailbox(
    external_ref: str,
    db: Session = _db,
    _: None = _auth,
) -> MailboxDetailsResponse:
    user = _get_user_by_ref(db, external_ref)
    if user is None:
        return MailboxDetailsResponse(provisioned=False)

    keys = db.query(UserApiKey).filter(UserApiKey.user_id == user.id, UserApiKey.source == SOURCE_PROVISION).order_by(UserApiKey.created_at).all()
    return MailboxDetailsResponse(
        provisioned=True,
        address=user.email,
        status="active" if user.is_active else "disabled",
        password_set=user.hashed_password is not None,
        api_keys=[
            MailboxApiKeyOut(
                id=str(k.id),
                name=k.name,
                key_prefix=k.key_prefix,
                scopes=list(k.scopes or []),
                is_active=k.is_active,
                created_at=k.created_at.isoformat() if k.created_at else None,
            )
            for k in keys
        ],
    )


@router.post("/{external_ref}/login-token", response_model=LoginTokenResponse)
def mint_login_token(
    external_ref: str,
    db: Session = _db,
    _: None = _auth,
) -> LoginTokenResponse:
    user = _get_user_by_ref(db, external_ref)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mailbox not found")
    token = mint_login_exchange_token(db, user.id)
    db.commit()
    return LoginTokenResponse(token=token)


@router.post("/{external_ref}/password", response_model=PasswordResponse)
def assign_password(
    external_ref: str,
    db: Session = _db,
    _: None = _auth,
) -> PasswordResponse:
    user = _get_user_by_ref(db, external_ref)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mailbox not found")
    password = secrets.token_urlsafe(24)
    user.hashed_password = get_password_hash(password)
    db.commit()
    return PasswordResponse(password=password)


@router.post("/{external_ref}/reset", response_model=ClaimMailboxResponse)
def reset_mailbox(
    external_ref: str,
    db: Session = _db,
    _: None = _auth,
) -> ClaimMailboxResponse:
    user = _get_user_by_ref(db, external_ref)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mailbox not found")

    thread_ids = [r.id for r in db.query(EmailThread.id).filter(EmailThread.user_id == user.id, *legacy_thread_filter()).all()]
    if thread_ids:
        db.query(MailMessage).filter(MailMessage.thread_id.in_(thread_ids), *legacy_message_filter()).delete(synchronize_session=False)
        db.query(EmailThread).filter(EmailThread.user_id == user.id, *legacy_thread_filter()).delete(synchronize_session=False)

    user.hashed_password = None
    api_key = rotate_user_api_keys(db, user.id)
    db.commit()
    return ClaimMailboxResponse(api_key=api_key, user_id=str(user.id), address=user.email)


@router.patch("/{external_ref}")
def patch_address(
    external_ref: str,
    body: PatchAddressRequest,
    db: Session = _db,
    _: None = _auth,
) -> dict[str, str]:
    user = _get_user_by_ref(db, external_ref)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mailbox not found")
    addr = _canonical_account_address(str(body.address))
    try:
        transfer_user_primary_address(db, user, addr)
        db.commit()
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email address is already in use") from exc
    return {"address": addr}


@router.post("/{external_ref}/aliases")
def upsert_aliases(
    external_ref: str,
    body: AliasesRequest,
    db: Session = _db,
    _: None = _auth,
) -> dict[str, list[str]]:
    user = _get_user_by_ref(db, external_ref)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mailbox not found")

    created: list[str] = []
    try:
        for item in body.aliases:
            addr = _canonical_account_address(str(item.address))
            display_name = validate_display_name(item.display_name)
            existing = db.query(UserEmailAlias).filter(UserEmailAlias.email == addr).first()
            if existing and existing.user_id != user.id:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Alias in use: {addr}")
            if existing is None:
                addr = validate_new_alias_email(db, user, addr)
                row = UserEmailAlias(
                    id=generate_snowflake_id(),
                    user_id=user.id,
                    email=addr,
                    display_name=display_name,
                )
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
                created.append(addr)
            elif display_name is not None and existing.display_name != display_name:
                existing.display_name = display_name
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except AddressConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An alias address is already in use") from exc
    return {"created": created}
