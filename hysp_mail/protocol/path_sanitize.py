"""Safe path segments for outbound R2 keys (mirrors bizs-email-worker sanitize.ts)."""

from __future__ import annotations

import re
import secrets

_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_path_segment(input_str: str, max_len: int) -> str:
    """Safe single path segment (no slashes, control chars, or '..')."""
    trimmed = input_str.strip()[:max_len]
    no_controls = _CONTROL_RE.sub("_", trimmed)
    no_unsafe = no_controls.replace("/", "_").replace("\\", "_").replace("..", "__").replace("@", "_at_")
    no_unsafe = re.sub(r"[^a-zA-Z0-9._+-]+", "_", no_unsafe)
    no_unsafe = re.sub(r"_+", "_", no_unsafe)
    no_unsafe = no_unsafe.strip(".")
    out = no_unsafe or "unknown"
    return out[:max_len] if len(out) > max_len else out


def kebab_slug(input_str: str, max_len: int) -> str:
    """Kebab-case slug for human-readable filenames."""
    slug = re.sub(r"[^a-z0-9]+", "-", input_str.lower()).strip("-")[:max_len]
    slug = re.sub(r"-+$", "", slug)
    return slug or "no-subject"


def random_suffix() -> str:
    """Eight hex chars (matches Worker randomSuffix)."""
    return secrets.token_hex(4)
