"""JSON extraction and repair for LLM chat responses (markdown fences, json-repair, optional LLM repair)."""

import json
import logging
import os
import tempfile
import uuid
from collections.abc import Callable
from typing import Any

import json_repair

logger = logging.getLogger(__name__)

LLMRepairFn = Callable[[str, str | None], str | None]

# Opt-in debug dumps. These previously ran unconditionally on every call —
# including the success path — writing a uniquely-named file to the temp dir that
# nothing ever removed, so long-running workers filled the disk and leaked LLM
# content to disk in plaintext. Off by default; set to 1/true/yes/on to enable.
_DUMP_ENV_VAR = "HYSP_LLM_ROUTER_DUMP_JSON"


def json_dumps_enabled() -> bool:
    """Whether debug JSON dumps are enabled (opt-in via env var)."""
    return os.getenv(_DUMP_ENV_VAR, "").strip().lower() in ("1", "true", "yes", "on")


def unique_json_file_name(key: str) -> str:
    """Generate a unique JSON file name."""
    tmp_folder = tempfile.gettempdir()
    return f"{tmp_folder}/{key}_{uuid.uuid4()}.json"


def dump_json_content(json_content: str, file_name: str):
    """Dump the JSON content to a file for debugging."""
    with open(file_name, "w", encoding="utf-8") as f:
        f.write(json_content)


def maybe_dump_json(json_content: str, key: str) -> str | None:
    """Dump `json_content` for debugging when dumps are enabled.

    Returns the file path when a dump was written, else None. Callers must treat
    None as "no file" and keep their log messages readable in that case.
    """
    if not json_dumps_enabled():
        return None
    file_name = unique_json_file_name(key)
    try:
        dump_json_content(json_content, file_name)
    except OSError as e:
        # Debug aid must never break the caller (e.g. read-only or full disk).
        logger.warning("JSON_PARSE: could not write debug dump %s: %s", file_name, e)
        return None
    return file_name


def get_schema_str(schema_model: type | None) -> str | None:
    """
    Extract JSON schema string from a Pydantic BaseModel if provided.

    Args:
        schema_model: Optional type that may be a Pydantic BaseModel

    Returns:
        JSON schema string if schema_model is a valid BaseModel, None otherwise
    """
    if schema_model is None:
        return None

    try:
        if hasattr(schema_model, "model_json_schema"):
            schema_dict = schema_model.model_json_schema()
            return json.dumps(schema_dict, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.warning(f"Failed to extract schema from model: {e}")

    return None


def strip_markdown_code_blocks(text: str) -> str:
    """Remove markdown code block markers from text."""
    text = text.strip()
    if text.startswith("```json"):
        text = text[7:]
    elif text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    return text.strip()


def try_json_repair_lib(json_content: str) -> dict[str, Any] | None:
    """
    Try to repair and parse JSON using json_repair library.

    Args:
        json_content: JSON string to repair

    Returns:
        Parsed JSON dict if successful, None otherwise
    """
    try:
        result = json_repair.loads(json_content)
        if isinstance(result, dict):
            logger.info("JSON_REPAIR_LIB: Successfully repaired and parsed JSON")
            return result
        logger.warning(f"JSON_REPAIR_LIB: Result is not a dict: {type(result)}")
        return None
    except Exception as e:
        logger.warning(f"JSON_REPAIR_LIB: Failed to repair: {e}")
        return None


def parse_json_response(
    response_text: str,
    schema_model: type | None = None,
    llm_repair_fn: LLMRepairFn | None = None,
) -> dict[str, Any]:
    """
    Parse JSON from a text response with multi-level fallback repair.

    Parsing strategy:
    1. Try standard json.loads after stripping markdown
    2. Try json_repair library for programmatic repair
    3. Use LLM to repair (if llm_repair_fn provided), then try json_repair on LLM output
    4. If all fail, raise ValueError

    Args:
        response_text: The raw response text that may contain JSON
        schema_model: Optional Pydantic BaseModel class to provide schema for LLM repair
        llm_repair_fn: Optional function to repair JSON using an LLM.
                       Signature: (malformed_json: str, schema_str: str | None) -> str | None

    Returns:
        Parsed JSON as a dictionary

    Raises:
        ValueError: If JSON cannot be parsed from the response
    """
    cleaned_text = strip_markdown_code_blocks(response_text)

    json_start = cleaned_text.find("{")
    json_end = cleaned_text.rfind("}") + 1

    if json_start == -1:
        logger.error(f"No valid JSON found in response: \n\n====\n\n{response_text}\n\n====\n\n")
        raise ValueError("No valid JSON found in response")

    if json_end == 0:
        logger.warning("JSON_PARSE: Response appears truncated (found '{' but no '}'), will attempt repair")
        json_content = cleaned_text[json_start:]
    else:
        json_content = cleaned_text[json_start:json_end]

    try:
        json_data = json.loads(json_content)
        maybe_dump_json(json_content, "valid_json_content")
        logger.debug("JSON_PARSE: Standard parsing succeeded")
        return json_data
    except json.JSONDecodeError as initial_error:
        logger.warning(f"JSON_PARSE: Standard parsing failed: {initial_error}")

    logger.info("JSON_PARSE: Attempting json_repair library...")
    repaired_by_lib = try_json_repair_lib(json_content)
    if repaired_by_lib is not None:
        maybe_dump_json(json.dumps(repaired_by_lib, ensure_ascii=False, indent=2), "json_repair_lib_result")
        logger.info("JSON_PARSE: json_repair library succeeded")
        return repaired_by_lib

    if llm_repair_fn is not None:
        logger.info("JSON_PARSE: Attempting LLM repair...")
        schema_str = get_schema_str(schema_model)
        llm_repaired_json = llm_repair_fn(json_content, schema_str)

        if llm_repaired_json:
            try:
                json_data = json.loads(llm_repaired_json)
                maybe_dump_json(llm_repaired_json, "llm_repaired_json_content")
                logger.info("JSON_PARSE: LLM repair + standard parsing succeeded")
                return json_data
            except json.JSONDecodeError as llm_parse_error:
                logger.warning(f"JSON_PARSE: LLM output still invalid: {llm_parse_error}")

            logger.info("JSON_PARSE: Attempting json_repair library on LLM output...")
            repaired_by_lib_after_llm = try_json_repair_lib(llm_repaired_json)
            if repaired_by_lib_after_llm is not None:
                maybe_dump_json(json.dumps(repaired_by_lib_after_llm, ensure_ascii=False, indent=2), "llm_then_json_repair_lib_result")
                logger.info("JSON_PARSE: LLM + json_repair library succeeded")
                return repaired_by_lib_after_llm

    # Failure path: the dump is genuinely useful here, so mention how to get it.
    file_name = maybe_dump_json(json_content, "invalid_json_content")
    if file_name:
        logger.error("JSON_PARSE: All repair attempts failed, dumped original to %s", file_name)
        raise ValueError(f"Invalid JSON in response after all repair attempts, dumped to {file_name}")
    logger.error("JSON_PARSE: All repair attempts failed (set %s=1 to dump the raw response)", _DUMP_ENV_VAR)
    raise ValueError("Invalid JSON in response after all repair attempts")
