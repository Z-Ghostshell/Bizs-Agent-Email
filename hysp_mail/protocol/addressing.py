"""Normalize email addresses and parse recipient headers (pure; no DB / FastAPI)."""

from __future__ import annotations

import unicodedata
from email.utils import formataddr, parseaddr

from email_validator import EmailNotValidError, validate_email


class InvalidAddressError(ValueError):
    pass


def _bare_address(raw: str) -> str:
    stripped = raw.strip()
    _, parsed = parseaddr(stripped)
    address = parsed if parsed and ("<" in stripped or ">" in stripped) else stripped
    address = address.strip("<>").strip()
    while address and address[-1] in ">,;":
        address = address[:-1].rstrip()
    return address


def canonicalize_address(raw: str) -> str:
    """Validate one bare address and return its canonical storage form."""
    try:
        result = validate_email(
            raw.strip(),
            check_deliverability=False,
            allow_smtputf8=False,
        )
    except EmailNotValidError as exc:
        raise InvalidAddressError("Invalid email address") from exc
    normalized = result.ascii_email
    if normalized is None or "@" not in normalized:
        raise InvalidAddressError("Invalid email address")
    local_part, domain = normalized.rsplit("@", 1)
    return f"{local_part.lower()}@{domain.lower()}"


def canonicalize_domain(raw: str) -> str:
    """Return the ASCII/IDNA form used by canonical account addresses."""
    marker = "domain-check"
    canonical = canonicalize_address(f"{marker}@{raw.strip()}")
    return canonical.removeprefix(f"{marker}@")


def normalize_legacy_storage_address(raw: str) -> str:
    """Match the migration's canonical key for pre-registry source rows."""
    return raw.strip(" \t\n\r\f\v").lower()


def canonicalize_or_legacy_address(raw: str) -> str:
    """Canonicalize a valid address, or preserve a malformed historical ASCII key."""
    try:
        return canonicalize_address(raw)
    except InvalidAddressError:
        normalized = normalize_legacy_storage_address(raw)
        if not normalized.isascii() or any(char in normalized for char in "<>,;"):
            raise
        return normalized


def normalize_mail_address(raw: str) -> str:
    """Return a canonical valid address, preserving lenient parsing for mail headers."""
    bare = _bare_address(raw)
    try:
        return canonicalize_address(bare)
    except InvalidAddressError:
        return unicodedata.normalize("NFC", bare).lower()


def normalize_recipient_header(raw: str) -> str:
    """Normalize a From/To header or bare address for outbound APIs."""
    s = raw.strip()
    if not s:
        return s
    name, addr = parseaddr(s)
    if addr:
        clean = normalize_mail_address(addr)
        return formataddr((name, clean)) if name else clean
    return normalize_mail_address(s)


def parse_address_list(raw: str | None) -> list[str]:
    """Split comma/semicolon-separated addresses and normalize each."""
    if not raw or not str(raw).strip():
        return []
    out: list[str] = []
    for part in str(raw).replace(";", ",").split(","):
        p = part.strip()
        if p:
            out.append(normalize_mail_address(p))
    return out


def compose_subject_line(subject: str) -> str:
    t = (subject or "").strip()
    return t if t else "(no subject)"


def domain_of(addr: str) -> str:
    """Return lowercase domain part of an email address."""
    normalized = normalize_mail_address(addr)
    if "@" not in normalized:
        return ""
    return normalized.rsplit("@", 1)[-1]


def mailbox_local_part_and_domain(email: str) -> tuple[str, str]:
    """Split a normalized mailbox address into local part and domain."""
    addr = normalize_mail_address(email)
    if "@" not in addr:
        raise ValueError(f"Invalid mailbox email: {email!r}")
    local, domain = addr.rsplit("@", 1)
    return local, domain.lower()
