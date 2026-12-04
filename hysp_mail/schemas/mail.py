from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ThreadSummary(BaseModel):
    id: str
    subject: str
    last_activity_at: datetime
    message_count: int
    # Thread mailbox identity (mailboxes.normalized_address), for inbox tab badges
    mailbox_address: str | None = None
    # Short plain-text preview from the latest message in the thread
    preview: str | None = None
    # True when any message in the thread has downloadable attachments
    has_attachments: bool = False
    # True when the thread has at least one inbound message with inbox_status=unread
    unread: bool = False


class MailboxUnreadCount(BaseModel):
    address: str
    count: int


class GroupUnreadCount(BaseModel):
    group_id: str
    unread_count: int


class UnreadCountsOut(BaseModel):
    inbox_total: int
    by_mailbox: list[MailboxUnreadCount]
    groups: list[GroupUnreadCount]


class ThreadReadStateRequest(BaseModel):
    unread: bool


class AttachmentMetaOut(BaseModel):
    filename: str
    content_type: str
    size: int


class OutboundAttachmentIn(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(default="application/octet-stream", max_length=127)
    content_base64: str = Field(max_length=40_000_000)


class MessageOut(BaseModel):
    id: str
    thread_id: str
    direction: str
    from_address: str
    to_address: str
    subject: str | None
    text_body: str
    html_body: str | None
    message_id: str | None
    occurred_at: datetime
    forwarded_to: str | None = None
    has_attachments: bool = False
    attachment_meta: list[AttachmentMetaOut] | None = None
    outbound_source: Literal["smart_rule", "agent"] | None = None
    outbound_source_label: str | None = None


class ReplyRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500_000)
    attachments: list[OutboundAttachmentIn] | None = None


class ComposeRequest(BaseModel):
    """New personal thread: send from primary or an owned alias (normalized ``from_identity``)."""

    to: str = Field(min_length=1, max_length=10_000)
    cc: str | None = Field(default=None, max_length=10_000)
    bcc: str | None = Field(default=None, max_length=10_000)
    subject: str = Field(default="", max_length=998)
    text: str = Field(min_length=1, max_length=500_000)
    from_identity: str = Field(min_length=3, max_length=320)
    attachments: list[OutboundAttachmentIn] | None = None


class GroupComposeRequest(BaseModel):
    """New group thread: default From is group primary; optional ``from_identity`` for an alias."""

    to: str = Field(min_length=1, max_length=10_000)
    cc: str | None = Field(default=None, max_length=10_000)
    bcc: str | None = Field(default=None, max_length=10_000)
    subject: str = Field(default="", max_length=998)
    text: str = Field(min_length=1, max_length=500_000)
    from_identity: str | None = Field(default=None, min_length=3, max_length=320)
    attachments: list[OutboundAttachmentIn] | None = None


class GroupReplyRequest(BaseModel):
    """Reply on a group thread; optional ``from_identity`` overrides auto identity from latest inbound."""

    text: str = Field(min_length=1, max_length=500_000)
    from_identity: str | None = Field(default=None, min_length=3, max_length=320)
    attachments: list[OutboundAttachmentIn] | None = None


class ComposeResponse(BaseModel):
    thread_id: str
    message: MessageOut


class ThreadMessagesOut(BaseModel):
    messages: list[MessageOut]
    reply_from_address: str | None = None
    reply_from_display_name: str | None = None
