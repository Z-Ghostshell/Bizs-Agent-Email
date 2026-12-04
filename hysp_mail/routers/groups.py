"""Groups router: group management, member management, and group mail."""

from __future__ import annotations

from datetime import datetime
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from hysp_mail.auth.deps import get_effective_user
from hysp_mail.database.connection import get_db
from hysp_mail.database.models.deleted_mail_message import DELETION_SOURCE_GROUP_THREAD
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.mail_group import (
    GROUP_ROLE_MANAGER,
    GROUP_ROLE_MEMBER,
    GROUP_ROLE_OWNER,
    GROUP_ROLE_VIEWER,
    MANAGE_ROLES,
    REPLY_ROLES,
    VIEWABLE_ROLES,
    MailGroup,
    MailGroupAlias,
    MailGroupMember,
)
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.user import User
from hysp_mail.features.mailing.attachments import attachment_meta_for, validate_and_decode
from hysp_mail.features.mailing.identity import identity_email_if_group_owned, resolve_group_from_header, resolve_group_outbound_from
from hysp_mail.features.mailing.send import OutboundEmail, deliver_and_archive
from hysp_mail.features.threads.attachments import (
    attachment_download_response,
    fetch_message_attachment,
    fetch_message_inline_image,
    http_exception_for_attachment_error,
    inline_image_response,
)
from hysp_mail.features.threads.delete import delete_thread_messages_and_row
from hysp_mail.features.threads.preview import latest_preview_by_thread_id, thread_has_attachments_by_thread_id
from hysp_mail.features.threads.read_state import set_thread_unread, unread_thread_ids
from hysp_mail.features.threads.serializers import message_to_out
from hysp_mail.features.threads.summary import thread_summary_to_out
from hysp_mail.features.threads.visibility import legacy_message_filter, legacy_thread_filter
from hysp_mail.protocol.addressing import (
    InvalidAddressError,
    canonicalize_address,
    compose_subject_line,
    domain_of,
    normalize_recipient_header,
    parse_address_list,
)
from hysp_mail.protocol.addressing import normalize_mail_address as _normalize_addr
from hysp_mail.schemas.mail import (
    ComposeResponse,
    GroupComposeRequest,
    GroupReplyRequest,
    MessageOut,
    OutboundAttachmentIn,
    ThreadMessagesOut,
    ThreadReadStateRequest,
    ThreadSummary,
)
from hysp_mail.utils.snowflake import generate_snowflake_id

router = APIRouter(prefix="/api/v1/groups", tags=["groups"])

_db_session = Depends(get_db)
_effective_user = Depends(get_effective_user)

_VALID_MEMBER_ROLES = (GROUP_ROLE_OWNER, GROUP_ROLE_MANAGER, GROUP_ROLE_MEMBER, GROUP_ROLE_VIEWER)

# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


class GroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None


class GroupOut(BaseModel):
    id: str
    email: str
    name: str
    description: str | None
    is_active: bool
    created_at: datetime
    my_role: str | None = None

    model_config = {"from_attributes": True}


class MemberAdd(BaseModel):
    email: str = Field(min_length=1, max_length=320)
    role: str = Field(default=GROUP_ROLE_MEMBER)


class MemberUpdate(BaseModel):
    role: str


