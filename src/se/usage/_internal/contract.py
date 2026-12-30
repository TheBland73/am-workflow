"""Usage-observability contract: ``usage-record/1`` and ``usage-summary/1``.

This module is the single source of truth for the JSON shape of the usage
ledger (#157).  The two JSON Schema constants are plain Python mappings so the
contract can be shipped without a schema-generator dependency; the validator
below enforces the JSON-Schema subset those constants use (``type`` /
``const`` / ``enum`` / ``required`` / ``properties`` / ``additionalProperties``
/ ``minimum`` / ``items`` / ``anyOf``).

Design constraints (D-127 / D-129):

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

import math
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

USAGE_RECORD_SCHEMA_VERSION = "usage-record/1"
USAGE_SUMMARY_SCHEMA_VERSION = "usage-summary/1"

#: Upper bound for ``retention_days`` (100 years): keeps date arithmetic far
#: from ``datetime`` overflow while accepting any realistic retention window.
MAX_RETENTION_DAYS = 36500

#: Writer-side allow-lists, shared with the ledger sanitiser so the contract
#: and the writer cannot drift apart.
MAX_TOOL_NAMES = 32
MAX_MODEL_LEN = 80
TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,79}$")
_ISO_UTC_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)$"
)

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
    if isinstance(value, float) and not math.isfinite(value):
        return [f"{path}: 数值必须是有限数"]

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


def _record_semantics(record: Mapping[str, Any]) -> list[str]:
    """Cross-field invariants of a schema-valid ``usage-record/1`` (#157 QA).

    JSON Schema alone cannot express these: ``tokens.total`` must equal the
    four buckets, ``tool_calls.by_name`` must add up to ``tool_calls.total`` and
    ``errors`` cannot exceed ``total`` (plus finiteness in ``_errors``).

    Deliberately *not* rejected here: literal metric values on an
    ``unavailable`` record or a ``cost.source`` that disagrees with ``usd``.
    ``record_usage`` always normalises those away for ledger-written records,
    and the summariser never counts an unavailable record — so an injected
    "poisoned" unavailable record is ignored rather than making the whole
    summary unreadable (the aggregation layer has its own defence in depth).
    """
    errors: list[str] = []
    if not _is_iso_utc(record["recorded_at"]):
        errors.append(
            "$.recorded_at: 必须是 ISO-8601 UTC 时间（YYYY-MM-DDTHH:MM:SS[.ffffff]Z 或 +00:00）"
        )
    model = record["model"]
    if model is not None and not (
        isinstance(model, str)
        and len(model) <= MAX_MODEL_LEN
        and MODEL_ID_RE.fullmatch(model) is not None
    ):
        errors.append(
            f"$.model: 必须是白名单内的模型 id（[A-Za-z0-9._:/@+-]，≤{MAX_MODEL_LEN} 字符）或 null"
        )
    tokens = record["tokens"]
    computed = tokens["input"] + tokens["output"] + tokens["cache_read"] + tokens["cache_write"]
    if tokens["total"] != computed:
        errors.append(f"$.tokens.total: 应等于四桶之和 {computed}，实际为 {tokens['total']}")
    calls = record["tool_calls"]
    if calls is not None:
        by_name = calls["by_name"]
        for name in by_name:
            if not isinstance(name, str) or TOOL_NAME_RE.fullmatch(name) is None:
                errors.append(
                    "$.tool_calls.by_name: 工具名必须在白名单内（[A-Za-z0-9_.:-]，≤64 字符）"
                )
                break
        if len(by_name) > MAX_TOOL_NAMES:
            errors.append(f"$.tool_calls.by_name: 最多允许 {MAX_TOOL_NAMES} 个工具名")
        counted = sum(by_name.values())
        if counted != calls["total"]:
            errors.append(f"$.tool_calls.by_name: 总和 {counted} 应等于 total {calls['total']}")
        if calls["errors"] > calls["total"]:
            errors.append("$.tool_calls.errors: 不能大于 total")
    return errors


def _is_iso_utc(value: Any) -> bool:
    """True only for real ``YYYY-MM-DDTHH:MM:SS[.ffffff]Z`` / ``+00:00`` stamps."""
    if not isinstance(value, str) or _ISO_UTC_RE.fullmatch(value) is None:
        return False
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return moment.tzinfo is not None and moment.utcoffset() == timedelta(0)


def _bucket_semantics(bucket: Mapping[str, Any], path: str) -> list[str]:
    """Derived invariants of one summary bucket (totals or a group bucket)."""
    errors: list[str] = []
    if bucket["reported"] + bucket["unavailable"] != bucket["records"]:
        errors.append(f"{path}: reported + unavailable 应等于 records")
    for field in ("cost_known_records", "requests_known_records", "tool_calls_known_records"):
        if bucket[field] > bucket["reported"]:
            errors.append(f"{path}.{field}: 不能超过 reported")
    tokens = bucket["tokens"]
    expected_total = (
        tokens["input"] + tokens["output"] + tokens["cache_read"] + tokens["cache_write"]
    )
    if tokens["total"] != expected_total:
        errors.append(f"{path}.tokens.total: 应等于四桶之和 {expected_total}")
    calls = bucket["tool_calls"]
    counted = sum(calls["by_name"].values())
    if counted != calls["total"]:
        errors.append(f"{path}.tool_calls.by_name: 总和 {counted} 应等于 total {calls['total']}")
    if calls["errors"] > calls["total"]:
        errors.append(f"{path}.tool_calls.errors: 不能大于 total")
    expected_complete = (
        bucket["records"] > 0
        and bucket["unavailable"] == 0
        and bucket["cost_known_records"] == bucket["reported"]
    )
    if bucket["cost_complete"] != expected_complete:
        errors.append(f"{path}.cost_complete: 与 records/unavailable/cost_known_records 不一致")
    if (bucket["cost_usd"] is None) != (bucket["cost_known_records"] == 0):
        errors.append(f"{path}.cost_usd: 仅当 cost_known_records == 0 时应为 null")
    if bucket["reported"] == 0:
        if any(tokens[key] != 0 for key in ("input", "output", "cache_read", "cache_write")):
            errors.append(f"{path}.tokens: 无 reported 记录时必须全为 0")
        if bucket["requests"] != 0:
            errors.append(f"{path}.requests: 无 reported 记录时必须为 0")
        if calls["total"] != 0 or calls["errors"] != 0 or calls["by_name"]:
            errors.append(f"{path}.tool_calls: 无 reported 记录时必须为空")
    return errors


def _parse_iso_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _summary_semantics(summary: Mapping[str, Any]) -> list[str]:
    """Derived invariants of ``usage-summary/1`` (counts, buckets, retention)."""
    errors: list[str] = []
    records = summary["records"]
    reported = summary["reported_records"]
    unavailable = summary["unavailable_records"]
    if reported + unavailable != records:
        errors.append("$.reported_records + unavailable_records: 应等于 records")
    totals = summary["totals"]
    if (
        totals["records"] != records
        or totals["reported"] != reported
        or totals["unavailable"] != unavailable
    ):
        errors.append("$.totals: records/reported/unavailable 应与摘要顶层计数一致")
    errors.extend(_bucket_semantics(totals, "$.totals"))

    rows = summary["by_ticket"]
    if len(rows) != records:
        errors.append("$.by_ticket: 行数应等于 records")
    row_reported = sum(1 for row in rows if row["status"] == "reported")
    row_unavailable = sum(1 for row in rows if row["status"] == "unavailable")
    if row_reported != reported or row_unavailable != unavailable:
        errors.append("$.by_ticket: reported/unavailable 行数应与摘要顶层计数一致")
    latest: datetime | None = None
    for index, row in enumerate(rows):
        recorded_at = row["recorded_at"]
        if not _is_iso_utc(recorded_at):
            errors.append(f"$.by_ticket[{index}].recorded_at: 必须是 ISO-8601 UTC 时间")
            continue
        moment = _parse_iso_utc(recorded_at)
        if latest is None or moment > latest:
            latest = moment
    if len(summary["degraded"]) != unavailable:
        errors.append("$.degraded: 条目数应等于 unavailable_records")

    for group_name in ("by_executor", "by_harness", "by_model"):
        groups = summary[group_name]
        for key, bucket in groups.items():
            errors.extend(_bucket_semantics(bucket, f"$.{group_name}.{key}"))

    retention = summary["retention"]
    days = retention["days"]
    if days > MAX_RETENTION_DAYS:
        errors.append(f"$.retention.days: 不能超过 {MAX_RETENTION_DAYS}")
    expires_at = retention["expires_at"]
    expected_expiry: datetime | None = None
    if latest is not None and days <= MAX_RETENTION_DAYS:
        try:
            expected_expiry = latest + timedelta(days=days)
        except OverflowError:
            errors.append("$.retention.expires_at: 最后 recorded_at + retention.days 溢出")
    if expires_at is not None:
        if not _is_iso_utc(expires_at):
            errors.append("$.retention.expires_at: 必须是 ISO-8601 UTC 时间或 null")
        elif expected_expiry is None or _parse_iso_utc(expires_at) != expected_expiry:
            errors.append(
                "$.retention.expires_at: 应等于最后 recorded_at + retention.days（无记录时为 null）"
            )
    elif expected_expiry is not None:
        errors.append(
            "$.retention.expires_at: 应等于最后 recorded_at + retention.days（无记录时为 null）"
        )
    return errors


def validate_usage_record(record: Any) -> None:
    """Raise ``ValueError`` unless *record* satisfies ``usage-record/1``.

    Checks the JSON Schema first, then the cross-field invariants
    (:func:`_record_semantics`).
    """
    errors = _errors(record, USAGE_RECORD_SCHEMA, "$")
    if not errors and isinstance(record, Mapping):
        errors = _record_semantics(record)
    if errors:
        raise ValueError("usage-record 不合契约：" + "; ".join(errors[:6]))


def validate_usage_summary(summary: Any) -> None:
    """Raise ``ValueError`` unless *summary* satisfies ``usage-summary/1``."""
    errors = _errors(summary, USAGE_SUMMARY_SCHEMA, "$")
    if not errors and isinstance(summary, Mapping):
        errors = _summary_semantics(summary)
    if errors:
        raise ValueError("usage-summary 不合契约：" + "; ".join(errors[:6]))
