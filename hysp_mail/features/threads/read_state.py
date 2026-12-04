"""Shared unread counts and mark-read / mark-unread for personal and group mail."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from hysp_mail.database.models.mail_group import MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.user import User
from hysp_mail.features.threads.visibility import legacy_message_filter

_INBOUND_UNREAD = (
    MailMessage.direction == "inbound",
    MailMessage.inbox_status == "unread",
)


def unread_thread_ids(db: Session, thread_ids: list[int]) -> set[int]:
    """Return thread ids that contain at least one inbound unread message."""
    if not thread_ids:
        return set()
    rows = (
        db.query(MailMessage.thread_id)
        .filter(
            MailMessage.thread_id.in_(thread_ids),
            *_INBOUND_UNREAD,
            *legacy_message_filter(),
        )
        .distinct()
        .all()
    )
    return {int(tid) for (tid,) in rows}


def personal_unread_counts(db: Session, user: User) -> tuple[int, list[tuple[str, int]]]:
    """Inbound unread on mailboxes currently held by ``user``.

    Returns ``(inbox_total, [(normalized_address, count), ...])``. Mailboxes with
    zero unread are omitted. Counts join via ``mailboxes.current_user_id`` so they
    match personal inbox visibility (not the ingest-time ``user_id`` snapshot).
    """
    rows = (
        db.query(Mailbox.normalized_address, func.count(MailMessage.id))
        .join(MailMessage, MailMessage.mailbox_id == Mailbox.id)
        .filter(
            Mailbox.current_user_id == user.id,
            MailMessage.group_id.is_(None),
            *_INBOUND_UNREAD,
            *legacy_message_filter(),
        )
        .group_by(Mailbox.normalized_address)
        .all()
    )
    by_mailbox = [(str(addr), int(n)) for addr, n in rows]
    total = sum(n for _, n in by_mailbox)
    return total, by_mailbox


def group_unread_counts(db: Session, group_ids: list[int]) -> dict[int, int]:
    """Inbound unread message counts keyed by ``group_id``. Missing ids are omitted (treat as 0)."""
    if not group_ids:
        return {}
    rows = (
        db.query(MailMessage.group_id, func.count(MailMessage.id))
        .filter(
            MailMessage.group_id.in_(group_ids),
            *_INBOUND_UNREAD,
            *legacy_message_filter(),
        )
        .group_by(MailMessage.group_id)
        .all()
    )
    return {int(gid): int(n) for gid, n in rows if gid is not None}


def unread_counts_for_user_ids(db: Session, user_ids: list[int]) -> dict[int, int]:
    """Personal inbound unread counts for mailboxes currently held by each user."""
    mailboxes = unread_mailboxes_for_user_ids(db, user_ids)
    return {uid: sum(count for _, count in rows) for uid, rows in mailboxes.items()}


def unread_mailboxes_for_user_ids(db: Session, user_ids: list[int]) -> dict[int, list[tuple[str, int]]]:
    """Inbound unread per mailbox address for each user. Zero-unread mailboxes are omitted."""
    if not user_ids:
        return {}
    rows = (
        db.query(Mailbox.current_user_id, Mailbox.normalized_address, func.count(MailMessage.id))
        .join(MailMessage, MailMessage.mailbox_id == Mailbox.id)
        .filter(
            Mailbox.current_user_id.in_(user_ids),
            MailMessage.group_id.is_(None),
            *_INBOUND_UNREAD,
            *legacy_message_filter(),
        )
        .group_by(Mailbox.current_user_id, Mailbox.normalized_address)
        .all()
    )
    grouped: dict[int, list[tuple[str, int]]] = {}
    for uid, addr, count in rows:
        if uid is None:
            continue
        grouped.setdefault(int(uid), []).append((str(addr), int(count)))
    for boxes in grouped.values():
        boxes.sort(key=lambda item: item[0])
    return grouped


def member_group_ids(db: Session, user_id: int) -> list[int]:
    rows = db.query(MailGroupMember.group_id).filter(MailGroupMember.user_id == user_id).all()
    return [int(gid) for (gid,) in rows]


def set_thread_unread(
    db: Session,
    thread_id: int,
    *,
    unread: bool,
    group_id: int | None = None,
) -> None:
    """Flip inbound messages on a thread between unread and read.

    Mark-read: ``unread`` inbound → ``read`` (sets ``read_at``); leaves replied/archived.
    Mark-unread: inbound ``read`` or ``replied`` → ``unread`` (clears ``read_at``); leaves archived.
    """
    filters = [
        MailMessage.thread_id == thread_id,
        MailMessage.direction == "inbound",
        *legacy_message_filter(),
    ]
    if group_id is None:
        filters.append(MailMessage.group_id.is_(None))
    else:
        filters.append(MailMessage.group_id == group_id)

    if unread:
        filters.append(MailMessage.inbox_status.in_(("read", "replied")))
        values = {MailMessage.inbox_status: "unread", MailMessage.read_at: None}
    else:
        filters.append(MailMessage.inbox_status == "unread")
        values = {
            MailMessage.inbox_status: "read",
            MailMessage.read_at: datetime.now(UTC),
        }

    db.query(MailMessage).filter(*filters).update(values, synchronize_session=False)
