"""Tests for R2 path sanitization (mirrors bizs-email-worker)."""

from __future__ import annotations

import re

from hysp_mail.protocol.path_sanitize import kebab_slug, random_suffix, sanitize_path_segment


def test_sanitize_path_segment_email():
    assert sanitize_path_segment("sender@example.com", 48) == "sender_at_example.com"


def test_sanitize_path_segment_strips_slashes():
    assert "/" not in sanitize_path_segment("a/b@c.com", 48)


def test_kebab_slug_subject():
    assert kebab_slug("Re: Project Alpha!", 40) == "re-project-alpha"


def test_kebab_slug_empty():
    assert kebab_slug("!!!", 40) == "no-subject"


def test_random_suffix_hex():
    assert re.fullmatch(r"[0-9a-f]{8}", random_suffix())
