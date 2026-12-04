"""Account delegation: grant/revoke delegates; list impersonation targets."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session
from starlette.responses import Response

from hysp_mail.auth.deps import get_current_user
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.user import User
from hysp_mail.features.threads.read_state import unread_counts_for_user_ids
from hysp_mail.protocol.addressing import InvalidAddressError, canonicalize_address
from hysp_mail.schemas.delegations import CreateDelegationRequest, DelegationOut, ImpersonationTargetOut
from hysp_mail.utils.snowflake import generate_snowflake_id

MAX_DELEGATES_PER_GRANTOR = 10

router = APIRouter(tags=["delegations"])

_db_session = Depends(get_db)
_current_user = Depends(get_current_user)


def _delegation_out(row: AccountDelegation, delegate: User) -> DelegationOut:
    return DelegationOut(
        id=str(row.id),
        delegate_email=delegate.email,
        delegate_name=delegate.name,
        created_at=row.created_at,
    )


def add_delegation_for_grantor(db: Session, *, grantor: User, delegate: User) -> AccountDelegation:
    """Create a grantor→delegate row. Raises HTTPException on validation failure."""
    if delegate.id == grantor.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot delegate to yourself")
    if not delegate.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Delegate user is inactive")

    existing = (
        db.query(AccountDelegation)
        .filter(
            AccountDelegation.grantor_user_id == grantor.id,
            AccountDelegation.delegate_user_id == delegate.id,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Delegation already exists")

    count = db.query(func.count()).select_from(AccountDelegation).filter(AccountDelegation.grantor_user_id == grantor.id).scalar()
    if count is not None and count >= MAX_DELEGATES_PER_GRANTOR:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum {MAX_DELEGATES_PER_GRANTOR} delegates allowed",
        )

    row = AccountDelegation(
        id=generate_snowflake_id(),
        grantor_user_id=grantor.id,
        delegate_user_id=delegate.id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@router.get("/api/v1/settings/delegations", response_model=list[DelegationOut])
def list_delegations(
    db: Session = _db_session,
    user: User = _current_user,
) -> list[DelegationOut]:
    rows = (
        db.query(AccountDelegation, User)
        .join(User, AccountDelegation.delegate_user_id == User.id)
        .filter(AccountDelegation.grantor_user_id == user.id)
        .order_by(AccountDelegation.created_at.asc())
        .all()
    )
    return [_delegation_out(d, delegate) for d, delegate in rows]


@router.post("/api/v1/settings/delegations", response_model=DelegationOut, status_code=status.HTTP_201_CREATED)
def create_delegation(
    body: CreateDelegationRequest,
    db: Session = _db_session,
    user: User = _current_user,
) -> DelegationOut:
    try:
        email = canonicalize_address(str(body.email))
    except InvalidAddressError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email address",
        ) from exc
    delegate = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    if not delegate:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    row = add_delegation_for_grantor(db, grantor=user, delegate=delegate)
    return _delegation_out(row, delegate)


@router.delete("/api/v1/settings/delegations/{delegation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_delegation(
    delegation_id: str,
    db: Session = _db_session,
    user: User = _current_user,
) -> Response:
    try:
        did = int(delegation_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Delegation not found")
    row = db.query(AccountDelegation).filter(AccountDelegation.id == did, AccountDelegation.grantor_user_id == user.id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Delegation not found")
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/api/v1/auth/impersonation-targets", response_model=list[ImpersonationTargetOut])
def list_impersonation_targets(
    db: Session = _db_session,
    user: User = _current_user,
) -> list[ImpersonationTargetOut]:
    rows = (
        db.query(AccountDelegation, User)
        .join(User, AccountDelegation.grantor_user_id == User.id)
        .filter(
            AccountDelegation.delegate_user_id == user.id,
            User.is_active.is_(True),
        )
        .order_by(User.email.asc())
        .all()
    )
    grantors = [grantor for _, grantor in rows]
    unread_map = unread_counts_for_user_ids(db, [g.id for g in grantors])
    return [
        ImpersonationTargetOut(
            id=str(grantor.id),
            email=grantor.email,
            name=grantor.name,
            unread_count=unread_map.get(grantor.id, 0),
        )
        for grantor in grantors
    ]
