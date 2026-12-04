"""Public configuration for authenticated clients."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from hysp_mail.auth.deps import get_current_user
from hysp_mail.config.settings import get_settings
from hysp_mail.database.models.user import User

router = APIRouter(prefix="/api/v1/config", tags=["config"])

_current_user = Depends(get_current_user)


class MailConfigOut(BaseModel):
    primary_domain: str
    supported_domains: list[str]


@router.get("", response_model=MailConfigOut)
def get_mail_config(user: User = _current_user) -> MailConfigOut:  # noqa: ARG001
    """Return supported mail domains for the logged-in client."""
    settings = get_settings()
    primary = settings.primary_domain()
    supported = sorted(settings.all_supported_domains())
    return MailConfigOut(primary_domain=primary, supported_domains=supported)
