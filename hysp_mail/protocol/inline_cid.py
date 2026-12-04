"""Shared CID reference parsing for HTML embed and frontend resolution."""

from __future__ import annotations

import re

# Quoted: src="cid:..." or src='cid:...'
_CID_SRC_QUOTED_RE = re.compile(
    r"""(?P<attr>\bsrc\s*=\s*)(?P<quote>["'])(?P<url>cid:[^"']+)(?P=quote)""",
    re.IGNORECASE,
)

# Unquoted: src=cid:xxx (token ends at whitespace or >)
_CID_SRC_UNQUOTED_RE = re.compile(
    r"""(?P<attr>\bsrc\s*=\s*)(?P<url>cid:[^\s>]+)""",
    re.IGNORECASE,
)


def normalize_content_id(raw: str | None) -> str | None:
    """Normalize a Content-ID or cid: URL reference for map lookup."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    if s.lower().startswith("cid:"):
        s = s[4:]
    if s.startswith("<") and s.endswith(">"):
        s = s[1:-1]
    s = s.strip()
    return s.lower() if s else None


def iter_cid_src_matches(html: str):
    """Yield regex matches for cid: img src attributes (quoted matches first)."""
    seen_spans: set[tuple[int, int]] = set()
    for pattern in (_CID_SRC_QUOTED_RE, _CID_SRC_UNQUOTED_RE):
        for match in pattern.finditer(html):
            span = match.span()
            if span in seen_spans:
                continue
            # Skip unquoted match overlapping a quoted match.
            if any(s < span[1] and e > span[0] for s, e in seen_spans):
                continue
            seen_spans.add(span)
            yield match


_DATA_IMAGE_SRC_RE = re.compile(r"data:image/[^;]+;base64,", re.IGNORECASE)


def html_has_embedded_data_images(html: str) -> bool:
    """True when HTML contains inline images as ``data:`` URLs (e.g. sender-native embeds)."""
    return bool(_DATA_IMAGE_SRC_RE.search(html))


def extract_cid_refs_from_html(html: str) -> list[str]:
    """Return normalized Content-IDs referenced in HTML, unique, in first-seen order."""
    seen: set[str] = set()
    out: list[str] = []
    for match in iter_cid_src_matches(html):
        norm = normalize_content_id(match.group("url"))
        if norm is None or norm in seen:
            continue
        seen.add(norm)
        out.append(norm)
    return out
