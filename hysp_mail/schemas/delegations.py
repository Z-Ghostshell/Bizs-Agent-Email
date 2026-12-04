from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class DelegationOut(BaseModel):
    id: str
    delegate_email: str
    delegate_name: str
    created_at: datetime


class CreateDelegationRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)


class ImpersonationTargetOut(BaseModel):
    id: str
    email: str
    name: str
    unread_count: int = 0
