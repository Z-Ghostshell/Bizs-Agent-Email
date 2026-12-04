"""Hysp LLM router via OpenAI-compatible chat completions (single client for all model IDs)."""

import logging
import os
import tempfile
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from openai import OpenAI
from openai.types.chat import ChatCompletion
from pydantic import BaseModel, ValidationError

from hysp_llm_router_client.json_parsing import parse_json_response

logger = logging.getLogger(__name__)

_client: OpenAI | None = None

ResponseMethod = Literal["stream", "create", "parse"]


@dataclass(frozen=True, slots=True)
class ChatResponseEvent:
    """Safe response-only details from one completed provider response."""

    method: ResponseMethod
    content: str | None
    parsed: dict[str, Any] | BaseModel | None = None
    response_id: str | None = None
    response_model: str | None = None
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    parse_error: str | None = None


ChatResponseCallback = Callable[[ChatResponseEvent], None]

CONTENT_FILTER_FINISH_REASON = "content_filter"


class ContentFilteredError(ValueError):
    """The provider's content filter stopped the response; the output is partial.

    Retrying the same input gets filtered again, so callers should not retry.
    ``partial_content`` is everything streamed before the filter cut, and
    ``filter_results`` is the provider category map when the response included one.
    """

    def __init__(
        self,
        model_id: str,
        partial_chars: int,
        partial_content: str | None = None,
        filter_results: dict[str, Any] | None = None,
    ):
        super().__init__(f"Provider content filter stopped the {model_id} response after {partial_chars} characters")
        self.model_id = model_id
        self.partial_chars = partial_chars
        self.partial_content = partial_content or ""
        self.filter_results = filter_results


def _last_response_debug_file(prefix: str) -> str:
    return f"{tempfile.gettempdir()}/{prefix}_{uuid.uuid4()}.txt"


def _write_debug_file(prefix: str, content: str, success_message: str) -> None:
    """Write a verbose-mode debug file, without letting I/O errors break the call."""
    path = _last_response_debug_file(prefix)
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    except OSError as e:
        logger.warning("Could not write debug file %s: %s", path, e)
        return
    logger.info("%s, debug file %s", success_message, path)


def get_hysp_openai_client() -> OpenAI:
    """Lazy singleton OpenAI client for POST {HYSP_LLM_ROUTER_BASE_URL}/v1/chat/completions.

    ``HYSP_LLM_ROUTER_BASE_URL`` is the router origin (scheme + host), not a protocol
    path. The OpenAI SDK is given ``{origin}/v1`` so it calls ``/v1/chat/completions``.
    """
    global _client
    if _client is not None:
        return _client
    base = (os.getenv("HYSP_LLM_ROUTER_BASE_URL") or "").strip()
    key = (os.getenv("HYSP_LLM_ROUTER_API_KEY") or "").strip()
    if not base:
        raise ValueError("HYSP_LLM_ROUTER_BASE_URL is not set")
    if not key:
        raise ValueError("HYSP_LLM_ROUTER_API_KEY is not set")
    _client = OpenAI(base_url=f"{base.rstrip('/')}/v1", api_key=key)
    return _client


def count_tokens(model_id: str, content: str, verbose: bool = False) -> int | None:  # noqa: ARG001
    """Token counting not implemented for Hysp path; API-compatible stub."""
    return None


def _optional_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _response_event(
    method: ResponseMethod,
    *,
    content: str | None,
    response: Any = None,
    parsed: dict[str, Any] | BaseModel | None = None,
    parse_error: str | None = None,
    finish_reason: str | None = None,
) -> ChatResponseEvent:
    usage = getattr(response, "usage", None)
    return ChatResponseEvent(
        method=method,
        content=content,
        parsed=parsed,
        response_id=getattr(response, "id", None),
        response_model=getattr(response, "model", None),
        finish_reason=finish_reason or _finish_reason(response),
        prompt_tokens=_optional_int(getattr(usage, "prompt_tokens", None)),
        completion_tokens=_optional_int(getattr(usage, "completion_tokens", None)),
        total_tokens=_optional_int(getattr(usage, "total_tokens", None)),
        parse_error=parse_error,
    )


def _finish_reason(response: Any) -> str | None:
    choices = getattr(response, "choices", None)
    choice = choices[0] if choices else None
    return getattr(choice, "finish_reason", None)


