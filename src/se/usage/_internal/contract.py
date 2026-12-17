"""Usage-observability contract: ``usage-record/1`` and ``usage-summary/1``.

This module is the single source of truth for the JSON shape of the usage
ledger (#157).  The two JSON Schema constants are plain Python mappings so the
contract can be shipped without a schema-generator dependency; the validator
below enforces the JSON-Schema subset those constants use (``type`` /
``const`` / ``enum`` / ``required`` / ``properties`` / ``additionalProperties``
/ ``minimum`` / ``items`` / ``anyOf``).

Design constraints (D-105 / D-107):

- Only aggregate, allow-listed scalars are part of a record: never prompts,
  stdout/stderr, tool arguments or tool results.  ``additionalProperties`` is
  ``false`` everywhere, so an unexpected key is a contract violation.
- Token buckets are non-negative integers; ``input`` is the *uncached* input
  (Anthropic ``input_tokens``; OpenAI ``prompt_tokens - cached_tokens``;
  pi ``input``; DSH ``inputTokens``) and ``total`` is the sum of the four
  buckets.
- ``status`` is ``reported`` only when an executor/harness actually supplied a
  usage report; an execution with no usable report is recorded as
  ``unavailable`` and excluded from token/cost/tool totals by the summariser.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

USAGE_RECORD_SCHEMA_VERSION = "usage-record/1"
USAGE_SUMMARY_SCHEMA_VERSION = "usage-summary/1"

#: Closed vocabularies of the contract (also mirrored in the JSON Schemas).
USAGE_EXECUTORS = ("cli", "direct")
USAGE_STATUSES = ("reported", "unavailable")
USAGE_REPORTERS = ("claude", "pi", "dsh", "anthropic", "openai", "none")
USAGE_ERROR_CODES = (
    "timeout",
    "interrupted",
    "exit_nonzero",
    "executor_error",
    "contract",
    "provider_retryable",
    "provider_fatal",
    "provider_timeout",
    "provider_contract",
)

_NONNEG_INT: dict[str, Any] = {"type": "integer", "minimum": 0}
_TOKENS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["input", "output", "cache_read", "cache_write", "total"],
    "properties": {
        "input": _NONNEG_INT,
        "output": _NONNEG_INT,
        "cache_read": _NONNEG_INT,
        "cache_write": _NONNEG_INT,
        "total": _NONNEG_INT,
    },
}
_COST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["usd", "source"],
    "properties": {
        "usd": {"type": ["number", "null"], "minimum": 0},
        "source": {"enum": ["reported", "none"]},
    },
}
_TOOL_CALLS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["total", "errors", "by_name"],
    "properties": {
        "total": _NONNEG_INT,
        "errors": _NONNEG_INT,
        "by_name": {
            "type": "object",
            "additionalProperties": {"type": "integer", "minimum": 0},
        },
    },
}

USAGE_RECORD_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "usage-record/1",
    "title": "SE usage record (usage-record/1)",
    "description": "One execution's aggregate usage: tokens, reported cost, requests, tool calls and duration.",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema_version",
        "run_id",
        "seq",
        "recorded_at",
        "ticket",
        "task_id",
        "attempt",
        "node",
        "kind",
        "role",
        "executor",
        "harness",
        "status",
        "reporter",
        "model",
        "tokens",
        "cost",
        "requests",
        "tool_calls",
        "duration_ms",
        "error_code",
    ],
    "properties": {
        "schema_version": {"const": USAGE_RECORD_SCHEMA_VERSION},
        "run_id": {"type": "string", "minLength": 1},
        "seq": {"type": "integer", "minimum": 1},
        "recorded_at": {"type": "string", "minLength": 1},
        "ticket": {"type": "string", "minLength": 1},
        "task_id": {"type": "string", "minLength": 1},
        "attempt": {"type": "integer", "minimum": 1},
        "node": {"type": "string", "minLength": 1},
        "kind": {"type": "string", "minLength": 1},
        "role": {"type": "string", "minLength": 1},
        "executor": {"enum": list(USAGE_EXECUTORS)},
        "harness": {"type": ["string", "null"], "minLength": 1},
        "status": {"enum": list(USAGE_STATUSES)},
        "reporter": {"enum": list(USAGE_REPORTERS)},
        "model": {"type": ["string", "null"], "minLength": 1},
        "tokens": _TOKENS_SCHEMA,
        "cost": _COST_SCHEMA,
        "requests": {"type": ["integer", "null"], "minimum": 0},
        "tool_calls": {"anyOf": [{"type": "null"}, _TOOL_CALLS_SCHEMA]},
        "duration_ms": _NONNEG_INT,
        "error_code": {"enum": [None, *USAGE_ERROR_CODES]},
    },
}

_BUCKET_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "records",
        "reported",
        "unavailable",
        "tokens",
        "cost_usd",
        "cost_known_records",
        "cost_complete",
        "requests",
        "requests_known_records",
        "tool_calls",
        "tool_calls_known_records",
        "duration_ms",
    ],
    "properties": {
        "records": _NONNEG_INT,
        "reported": _NONNEG_INT,
        "unavailable": _NONNEG_INT,
        "tokens": _TOKENS_SCHEMA,
        "cost_usd": {"type": ["number", "null"], "minimum": 0},
        "cost_known_records": _NONNEG_INT,
        "cost_complete": {"type": "boolean"},
        "requests": _NONNEG_INT,
        "requests_known_records": _NONNEG_INT,
        "tool_calls": {
            "type": "object",
            "additionalProperties": False,
            "required": ["total", "errors", "by_name"],
            "properties": {
                "total": _NONNEG_INT,
                "errors": _NONNEG_INT,
                "by_name": {
                    "type": "object",
                    "additionalProperties": {"type": "integer", "minimum": 0},
                },
            },
        },
        "tool_calls_known_records": _NONNEG_INT,
        "duration_ms": _NONNEG_INT,
    },
}

_TICKET_ROW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "ticket",
        "task_id",
        "attempt",
        "node",
        "kind",
        "role",
        "executor",
        "harness",
        "reporter",
        "status",
        "model",
        "tokens",
        "cost_usd",
        "cost_source",
        "requests",
        "tool_calls",
        "tool_call_errors",
        "duration_ms",
        "error_code",
        "recorded_at",
    ],
    "properties": {
        "ticket": {"type": "string"},
        "task_id": {"type": "string"},
        "attempt": {"type": "integer", "minimum": 1},
        "node": {"type": "string"},
        "kind": {"type": "string"},
        "role": {"type": "string"},
        "executor": {"enum": list(USAGE_EXECUTORS)},
        "harness": {"type": ["string", "null"]},
        "reporter": {"enum": list(USAGE_REPORTERS)},
        "status": {"enum": list(USAGE_STATUSES)},
        "model": {"type": ["string", "null"]},
        "tokens": _TOKENS_SCHEMA,
        "cost_usd": {"type": ["number", "null"], "minimum": 0},
        "cost_source": {"enum": ["reported", "none"]},
        "requests": {"type": ["integer", "null"], "minimum": 0},
        "tool_calls": {"type": ["integer", "null"], "minimum": 0},
        "tool_call_errors": {"type": ["integer", "null"], "minimum": 0},
        "duration_ms": _NONNEG_INT,
        "error_code": {"enum": [None, *USAGE_ERROR_CODES]},
        "recorded_at": {"type": "string", "minLength": 1},
    },
}

USAGE_SUMMARY_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "usage-summary/1",
    "title": "SE usage summary (usage-summary/1)",
    "description": "Aggregates derived from usage-record/1 records; only reported records enter metric sums.",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "schema_version",
        "run_id",
        "generated_at",
        "records",
        "reported_records",
        "unavailable_records",
        "totals",
        "by_executor",
        "by_harness",
        "by_model",
        "by_ticket",
        "degraded",
        "retention",
    ],
    "properties": {
        "schema_version": {"const": USAGE_SUMMARY_SCHEMA_VERSION},
        "run_id": {"type": "string", "minLength": 1},
        "generated_at": {"type": "string", "minLength": 1},
        "records": _NONNEG_INT,
        "reported_records": _NONNEG_INT,
        "unavailable_records": _NONNEG_INT,
        "totals": _BUCKET_SCHEMA,
        "by_executor": {"type": "object", "additionalProperties": _BUCKET_SCHEMA},
        "by_harness": {"type": "object", "additionalProperties": _BUCKET_SCHEMA},
        "by_model": {"type": "object", "additionalProperties": _BUCKET_SCHEMA},
        "by_ticket": {"type": "array", "items": _TICKET_ROW_SCHEMA},
        "degraded": {"type": "array", "items": {"type": "string"}},
        "retention": {
            "type": "object",
            "additionalProperties": False,
            "required": ["days", "expires_at"],
            "properties": {
                "days": {"type": "integer", "minimum": 1},
                "expires_at": {"type": ["string", "null"], "minLength": 1},
            },
        },
    },
}

#: Sanitisation limits enforced when a record is built (D-108).
MAX_TOOL_NAMES = 32
MAX_MODEL_LEN = 80
_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,79}$")


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return type(value) is bool
    if expected == "integer":
        return type(value) is int
    if expected == "number":
        return type(value) in (int, float)
    return True


def _errors(value: Any, schema: Mapping[str, Any], path: str) -> list[str]:
    """Validate *value* against the JSON-Schema subset used by this contract."""
    errors: list[str] = []
    expected = schema.get("type")
    if isinstance(expected, str):
        if not _type_matches(value, expected):
            return [f"{path}: 类型应为 {expected}，实际为 {type(value).__name__}"]
    elif isinstance(expected, Sequence) and not isinstance(expected, (str, bytes)):
        allowed = [str(item) for item in expected]
        if not any(_type_matches(value, item) for item in allowed):
            return [f"{path}: 类型应为 {'/'.join(allowed)}，实际为 {type(value).__name__}"]

    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: 必须等于 {schema['const']!r}")
    enum = schema.get("enum")
    if isinstance(enum, Sequence) and not isinstance(enum, (str, bytes)):
        if not any(value == item and type(value) is type(item) for item in enum):
            errors.append(f"{path}: 取值 {value!r} 不在封闭枚举内")
    minimum = schema.get("minimum")
    if isinstance(minimum, (int, float)) and isinstance(value, (int, float)):
        if value < minimum:
            errors.append(f"{path}: 不能小于 {minimum}，实际为 {value!r}")
    min_length = schema.get("minLength")
    if isinstance(min_length, int) and isinstance(value, str) and len(value) < min_length:
        errors.append(f"{path}: 长度不能小于 {min_length}")

    any_of = schema.get("anyOf")
    if isinstance(any_of, Sequence) and not isinstance(any_of, (str, bytes)):
        branch_errors = [_errors(value, option, path) for option in any_of]
        if not any(not branch for branch in branch_errors):
            typed: list[list[str]] = []
            for option, branch in zip(any_of, branch_errors):
                option_type = option.get("type") if isinstance(option, Mapping) else None
                if isinstance(option_type, str) and _type_matches(value, option_type):
                    typed.append(branch)
                elif isinstance(option_type, Sequence) and not isinstance(
                    option_type, (str, bytes)
                ):
                    if any(_type_matches(value, item) for item in option_type):
                        typed.append(branch)
            closest = min(typed or branch_errors, key=len)
            detail = "; ".join(closest[:2])
            errors.append(f"{path}: 不满足 anyOf 任一分支（{detail}）")

    if isinstance(value, Mapping):
        required = schema.get("required")
        if isinstance(required, Sequence) and not isinstance(required, (str, bytes)):
            missing = [key for key in required if key not in value]
            if missing:
                errors.append(f"{path}: 缺少必需字段 {', '.join(map(str, missing))}")
        properties = schema.get("properties")
        props = properties if isinstance(properties, Mapping) else {}
        for key, subschema in props.items():
            if key in value and isinstance(subschema, Mapping):
                errors.extend(_errors(value[key], subschema, f"{path}.{key}"))
        if schema.get("additionalProperties") is False:
            extra = sorted(str(key) for key in value if key not in props)
            if extra:
                errors.append(f"{path}: 含未声明字段 {', '.join(extra)}")
        additional = schema.get("additionalProperties")
        if isinstance(additional, Mapping):
            for key, item in value.items():
                if key not in props:
                    errors.extend(_errors(item, additional, f"{path}.{key}"))

    if isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, Mapping):
            for index, item in enumerate(value):
                errors.extend(_errors(item, items, f"{path}[{index}]"))
    return errors


def validate_usage_record(record: Any) -> None:
    """Raise ``ValueError`` unless *record* satisfies ``usage-record/1``."""
    errors = _errors(record, USAGE_RECORD_SCHEMA, "$")
    if errors:
        raise ValueError("usage-record 不合契约：" + "; ".join(errors[:6]))


def validate_usage_summary(summary: Any) -> None:
    """Raise ``ValueError`` unless *summary* satisfies ``usage-summary/1``."""
    errors = _errors(summary, USAGE_SUMMARY_SCHEMA, "$")
    if errors:
        raise ValueError("usage-summary 不合契约：" + "; ".join(errors[:6]))


def sanitize_tool_name(name: Any) -> str:
    """Allow-list one tool name; anything unexpected collapses to ``other``."""
    if isinstance(name, str):
        candidate = name.strip()
        if _TOOL_NAME_RE.fullmatch(candidate):
            return candidate
    return "other"


def sanitize_model(name: Any) -> str | None:
    """Allow-list a model id (no spaces/control chars); invalid → ``None``."""
    if isinstance(name, str):
        candidate = name.strip()
        if _MODEL_RE.fullmatch(candidate) and len(candidate) <= MAX_MODEL_LEN:
            return candidate
    return None


def sanitize_tool_calls(total: Any, errors: Any, by_name: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise and bound a reported tool-call breakdown.

    Names are allow-listed (:func:`sanitize_tool_name`) and at most
    ``MAX_TOOL_NAMES`` buckets are kept; every further bucket is folded into
    ``other`` so ``sum(by_name.values())`` stays equal to the reported total.
    """

    def _clean(value: Any) -> int:
        return value if type(value) is int and value >= 0 else 0

    def _clean_name(raw: Any) -> str:
        return sanitize_tool_name(raw)

    cleaned: dict[str, int] = {}
    for raw_name, count in by_name.items():
        amount = _clean(count)
        if amount == 0:
            continue
        name = _clean_name(raw_name)
        cleaned[name] = cleaned.get(name, 0) + amount
    if len(cleaned) > MAX_TOOL_NAMES:
        ordered = sorted(cleaned.items(), key=lambda item: (-item[1], item[0]))
        kept = dict(ordered[: MAX_TOOL_NAMES - 1])
        overflow = sum(count for _, count in ordered[MAX_TOOL_NAMES - 1 :])
        if overflow:
            kept["other"] = kept.get("other", 0) + overflow
        cleaned = kept
    return {
        "total": max(_clean(total), sum(cleaned.values())),
        "errors": min(_clean(errors), max(_clean(total), sum(cleaned.values()))),
        "by_name": dict(sorted(cleaned.items())),
    }
