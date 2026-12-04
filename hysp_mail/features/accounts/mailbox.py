"""Create/update mailboxes rows (normalized address -> current holder)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.managed_mail import OWNER_USER_ALIAS, OWNER_USER_PRIMARY, AddressRegistry
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.features.accounts.address_registry import (
    AddressConflictError,
    claim_legacy_address,
    ensure_personal_mailbox_projection,
    release_legacy_address,
)
from hysp_mail.protocol.addressing import (
    canonicalize_address,
    canonicalize_or_legacy_address,
)


def mailbox_normalized_by_id(db: Session, mailbox_id: int) -> str | None:
    """Return ``mailboxes.normalized_address`` for ``mailbox_id``, or None if missing."""
    row = db.query(Mailbox).filter(Mailbox.id == mailbox_id).first()
    return row.normalized_address if row else None


def get_or_create_mailbox_for_user(db: Session, normalized_address: str, user_id: int) -> Mailbox:
    """Ensure a personal projection without ever stealing another owner's mailbox.

    Legacy callers that predate the registry may repair a missing exact claim only
    when the address is already the user's primary or alias. New writers should
    explicitly claim the registry before calling this helper.
    """
    addr = canonicalize_or_legacy_address(normalized_address)
    registry = db.get(AddressRegistry, addr)
    if registry is None:
        primary = db.query(User.id).filter(User.id == user_id, User.email == addr).first()
        alias = db.query(UserEmailAlias.id).filter(UserEmailAlias.user_id == user_id, UserEmailAlias.email == addr).first()
        if primary:
            claim_legacy_address(
                db,
                address=addr,
                owner_kind=OWNER_USER_PRIMARY,
                owner_ref=user_id,
                source_ref=user_id,
                allow_malformed_historical=True,
            )
        elif alias:
            claim_legacy_address(
                db,
                address=addr,
                owner_kind=OWNER_USER_ALIAS,
                owner_ref=user_id,
                source_ref=alias[0],
                allow_malformed_historical=True,
            )
        else:
            raise AddressConflictError("Address is not owned by this user")
    return ensure_personal_mailbox_projection(
        db,
        address=addr,
        user_id=user_id,
        owner_kinds={OWNER_USER_PRIMARY, OWNER_USER_ALIAS},
    )


def sync_mailbox_for_user_primary(db: Session, user: User) -> Mailbox:
    """Claim and project the user's primary address without committing."""
    claim_legacy_address(
        db,
        address=user.email,
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref=user.id,
        source_ref=user.id,
    )
    return ensure_personal_mailbox_projection(
        db,
        address=user.email,
        user_id=user.id,
        owner_kinds={OWNER_USER_PRIMARY},
    )


def transfer_user_primary_address(db: Session, user: User, new_address: str) -> Mailbox:
    """Atomically move a user's primary registry claim and mailbox projection.

    The caller owns the transaction. Locking and refreshing the user serializes
    concurrent moves before the current address is read. The new address is
    claimed before the old claim is released so a conflict leaves the current
    address untouched.
    """
    locked_user = db.query(User).filter(User.id == user.id).populate_existing().with_for_update().one_or_none()
    if locked_user is None:
        raise AddressConflictError("User no longer exists")

    normalized_new = canonicalize_address(new_address)
    normalized_old = canonicalize_or_legacy_address(locked_user.email)
    if normalized_new == normalized_old:
        return sync_mailbox_for_user_primary(db, locked_user)

    claim_legacy_address(
        db,
        address=normalized_new,
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref=locked_user.id,
        source_ref=locked_user.id,
    )
    projection = ensure_personal_mailbox_projection(
        db,
        address=normalized_new,
        user_id=locked_user.id,
        owner_kinds={OWNER_USER_PRIMARY},
    )
    locked_user.email = normalized_new
    db.flush()
    release_legacy_address(
        db,
        address=normalized_old,
        owner_kind=OWNER_USER_PRIMARY,
        owner_ref=locked_user.id,
        source_ref=locked_user.id,
    )
    clear_mailbox_holder_if_unreferenced(db, normalized_old)
    return projection


def mailbox_still_referenced(db: Session, normalized_address: str) -> bool:
    addr = canonicalize_or_legacy_address(normalized_address)
    if db.query(User.id).filter(User.email == addr).first():
        return True
    if db.query(UserEmailAlias.id).filter(UserEmailAlias.email == addr).first():
        return True
    return False


def clear_mailbox_holder_if_unreferenced(db: Session, normalized_address: str) -> None:
    """Clear ``current_user_id`` when no user primary or alias claims this address.

    Keeps the ``mailboxes`` row (threads may still reference ``mailbox_id``) so FK stays valid.
    Personal threads become invisible because visibility requires ``current_user_id == viewer``.
    """
    addr = canonicalize_or_legacy_address(normalized_address)
    if mailbox_still_referenced(db, addr):
        return
    row = db.query(Mailbox).filter(Mailbox.normalized_address == addr).first()
    if row:
        row.current_user_id = None