def _content_filter_results(response: Any) -> dict[str, Any] | None:
    """Provider category map, when the chunk or message carried one."""
    if response is None:
        return None
    candidates: list[Any] = list(getattr(response, "choices", None) or [])
    candidates.append(response)
    for candidate in candidates:
        if candidate is None:
            continue
        direct = getattr(candidate, "content_filter_results", None)
        if isinstance(direct, dict):
            return direct
        extra = getattr(candidate, "model_extra", None) or {}
        if isinstance(extra, dict) and isinstance(extra.get("content_filter_results"), dict):
            return extra["content_filter_results"]
    return None


def _raise_if_content_filtered(
    model_id: str,
    finish_reason: str | None,
    content: str | None,
    *,
    response: Any = None,
) -> None:
    if finish_reason != CONTENT_FILTER_FINISH_REASON:
        return
    results = _content_filter_results(response)
    if results:
        logger.warning("Content filter stopped %s after %s characters: %s", model_id, len(content or ""), results)
    raise ContentFilteredError(model_id, len(content or ""), partial_content=content, filter_results=results)


def _emit_response(callback: ChatResponseCallback | None, event: ChatResponseEvent) -> None:
    if callback is None:
        return
    try:
        callback(event)
    except Exception as exc:  # noqa: BLE001 — response telemetry must never break generation
        logger.warning("Failed to handle chat response event: %s", type(exc).__name__)


def _parse_error_category(error: Exception) -> str:
    if isinstance(error, ValidationError):
        return "validation_error"
    return "invalid_json"


def _record_token_usage(usage_tracker: Any, response: Any) -> None:
    """Record prompt/completion/total tokens from a response onto *usage_tracker*.

    *usage_tracker* is any object exposing ``record_usage(key, processed=...)``
    (e.g. a caller's ``Usage``). Keys used: ``token`` (total), ``output_char``
    is left to callers. Silently no-ops when the tracker or usage is absent so
    this never breaks a generation call.
    """
    if usage_tracker is None:
        return
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    try:
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
        total = int(getattr(usage, "total_tokens", 0) or 0) or (prompt + completion)
        if total > 0:
            usage_tracker.record_usage("token", processed=total)
    except Exception:  # noqa: BLE001 — usage telemetry must never break generation
        logger.warning("Failed to record token usage", exc_info=True)