class MemberOut(BaseModel):
    user_id: str
    email: str
    name: str
    role: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_group_or_404(db: Session, group_id: str) -> MailGroup:
    try:
        gid = int(group_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid group id") from None
    group = db.query(MailGroup).filter(MailGroup.id == gid).first()
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    return group


def _get_membership_or_403(db: Session, group: MailGroup, user: User) -> MailGroupMember:
    member = db.query(MailGroupMember).filter(MailGroupMember.group_id == group.id, MailGroupMember.user_id == user.id).first()
    if not member:
        raise HTTPException(status_code=403, detail="Not a member of this group")
    return member


def _require_role(member: MailGroupMember, allowed: set[str]) -> None:
    if member.role not in allowed:
        raise HTTPException(status_code=403, detail="Insufficient group role")


def _group_thread_list_mailbox_address_by_id(
    db: Session,
    group: MailGroup,
) -> dict[int, str | None]:
    """Per thread_id, latest inbound ``to_address`` if it is a group alias (not primary); else None."""
    primary_norm = _normalize_addr(group.email)
    alias_norm = {_normalize_addr(r[0]) for r in db.query(MailGroupAlias.email).filter(MailGroupAlias.group_id == group.id).all()}
    if not alias_norm:
        return {}

    inbound_latest = (
        db.query(
            MailMessage.thread_id,
            MailMessage.to_address,
            func.row_number()
            .over(
                partition_by=MailMessage.thread_id,
                order_by=MailMessage.occurred_at.desc(),
            )
            .label("rn"),
        ).filter(
            MailMessage.group_id == group.id,
            MailMessage.direction == "inbound",
            *legacy_message_filter(),
        )
    ).subquery()

    rows = db.query(inbound_latest.c.thread_id, inbound_latest.c.to_address).filter(inbound_latest.c.rn == 1).all()
    out: dict[int, str | None] = {}
    for tid, to_raw in rows:
        n = _normalize_addr(to_raw)
        if n == primary_norm:
            out[int(tid)] = None
        elif n in alias_norm:
            out[int(tid)] = n
        else:
            out[int(tid)] = None
    return out


def _parse_attachments(items: list[OutboundAttachmentIn] | None):
    try:
        return validate_and_decode(items)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _assert_group_from_identity(db: Session, group: MailGroup, identity_norm: str) -> None:
    if identity_email_if_group_owned(db, group, identity_norm) is None:
        raise HTTPException(
            status_code=400,
            detail="from_identity must be the group primary email or an active group alias",
        )


# ---------------------------------------------------------------------------
# Group CRUD (user-level — requires membership)
# ---------------------------------------------------------------------------


@router.get("", response_model=list[GroupOut])
def list_groups(
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[GroupOut]:
    """List groups the current user belongs to."""
    rows = (
        db.query(MailGroup, MailGroupMember.role)
        .join(MailGroupMember, MailGroupMember.group_id == MailGroup.id)
        .filter(MailGroupMember.user_id == user.id)
        .order_by(MailGroup.created_at.asc())
        .all()
    )
    return [
        GroupOut(
            id=str(g.id),
            email=g.email,
            name=g.name,
            description=g.description,
            is_active=g.is_active,
            created_at=g.created_at,
            my_role=role,
        )
        for g, role in rows
    ]


@router.get("/{group_id}", response_model=GroupOut)
def get_group(
    group_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> GroupOut:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    return GroupOut(
        id=str(group.id),
        email=group.email,
        name=group.name,
        description=group.description,
        is_active=group.is_active,
        created_at=group.created_at,
        my_role=member.role,
    )


@router.patch("/{group_id}", response_model=GroupOut)
def update_group(
    group_id: str,
    body: GroupUpdate,
    db: Session = _db_session,
    user: User = _effective_user,
) -> GroupOut:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, {GROUP_ROLE_OWNER})

    if body.name is not None:
        group.name = body.name.strip()
    if body.description is not None:
        group.description = body.description or None
    db.commit()
    db.refresh(group)
    return GroupOut(
        id=str(group.id),
        email=group.email,
        name=group.name,
        description=group.description,
        is_active=group.is_active,
        created_at=group.created_at,
        my_role=member.role,
    )


# ---------------------------------------------------------------------------
# Member management
# ---------------------------------------------------------------------------

_ROLE_RANK: dict[str, int] = {
    GROUP_ROLE_OWNER: 3,
    GROUP_ROLE_MANAGER: 2,
    GROUP_ROLE_MEMBER: 1,
    GROUP_ROLE_VIEWER: 0,
}


def _can_manage_target(actor_role: str, target_role: str) -> bool:
    """Actor can only manage members with strictly lower rank."""
    return _ROLE_RANK.get(actor_role, -1) > _ROLE_RANK.get(target_role, -1)


def list_group_members_impl(db: Session, group: MailGroup) -> list[MemberOut]:
    rows = (
        db.query(MailGroupMember, User)
        .join(User, User.id == MailGroupMember.user_id)
        .filter(MailGroupMember.group_id == group.id)
        .order_by(MailGroupMember.created_at.asc())
        .all()
    )
    return [
        MemberOut(
            user_id=str(m.user_id),
            email=u.email,
            name=u.name,
            role=m.role,
            created_at=m.created_at,
        )
        for m, u in rows
    ]


def add_group_member_impl(db: Session, group: MailGroup, body: MemberAdd, actor_role: str) -> MemberOut:
    """Mutate membership. ``actor_role`` is the effective role for rank checks (e.g. owner for site admin)."""
    if actor_role not in MANAGE_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient group role")
    if body.role not in _VALID_MEMBER_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role: {body.role}")
    if not _can_manage_target(actor_role, body.role):
        raise HTTPException(status_code=403, detail="Cannot assign a role equal to or higher than your own")

    try:
        email = canonicalize_address(str(body.email))
    except InvalidAddressError as exc:
        raise HTTPException(status_code=400, detail="Invalid email address") from exc
    target = db.query(User).filter(User.email == email, User.is_active.is_(True)).first()
    if not target:
        raise HTTPException(status_code=404, detail=f"User not found: {body.email}")

    if domain_of(target.email) != domain_of(group.email):
        raise HTTPException(
            status_code=400,
            detail="Member must use the same domain as the group.",
        )

    existing = db.query(MailGroupMember).filter(MailGroupMember.group_id == group.id, MailGroupMember.user_id == target.id).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"{body.email} is already a member")

    new_member = MailGroupMember(
        id=generate_snowflake_id(),
        group_id=group.id,
        user_id=target.id,
        role=body.role,
    )
    db.add(new_member)
    db.commit()
    db.refresh(new_member)
    return MemberOut(
        user_id=str(new_member.user_id),
        email=target.email,
        name=target.name,
        role=new_member.role,
        created_at=new_member.created_at,
    )


def update_group_member_impl(
    db: Session,
    group: MailGroup,
    target_user_id: str,
    body: MemberUpdate,
    actor_role: str,
) -> MemberOut:
    if actor_role not in MANAGE_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient group role")
    if body.role not in _VALID_MEMBER_ROLES:
        raise HTTPException(status_code=400, detail=f"Invalid role: {body.role}")

    try:
        tuid = int(target_user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user id") from None

    target_member = db.query(MailGroupMember).filter(MailGroupMember.group_id == group.id, MailGroupMember.user_id == tuid).first()
    if not target_member:
        raise HTTPException(status_code=404, detail="Member not found")

    if not _can_manage_target(actor_role, target_member.role):
        raise HTTPException(status_code=403, detail="Cannot manage a member with equal or higher role")
    if not _can_manage_target(actor_role, body.role):
        raise HTTPException(status_code=403, detail="Cannot assign a role equal to or higher than your own")
    if target_member.role == GROUP_ROLE_OWNER:
        raise HTTPException(status_code=403, detail="Cannot change owner's role. Transfer ownership instead.")

    target_user = db.query(User).filter(User.id == tuid).first()
    target_member.role = body.role
    db.commit()
    return MemberOut(
        user_id=str(target_member.user_id),
        email=target_user.email if target_user else "",
        name=target_user.name if target_user else "",
        role=target_member.role,
        created_at=target_member.created_at,
    )


def remove_group_member_impl(db: Session, group: MailGroup, target_user_id: str, actor_role: str) -> None:
    if actor_role not in MANAGE_ROLES:
        raise HTTPException(status_code=403, detail="Insufficient group role")

    try:
        tuid = int(target_user_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid user id") from None

    target_member = db.query(MailGroupMember).filter(MailGroupMember.group_id == group.id, MailGroupMember.user_id == tuid).first()
    if not target_member:
        raise HTTPException(status_code=404, detail="Member not found")
    if target_member.role == GROUP_ROLE_OWNER:
        raise HTTPException(status_code=403, detail="Cannot remove the group owner")
    if not _can_manage_target(actor_role, target_member.role):
        raise HTTPException(status_code=403, detail="Cannot remove a member with equal or higher role")

    db.delete(target_member)
    db.commit()


@router.get("/{group_id}/members", response_model=list[MemberOut])
def list_members(
    group_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[MemberOut]:
    group = _get_group_or_404(db, group_id)
    _get_membership_or_403(db, group, user)
    return list_group_members_impl(db, group)


@router.post("/{group_id}/members", response_model=MemberOut, status_code=status.HTTP_201_CREATED)
def add_member(
    group_id: str,
    body: MemberAdd,
    db: Session = _db_session,
    user: User = _effective_user,
) -> MemberOut:
    group = _get_group_or_404(db, group_id)
    actor = _get_membership_or_403(db, group, user)
    _require_role(actor, MANAGE_ROLES)
    return add_group_member_impl(db, group, body, actor.role)


@router.patch("/{group_id}/members/{target_user_id}", response_model=MemberOut)
def update_member(
    group_id: str,
    target_user_id: str,
    body: MemberUpdate,
    db: Session = _db_session,
    user: User = _effective_user,
) -> MemberOut:
    group = _get_group_or_404(db, group_id)
    actor = _get_membership_or_403(db, group, user)
    _require_role(actor, MANAGE_ROLES)
    return update_group_member_impl(db, group, target_user_id, body, actor.role)


@router.delete("/{group_id}/members/{target_user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    group_id: str,
    target_user_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    group = _get_group_or_404(db, group_id)
    actor = _get_membership_or_403(db, group, user)
    _require_role(actor, MANAGE_ROLES)
    remove_group_member_impl(db, group, target_user_id, actor.role)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Group mail: threads + messages + reply
# ---------------------------------------------------------------------------


@router.post("/{group_id}/compose", response_model=ComposeResponse)
def compose_group_thread(
    group_id: str,
    body: GroupComposeRequest,
    db: Session = _db_session,
    user: User = _effective_user,
) -> ComposeResponse:
    """Start a new group thread and send the first message as the group address. Requires reply role."""
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, REPLY_ROLES)

    to_list = parse_address_list(body.to)
    if not to_list:
        raise HTTPException(status_code=400, detail="At least one To recipient is required")
    cc_list = parse_address_list(body.cc)
    bcc_list = parse_address_list(body.bcc)
    subj = compose_subject_line(body.subject)
    if body.from_identity and body.from_identity.strip():
        ident_norm = _normalize_addr(body.from_identity)
        _assert_group_from_identity(db, group, ident_norm)
    else:
        ident_norm = _normalize_addr(group.email)
    from_addr = resolve_group_from_header(db, group, ident_norm)
    participant_set = {ident_norm, *to_list}
    attachments = _parse_attachments(body.attachments)

    thread = EmailThread(
        id=generate_snowflake_id(),
        user_id=None,
        group_id=group.id,
        mailbox_id=None,
        subject=subj,
        participants=sorted(participant_set),
        message_count=0,
    )
    db.add(thread)
    db.flush()

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_addr,
            to=to_list,
            cc=cc_list or None,
            bcc=bcc_list or None,
            subject=subj,
            text=body.text,
            attachments=attachments or None,
        ),
        archive_kind="mailbox",
    )
    result = delivered.send
    now = delivered.occurred_at
    storage = delivered.storage

    to_display = ", ".join(to_list)
    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=None,
        group_id=group.id,
        sender_user_id=user.id,
        direction="outbound",
        from_address=from_addr,
        to_address=to_display,
        subject=subj,
        message_id=result.message_id,
        in_reply_to=None,
        references_header=None,
        text_body=body.text,
        html_body=None,
        r2_object_key=storage.object_key if storage else None,
        r2_bucket=storage.bucket if storage else None,
        raw_size=storage.raw_size if storage else len(body.text.encode("utf-8")),
        has_attachments=bool(attachments),
        attachment_meta=attachment_meta_for(attachments) if attachments else None,
        resend_id=result.resend_id,
        occurred_at=now,
    )
    db.add(msg)
    thread.message_count = 1
    thread.last_activity_at = now
    db.commit()
    db.refresh(msg)
    return ComposeResponse(thread_id=str(thread.id), message=message_to_out(msg))


@router.get("/{group_id}/threads", response_model=list[ThreadSummary])
def list_group_threads(
    group_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> list[ThreadSummary]:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, VIEWABLE_ROLES)

    rows = db.query(EmailThread).filter(EmailThread.group_id == group.id, *legacy_thread_filter()).order_by(EmailThread.last_activity_at.desc()).all()
    tids = [t.id for t in rows]
    prev_map = latest_preview_by_thread_id(db, tids)
    att_map = thread_has_attachments_by_thread_id(db, tids)
    unread_ids = unread_thread_ids(db, tids)
    mailbox_by_tid = _group_thread_list_mailbox_address_by_id(db, group)
    return [
        thread_summary_to_out(
            t,
            mailbox_address=mailbox_by_tid.get(t.id),
            preview=prev_map.get(t.id),
            has_attachments=att_map.get(t.id, False),
            unread=t.id in unread_ids,
        )
        for t in rows
    ]


@router.get("/{group_id}/threads/{thread_id}/messages", response_model=ThreadMessagesOut)
def list_group_messages(
    group_id: str,
    thread_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> ThreadMessagesOut:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, VIEWABLE_ROLES)

    try:
        tid = int(thread_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread id") from None

    thread = db.query(EmailThread).filter(EmailThread.id == tid, EmailThread.group_id == group.id, *legacy_thread_filter()).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")

    rows = (
        db.query(MailMessage)
        .filter(MailMessage.thread_id == tid, MailMessage.group_id == group.id, *legacy_message_filter())
        .order_by(MailMessage.occurred_at.asc())
        .all()
    )
    prior_desc = list(reversed(rows))
    _, reply_from_address, reply_from_display_name = resolve_group_outbound_from(db, group, prior_desc)
    return ThreadMessagesOut(
        messages=[message_to_out(m) for m in rows],
        reply_from_address=reply_from_address,
        reply_from_display_name=reply_from_display_name,
    )


@router.get("/{group_id}/threads/{thread_id}/messages/{message_id}/attachments/{attachment_index}")
def download_group_message_attachment(
    group_id: str,
    thread_id: str,
    message_id: str,
    attachment_index: int,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, VIEWABLE_ROLES)

    try:
        tid = int(thread_id)
        mid = int(message_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread or message id") from None

    thread = db.query(EmailThread).filter(EmailThread.id == tid, EmailThread.group_id == group.id, *legacy_thread_filter()).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")

    msg = (
        db.query(MailMessage)
        .filter(MailMessage.id == mid, MailMessage.thread_id == tid, MailMessage.group_id == group.id, *legacy_message_filter())
        .first()
    )
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")

    try:
        attachment = fetch_message_attachment(msg, attachment_index)
    except Exception as exc:
        raise http_exception_for_attachment_error(exc) from exc
    return attachment_download_response(attachment)


@router.get("/{group_id}/threads/{thread_id}/messages/{message_id}/inline/{content_id}")
def download_group_message_inline_image(
    group_id: str,
    thread_id: str,
    message_id: str,
    content_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, VIEWABLE_ROLES)

    try:
        tid = int(thread_id)
        mid = int(message_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread or message id") from None

    thread = db.query(EmailThread).filter(EmailThread.id == tid, EmailThread.group_id == group.id, *legacy_thread_filter()).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")

    msg = (
        db.query(MailMessage)
        .filter(MailMessage.id == mid, MailMessage.thread_id == tid, MailMessage.group_id == group.id, *legacy_message_filter())
        .first()
    )
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")

    try:
        image = fetch_message_inline_image(msg, unquote(content_id))
    except Exception as exc:
        raise http_exception_for_attachment_error(exc) from exc
    return inline_image_response(image)


@router.post("/{group_id}/threads/{thread_id}/reply", response_model=MessageOut)
def reply_to_group_thread(
    group_id: str,
    thread_id: str,
    body: GroupReplyRequest,
    db: Session = _db_session,
    user: User = _effective_user,
) -> MessageOut:
    """Reply to a group thread. From address is the group address. Requires member+ role."""
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, REPLY_ROLES)

    try:
        tid = int(thread_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread id") from None

    thread = db.query(EmailThread).filter(EmailThread.id == tid, EmailThread.group_id == group.id, *legacy_thread_filter()).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")

    prior = (
        db.query(MailMessage)
        .filter(MailMessage.thread_id == tid, MailMessage.group_id == group.id, *legacy_message_filter())
        .order_by(MailMessage.occurred_at.desc())
        .all()
    )
    if not prior:
        raise HTTPException(status_code=400, detail="Thread has no messages")

    last_with_mid = next((m for m in prior if m.message_id), None)
    in_reply_to = last_with_mid.message_id if last_with_mid else None
    ref_parts: list[str] = [m.message_id.strip() for m in reversed(prior) if m.message_id]
    references = " ".join(ref_parts) if ref_parts else None

    latest = prior[0]
    to_raw = latest.from_address if latest.direction == "inbound" else latest.to_address
    to_addr = normalize_recipient_header(to_raw)
    subj = thread.subject if thread.subject.startswith("Re:") else f"Re: {thread.subject}"
    prior_desc = list(reversed(prior))
    if body.from_identity and body.from_identity.strip():
        ident_norm = _normalize_addr(body.from_identity)
        _assert_group_from_identity(db, group, ident_norm)
        from_addr = resolve_group_from_header(db, group, ident_norm)
    else:
        from_addr, _, _ = resolve_group_outbound_from(db, group, prior_desc)

    attachments = _parse_attachments(body.attachments)

    headers: dict[str, str] = {}
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
    if references:
        headers["References"] = references

    delivered = deliver_and_archive(
        OutboundEmail(
            from_addr=from_addr,
            to=to_addr,
            subject=subj,
            text=body.text,
            headers=headers or None,
            in_reply_to=in_reply_to,
            references=references,
            attachments=attachments or None,
        ),
        archive_kind="mailbox",
    )
    result = delivered.send
    now = delivered.occurred_at
    storage = delivered.storage

    msg = MailMessage(
        id=generate_snowflake_id(),
        thread_id=thread.id,
        user_id=None,
        group_id=group.id,
        sender_user_id=user.id,
        direction="outbound",
        from_address=from_addr,
        to_address=to_addr,
        subject=subj,
        message_id=result.message_id,
        in_reply_to=in_reply_to,
        references_header=references,
        text_body=body.text,
        html_body=None,
        r2_object_key=storage.object_key if storage else None,
        r2_bucket=storage.bucket if storage else None,
        raw_size=storage.raw_size if storage else len(body.text.encode("utf-8")),
        has_attachments=bool(attachments),
        attachment_meta=attachment_meta_for(attachments) if attachments else None,
        resend_id=result.resend_id,
        occurred_at=now,
    )
    db.add(msg)
    thread.message_count = thread.message_count + 1
    thread.last_activity_at = now
    db.commit()
    db.refresh(msg)
    return message_to_out(msg)


@router.post("/{group_id}/threads/{thread_id}/read-state", status_code=status.HTTP_204_NO_CONTENT)
def set_group_thread_read_state(
    group_id: str,
    thread_id: str,
    body: ThreadReadStateRequest,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    """Mark a group thread read or unread. Any member (including viewer) may call this."""
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, VIEWABLE_ROLES)

    try:
        tid = int(thread_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread id") from None

    thread = db.query(EmailThread).filter(EmailThread.id == tid, EmailThread.group_id == group.id, *legacy_thread_filter()).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")

    set_thread_unread(db, tid, unread=body.unread, group_id=group.id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{group_id}/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group_thread(
    group_id: str,
    thread_id: str,
    db: Session = _db_session,
    user: User = _effective_user,
) -> Response:
    """Hard-delete group thread and messages. Owner and manager only."""
    group = _get_group_or_404(db, group_id)
    member = _get_membership_or_403(db, group, user)
    _require_role(member, MANAGE_ROLES)

    try:
        tid = int(thread_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid thread id") from None

    thread = db.query(EmailThread).filter(EmailThread.id == tid, EmailThread.group_id == group.id, *legacy_thread_filter()).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")

    delete_thread_messages_and_row(
        db,
        tid,
        source=DELETION_SOURCE_GROUP_THREAD,
        deleted_by_user_id=user.id,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
