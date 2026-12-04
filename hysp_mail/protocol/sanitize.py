"""Sanitize untrusted email HTML fragments for API output and forwarding."""

from __future__ import annotations

from copy import deepcopy

import nh3

# nh3's default tags cover typical HTML email structures; add style/font for newsletters.
_EMAIL_EXTRA_TAGS: frozenset[str] = frozenset({"style", "font"})

# Strip everything inside <script>; keep <style> as parsed (not HTML-escaped).
_CLEAN_CONTENT_TAGS: frozenset[str] = frozenset({"script"})

# URL schemes allowed in href / src / etc. (http kept for legacy image URLs; frontend CSP may restrict display.)
_EMAIL_URL_SCHEMES: frozenset[str] = frozenset({"http", "https", "mailto", "cid", "data"})


def _email_attributes() -> dict[str, set[str]]:
    attrs = deepcopy(nh3.ALLOWED_ATTRIBUTES)
    attrs["font"] = {"face", "size", "color", "style", "class"}
    attrs["style"] = {"type", "media"}
    # Do not add "rel" to <a> — nh3 panics if rel is user-configurable while link_rel is set.
    attrs["a"].update({"target", "name", "title"})

    common = {
        "style",
        "class",
        "id",
        "dir",
        "lang",
        "title",
        "bgcolor",
        "width",
        "height",
        "align",
        "valign",
        "border",
    }
    for tag in (
        "p",
        "div",
        "span",
        "td",
        "th",
        "table",
        "tr",
        "tbody",
        "thead",
        "tfoot",
        "caption",
        "img",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "ul",
        "ol",
        "li",
        "pre",
        "code",
        "main",
        "section",
        "article",
        "header",
        "footer",
        "nav",
        "center",
    ):
        attrs.setdefault(tag, set()).update(common)

    attrs["table"].update({"cellpadding", "cellspacing", "border", "width", "bgcolor", "align"})
    attrs["img"].update({"style", "class", "border"})
    attrs["a"].update({"style", "class"})

    return attrs


_EMAIL_TAGS: frozenset[str] = frozenset({*nh3.ALLOWED_TAGS, *_EMAIL_EXTRA_TAGS})
_EMAIL_ATTRS: dict[str, set[str]] = _email_attributes()


def sanitize_email_html(html: str) -> str:
    """Return a sanitized HTML fragment suitable for embedding in a mail viewer.

    Strips scripts, iframes, event handlers, and dangerous URL schemes while preserving
    typical marketing-email layout (tables, inline CSS, embedded ``<style>`` blocks).
    """
    return nh3.clean(
        html,
        tags=set(_EMAIL_TAGS),
        clean_content_tags=set(_CLEAN_CONTENT_TAGS),
        attributes=_EMAIL_ATTRS,
        url_schemes=set(_EMAIL_URL_SCHEMES),
    )