def build_chat_completion_messages(
    messages: list[dict[str, str]],
    images: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Merge text messages with optional vision parts (OpenAI multimodal shape)."""
    if not images:
        return [{"role": m["role"], "content": m["content"]} for m in messages]

    images_by_idx: dict[int, list[dict[str, str]]] = defaultdict(list)
    last_user_idx = -1
    for i, msg in enumerate(messages):
        if msg["role"] == "user":
            last_user_idx = i

    for img in images:
        idx_raw = img.get("message_index", -1)
        msg_idx = last_user_idx if idx_raw == -1 else int(idx_raw)
        if msg_idx < 0 or msg_idx >= len(messages):
            msg_idx = last_user_idx if last_user_idx >= 0 else len(messages) - 1
        images_by_idx[msg_idx].append(
            {
                "data": img["data"],
                "mime_type": img.get("mime_type", "image/png"),
            }
        )

    out: list[dict[str, Any]] = []
    for i, msg in enumerate(messages):
        parts_list = images_by_idx.get(i, [])
        if not parts_list:
            out.append({"role": msg["role"], "content": msg["content"]})
            continue
        parts: list[dict[str, Any]] = []
        for im in parts_list:
            url = f"data:{im['mime_type']};base64,{im['data']}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
        parts.append({"type": "text", "text": msg["content"]})
        out.append({"role": msg["role"], "content": parts})
    return out


def _reasoning_effort_param(model_id: str, thinking_level: str | None) -> str | None:
    """Map thinking_level onto OpenAI reasoning_effort. Gemini callers are unchanged."""
    level = (thinking_level or "").strip()
    if not level:
        return None
    mid = (model_id or "").strip().lower()
    if mid.startswith("gpt-image"):
        return None
    if mid.startswith(("gpt-", "o1", "o3", "o4")):
        return level
    return None


def _validate_api_params(api_params: dict[str, Any], model_id: str) -> None:
    api_params.pop("top_k", None)
    if "top_p" in api_params and api_params["top_p"] is None:
        del api_params["top_p"]
    if model_id.startswith("gpt"):
        if api_params.get("top_p") is not None:
            logger.warning("OpenAI model id prefix gpt: forcing top_p=1.0 for compatibility")
            api_params["top_p"] = 1.0
        if api_params.get("temperature") is not None:
            logger.warning("OpenAI model id prefix gpt: forcing temperature=1 for compatibility")
            api_params["temperature"] = 1.0


def call_llm(
    model_id: str,
    messages: list[dict[str, str]],
    temperature: float | None,
    max_output_tokens: int | None = None,
    top_p: float | None = None,
    top_k: int | None = None,  # noqa: ARG001
    thinking_level: str | None = None,
    structured_output: str | type[BaseModel] | None = None,
    use_stream: bool = False,
    on_chunk: Callable[[str], None] | None = None,
    images: list[Any] | None = None,
    verbose: bool = False,
    on_response: ChatResponseCallback | None = None,
    raise_on_content_filter: bool = False,
    **kwargs: Any,
) -> str | dict[str, Any] | BaseModel:
    """Chat completion through Hysp OpenAI-compatible API.

    ``raise_on_content_filter`` raises :class:`ContentFilteredError` when the
    provider's content filter cuts the response. Otherwise the partial output is
    parsed like any other response.
    """
    usage_tracker = kwargs.get("usage_tracker")  # optional caller Usage-like object

    oc = get_hysp_openai_client()

    normalized_images: list[dict[str, Any]] | None = None
    if images:
        normalized_images = []
        for img in images:
            if isinstance(img, dict):
                normalized_images.append(img)
            elif hasattr(img, "model_dump"):
                normalized_images.append(img.model_dump())
            else:
                raise ValueError(f"Invalid image input type: {type(img)}")

    openai_messages = build_chat_completion_messages(messages, normalized_images)

    if verbose:
        logger.info(
            "Hysp chat completion model=%s temperature=%s max_output_tokens=%s top_p=%s stream=%s images=%s",
            model_id,
            temperature,
            max_output_tokens,
            top_p,
            use_stream,
            len(normalized_images or []),
        )

    api_params: dict[str, Any] = {
        "model": model_id,
        "messages": openai_messages,
        "frequency_penalty": 0.0,
        "presence_penalty": 0.0,
    }
    if temperature is not None:
        api_params["temperature"] = temperature
    if top_p is not None:
        api_params["top_p"] = top_p
    _validate_api_params(api_params, model_id)

    if max_output_tokens is not None:
        api_params["max_completion_tokens"] = max_output_tokens
    effort = _reasoning_effort_param(model_id, thinking_level)
    if effort:
        api_params["reasoning_effort"] = effort

    try:
        if use_stream:
            api_params["stream"] = True
            stream = oc.chat.completions.create(**api_params)
            full_response = ""
            final_chunk = None
            # Azure can end the stream with an empty-choices annotation chunk,
            # so the finish reason and any filter categories must be kept from
            # whichever chunk carried them.
            stream_finish_reason: str | None = None
            reason_chunk = None
            for chunk in stream:
                final_chunk = chunk
                choices = getattr(chunk, "choices", None)
                choice = choices[0] if choices else None
                finish_reason = getattr(choice, "finish_reason", None)
                if finish_reason:
                    stream_finish_reason = finish_reason
                    reason_chunk = chunk
                delta = getattr(choice, "delta", None) if choice is not None else None
                piece = getattr(delta, "content", None) if delta is not None else None
                if piece is not None:
                    full_response += piece
                    if on_chunk:
                        on_chunk(piece)

            if raise_on_content_filter and stream_finish_reason == CONTENT_FILTER_FINISH_REASON:
                _emit_response(
                    on_response,
                    _response_event("stream", content=full_response, response=final_chunk, finish_reason=stream_finish_reason),
                )
                _raise_if_content_filtered(model_id, stream_finish_reason, full_response, response=reason_chunk)

            try:
                if structured_output in ("JSON", "json"):
                    result = parse_json_response(full_response)
                elif structured_output is not None and (
                    (isinstance(structured_output, type) and issubclass(structured_output, BaseModel)) or hasattr(structured_output, "model_validate")
                ):
                    json_data = parse_json_response(full_response, schema_model=structured_output)
                    result = structured_output.model_validate(json_data)
                else:
                    result = full_response
            except Exception as e:
                _emit_response(
                    on_response,
                    _response_event(
                        "stream",
                        content=full_response,
                        response=final_chunk,
                        parse_error=_parse_error_category(e),
                        finish_reason=stream_finish_reason,
                    ),
                )
                raise
            _emit_response(
                on_response,
                _response_event(
                    "stream",
                    content=full_response,
                    response=final_chunk,
                    parsed=result if not isinstance(result, str) else None,
                    finish_reason=stream_finish_reason,
                ),
            )
            return result

        wants_pydantic = structured_output is not None and (
            (isinstance(structured_output, type) and issubclass(structured_output, BaseModel)) or hasattr(structured_output, "model_validate")
        )

        if wants_pydantic and structured_output not in ("JSON", "json"):
            parse_params = {**api_params, "response_format": structured_output}
            raw_response = None
            try:
                raw_response = oc.chat.completions.with_raw_response.parse(**parse_params)
                response = raw_response.parse()
                message = response.choices[0].message if response.choices else None
                response_text = getattr(message, "content", None)
                parsed_result = getattr(message, "parsed", None)
                _record_token_usage(usage_tracker, response)
                _emit_response(
                    on_response,
                    _response_event("parse", content=response_text, response=response, parsed=parsed_result),
                )
                if parsed_result is not None:
                    if verbose:
                        _write_debug_file("hysp_parse_response", str(parsed_result), "Hysp structured parse succeeded")
                    return parsed_result
                logger.warning("Hysp parse returned empty parsed field; falling back to JSON text path")
            except Exception as e:
                if raw_response is not None:
                    try:
                        response = raw_response.parse(to=ChatCompletion)
                        message = response.choices[0].message if response.choices else None
                        _record_token_usage(usage_tracker, response)
                        _emit_response(
                            on_response,
                            _response_event(
                                "parse",
                                content=getattr(message, "content", None),
                                response=response,
                                parse_error=_parse_error_category(e),
                            ),
                        )
                    except Exception:
                        pass
                logger.warning("Hysp chat.completions.parse failed (%s); falling back to JSON extraction", type(e).__name__)

            api_create = {k: v for k, v in api_params.items() if k != "response_format"}
            response = oc.chat.completions.create(**api_create)
            if not response.choices or response.choices[0].message.content is None:
                _emit_response(on_response, _response_event("create", content=None, response=response))
                if raise_on_content_filter:
                    _raise_if_content_filtered(model_id, _finish_reason(response), None, response=response)
                raise ValueError("Hysp API returned empty message content")
            _record_token_usage(usage_tracker, response)
            response_text = response.choices[0].message.content
            if raise_on_content_filter and _finish_reason(response) == CONTENT_FILTER_FINISH_REASON:
                _emit_response(on_response, _response_event("create", content=response_text, response=response))
                _raise_if_content_filtered(model_id, CONTENT_FILTER_FINISH_REASON, response_text, response=response)
            try:
                json_data = parse_json_response(response_text, schema_model=structured_output)
                parsed_result = structured_output.model_validate(json_data)
            except Exception as e:
                _emit_response(
                    on_response,
                    _response_event(
                        "create",
                        content=response_text,
                        response=response,
                        parse_error=_parse_error_category(e),
                    ),
                )
                raise
            _emit_response(
                on_response,
                _response_event("create", content=response_text, response=response, parsed=parsed_result),
            )
            return parsed_result

        response = oc.chat.completions.create(**api_params)
        if not response.choices or response.choices[0].message.content is None:
            _emit_response(on_response, _response_event("create", content=None, response=response))
            if raise_on_content_filter:
                _raise_if_content_filtered(model_id, _finish_reason(response), None, response=response)
            raise ValueError("Hysp API returned empty message content")
        _record_token_usage(usage_tracker, response)
        response_text = response.choices[0].message.content
        if raise_on_content_filter and _finish_reason(response) == CONTENT_FILTER_FINISH_REASON:
            _emit_response(on_response, _response_event("create", content=response_text, response=response))
            _raise_if_content_filtered(model_id, CONTENT_FILTER_FINISH_REASON, response_text, response=response)

        if verbose:
            _write_debug_file("hysp_chat_response", response_text, "Hysp chat response written")

        if structured_output in ("JSON", "json"):
            try:
                parsed_result = parse_json_response(response_text)
            except Exception as e:
                _emit_response(
                    on_response,
                    _response_event(
                        "create",
                        content=response_text,
                        response=response,
                        parse_error=_parse_error_category(e),
                    ),
                )
                raise
            _emit_response(
                on_response,
                _response_event("create", content=response_text, response=response, parsed=parsed_result),
            )
            return parsed_result
        _emit_response(on_response, _response_event("create", content=response_text, response=response))
        return response_text

    except Exception as e:
        logger.error("Hysp chat completion error: %s", e)
        raise
