"""Decode RFC 2047 MIME encoded-words in email header values."""

from __future__ import annotations

import logging
from email.header import decode_header, make_header

logger = logging.getLogger(__name__)


def decode_mime_header(value: str | None) -> str | None:
    """Decode ``=?charset?B|Q?...?=`` sequences in a header string."""
    if value is None:
        return None
    s = value.strip()
    if not s:
        return None
    if "=?" not in s:
        return s
    try:
        return str(make_header(decode_header(s)))
    except Exception:
        logger.debug("Failed to decode MIME header %r", s[:120], exc_info=True)
        return s
