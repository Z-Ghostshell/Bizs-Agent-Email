"""Fail-closed boundary between legacy maintenance and managed-mail object inventory."""

from __future__ import annotations

from sqlalchemy.orm import Session

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.managed_mail import ManagedMailInboundReceipt
from hysp_mail.features.managed_mail.policy import reserved_mail_domains


def is_managed_object_key(object_key: str) -> bool:
    """Managed raw objects are reserved regardless of the configured domains."""
    return object_key.split("/", 1)[0].lower() == "managed"


def is_reserved_mail_namespace(object_key: str) -> bool:
    """Managed raw objects are never legacy mail.

    Address prefixes such as ``bizs.app/`` and ``bizs.dev/`` are ordinary mail.
    A receipt row or an indexed managed message still blocks legacy import of
    that exact key.
    """
    parts = object_key.split("/")
    first = parts[0].lower()
    reserved = reserved_mail_domains()
    # A dot-segment (`./`, `../`) is not a valid legacy namespace; never
    # let maintenance normalize such a path into the reserved managed prefix.
    if any(part in {".", ".."} for part in parts):
        return True
    return is_managed_object_key(object_key) or first in reserved or (first == "outbound" and len(parts) > 1 and parts[1].lower() in reserved)


def is_protected_legacy_object(db: Session, object_key: str) -> bool:
    """Check *before* a legacy import, overwrite, or blob deletion.

    The receipt inventory is authoritative even before a managed message is
    indexed. Check keys regardless of bucket because the receipt key is globally
    unique; legacy maintenance must not touch an object in a different backend
    that happens to share that key either.
    """
    if is_reserved_mail_namespace(object_key):
        return True
    if db.query(ManagedMailInboundReceipt.id).filter(ManagedMailInboundReceipt.object_key == object_key).first() is not None:
        return True
    return db.query(MailMessage.id).filter(MailMessage.r2_object_key == object_key, MailMessage.is_managed.is_(True)).first() is not None
