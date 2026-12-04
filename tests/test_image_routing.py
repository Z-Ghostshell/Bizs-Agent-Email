"""Tests for image_routing (classify + vision describe)."""

from __future__ import annotations

from unittest.mock import patch

from hysp_mail.rules.capabilities.image_routing import (
    ImageReadRoute,
    classify_image_route,
    describe_image,
)


@patch("hysp_mail.rules.capabilities.image_routing.call_llm")
def test_classify_image_route_parses_structured(mock_llm):
    mock_llm.return_value = ImageReadRoute(image_kind="document", reasoning="text-heavy scan")
    route, fallback, elapsed_ms = classify_image_route(
        b"\x89PNG",
        "image/png",
        model_id="gpt-5.4-mini",
        timeout_s=60,
    )
    assert route.image_kind == "document"
    assert route.reasoning == "text-heavy scan"
    assert fallback is False
    assert elapsed_ms >= 0
    assert mock_llm.call_args.kwargs["structured_output"] is ImageReadRoute
    messages = mock_llm.call_args.kwargs["messages"]
    assert messages[0]["role"] == "system"
    assert "document" in messages[0]["content"]
    assert messages[1]["content"].strip() == "Classify this image."


@patch("hysp_mail.rules.capabilities.image_routing.call_llm")
def test_classify_image_route_fallback_on_error(mock_llm):
    mock_llm.side_effect = ValueError("router down")
    route, fallback, elapsed_ms = classify_image_route(
        b"\x89PNG",
        "image/png",
        model_id="gpt-5.4-mini",
        timeout_s=60,
    )
    assert route.image_kind == "document"
    assert fallback is True
    assert elapsed_ms >= 0


@patch("hysp_mail.rules.capabilities.image_routing.call_llm")
def test_describe_image_truncates(mock_llm):
    mock_llm.return_value = "x" * 50
    text, elapsed_ms = describe_image(
        b"\x89PNG",
        "image/png",
        model_id="gpt-5.4",
        timeout_s=120,
        max_chars=20,
        rule_prompt="match invoices",
    )
    assert text.endswith("[content truncated]")
    assert len(text) > 20
    assert elapsed_ms >= 0
    user_msg = mock_llm.call_args.kwargs["messages"][0]["content"]
    assert "match invoices" in user_msg


@patch("hysp_mail.rules.capabilities.image_routing.call_llm")
def test_describe_image_empty_rule_prompt_uses_english(mock_llm):
    mock_llm.return_value = "A desk with a laptop."
    describe_image(
        b"\x89PNG",
        "image/png",
        model_id="gpt-5.4",
        timeout_s=120,
        max_chars=200,
        rule_prompt="",
    )
    user_msg = mock_llm.call_args.kwargs["messages"][0]["content"]
    assert "Write your description in English." in user_msg


@patch("hysp_mail.rules.capabilities.image_routing._call_with_timeout")
def test_classify_image_route_timeout_fallback(mock_timeout):
    mock_timeout.side_effect = TimeoutError("timed out")
    route, fallback, _ = classify_image_route(
        b"\x89PNG",
        "image/png",
        model_id="gpt-5.4-mini",
        timeout_s=1,
    )
    assert route.image_kind == "document"
    assert fallback is True
