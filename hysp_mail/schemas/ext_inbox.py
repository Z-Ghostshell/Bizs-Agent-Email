"""Pydantic schemas for bizs-app compatible external inbox API."""

from __future__ import annotations

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, field_serializer

from hysp_mail.schemas.mail import OutboundAttachmentIn


class InboundEmailStatus(str, Enum):
    UNREAD = "unread"
    READ = "read"
    REPLIED = "replied"
    ARCHIVED = "archived"


class InboundEmailResponse(BaseModel):
    id: int
    business_id: int
    thread_id: int | None = None
    email_handle: str | None = None
    from_address: str
    to_address: str
    subject: str | None = None
    message_id: str | None = None
    text_body: str
    has_attachments: bool
    attachment_meta: list | None = None
    status: str
    is_spam: bool
    spam_reason: str | None = None
    received_at: datetime
    created_at: datetime

    model_config = {"from_attributes": True}

    @field_serializer("id", "business_id")
    def serialize_bigint(self, value: int) -> str:
        return str(value)

    @field_serializer("thread_id")
    def serialize_thread_id(self, value: int | None) -> str | None:
        return str(value) if value is not None else None


class InboundEmailBrief(BaseModel):
    id: int
    email_handle: str | None = None
    from_address: str
    subject: str | None = None
    status: str
    is_spam: bool
    has_attachments: bool
    received_at: datetime

    model_config = {"from_attributes": True}

    @field_serializer("id")
    def serialize_bigint(self, value: int) -> str:
        return str(value)


class OutboundEmailResponse(BaseModel):
    id: int
    business_id: int
    thread_id: int | None = None
    email_handle: str | None = None
    from_address: str
    to_address: str
    subject: str
    text_body: str
    html_body: str | None = None
    has_attachments: bool = False
    attachment_meta: list | None = None
    status: str
    sent_at: datetime | None = None
    created_at: datetime
    sent_by: str

    model_config = {"from_attributes": True}

    @field_serializer("id", "business_id")
    def serialize_bigint(self, value: int) -> str:
        return str(value)

    @field_serializer("thread_id")
    def serialize_thread_id(self, value: int | None) -> str | None:
        return str(value) if value is not None else None


class EmailThreadResponse(BaseModel):
    id: int
    business_id: int
    subject: str
    participants: list
    last_activity_at: datetime
    message_count: int
    status: str

    model_config = {"from_attributes": True}

    @field_serializer("id", "business_id")
    def serialize_bigint(self, value: int) -> str:
        return str(value)


class EmailStatusUpdate(BaseModel):
    status: InboundEmailStatus


class ReplyRequest(BaseModel):
    text_body: str
    html_body: str | None = None
    attachments: list[OutboundAttachmentIn] | None = None


class SendEmailRequest(BaseModel):
    to: str
    subject: str
    text_body: str
    html_body: str | None = None
    from_handle: str | None = None
    attachments: list[OutboundAttachmentIn] | None = None
