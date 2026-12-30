#!/usr/bin/env python3
"""#157a 独立验收（D-098）：``se.usage`` 契约与校验（schema / validate）。

只通过公开入口 ``se.usage`` 包根断言（不 import ``_internal``）：
  A. 包根导出 + 两个 JSON Schema 常量（$schema/type/required/properties/
     additionalProperties=false、版本、封闭枚举、20 个 record 字段）。
  B. ``validate_usage_record`` / ``validate_usage_summary`` 合法样本通过；
     缺字段 / 错类型 / 负 token / 非法枚举 / 未知键 → ``ValueError`` 且消息含字段名。

按 D-096 拆票：``summarize_usage`` 聚合口径与 ``load_usage`` / ``load_usage_summary``
只读加载归新票 #157h，由独立脚本 ``ticket_157h.py`` 验收（本脚本不再断言聚合/加载口径；
仅保留公开符号的导出存在性检查）。聚合实现所在 ``_internal/summary.py`` 归 #157h。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _usage_157_helper as H  # noqa: E402


def _tokens(input_: int = 100, output: int = 20, cache_read: int = 5, cache_write: int = 0) -> dict:
    return {
        "input": input_,
        "output": output,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "total": input_ + output + cache_read + cache_write,
    }


def _record(seq: int = 1, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": "usage-record/1",
        "run_id": "20261218T000000000000Z-157a0001",
        "seq": seq,
        "recorded_at": "2026-01-01T00:00:00Z",
        "ticket": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt": 1,
        "node": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
        "harness": "claude",
        "status": "reported",
        "reporter": "claude",
        "model": "claude-fixture-model",
        "tokens": _tokens(),
        "cost": {"usd": 0.01, "source": "reported"},
        "requests": 3,
        "tool_calls": {"total": 4, "errors": 1, "by_name": {"bash": 3, "read": 1}},
        "duration_ms": 1000,
        "error_code": None,
    }
    base.update(overrides)
    return base


def _unavailable(seq: int = 3, **overrides: Any) -> dict[str, Any]:
    base = _record(
        seq,
        recorded_at="2026-01-01T00:00:00Z",
        ticket="P-PROPOSAL-a1-N_doc",
        task_id="P-PROPOSAL",
        node="N_doc",
        kind="doc",
        role="pm",
        executor="direct",
        harness=None,
        status="unavailable",
        reporter="none",
        model=None,
        tokens=_tokens(0, 0, 0, 0),
        cost={"usd": None, "source": "none"},
        requests=None,
        tool_calls=None,
        duration_ms=300,
        error_code="timeout",
    )
    base.update(overrides)
    return base


def _empty_bucket() -> dict[str, Any]:
    """A literal usage-summary bucket (21-field record's aggregate shape)."""
    return {
        "records": 0,
        "reported": 0,
        "unavailable": 0,
        "tokens": _tokens(0, 0, 0, 0),
        "cost_usd": None,
        "cost_known_records": 0,
        "cost_complete": False,
        "requests": 0,
        "requests_known_records": 0,
        "tool_calls": {"total": 0, "errors": 0, "by_name": {}},
        "tool_calls_known_records": 0,
        "duration_ms": 0,
    }


def _valid_summary() -> dict[str, Any]:
    """A literal valid ``usage-summary/1`` sample (validate-only; no summarizer)."""
    bucket = _empty_bucket()
    bucket.update(
        {
            "records": 1,
            "reported": 1,
            "tokens": _tokens(),
            "cost_usd": 0.01,
            "cost_known_records": 1,
            "cost_complete": True,
            "requests": 3,
            "requests_known_records": 1,
            "tool_calls": {"total": 4, "errors": 1, "by_name": {"bash": 3, "read": 1}},
            "tool_calls_known_records": 1,
            "duration_ms": 1000,
        }
    )
    return {
        "schema_version": "usage-summary/1",
        "run_id": "20261218T000000000000Z-157a0001",
        "generated_at": "2026-01-02T00:00:00Z",
        "records": 1,
        "reported_records": 1,
        "unavailable_records": 0,
        "totals": bucket,
        "by_executor": {"cli": _empty_bucket()},
        "by_harness": {"claude": _empty_bucket()},
        "by_model": {"claude-fixture-model": _empty_bucket()},
        "by_ticket": [
            {
                "ticket": "T1.1-a1-N_code",
                "task_id": "T1.1",
                "attempt": 1,
                "node": "N_code",
                "kind": "coding",
                "role": "coder",
                "executor": "cli",
                "harness": "claude",
                "reporter": "claude",
                "status": "reported",
                "model": "claude-fixture-model",
                "tokens": _tokens(),
                "cost_usd": 0.01,
                "cost_source": "reported",
                "requests": 3,
                "tool_calls": 4,
                "tool_call_errors": 1,
                "duration_ms": 1000,
                "error_code": None,
                "recorded_at": "2026-01-01T00:00:00Z",
            }
        ],
        "degraded": [],
        "retention": {"days": 30, "expires_at": "2026-01-31T00:00:00Z"},
    }


# --------------------------------------------------------------------------- #
# A. public package surface / JSON Schemas
# --------------------------------------------------------------------------- #


def scenario_public_api() -> None:
    H.require_repo_se()
    usage = H.require_usage()
    expected_symbols = [
        "USAGE_RECORD_SCHEMA_VERSION",
        "USAGE_SUMMARY_SCHEMA_VERSION",
        "USAGE_RECORD_SCHEMA",
        "USAGE_SUMMARY_SCHEMA",
        "validate_usage_record",
        "validate_usage_summary",
        "summarize_usage",
        "load_usage",
        "load_usage_summary",
    ]
    missing = [name for name in expected_symbols if not hasattr(usage, name)]
    H.check(not missing, f"se.usage 包根缺少公开导出：{missing}")
    H.check(
        usage.USAGE_RECORD_SCHEMA_VERSION == "usage-record/1",
        "record 版本常量必须是 usage-record/1",
    )
    H.check(
        usage.USAGE_SUMMARY_SCHEMA_VERSION == "usage-summary/1",
        "summary 版本常量必须是 usage-summary/1",
    )
    for name in (
        "validate_usage_record",
        "validate_usage_summary",
        "summarize_usage",
        "load_usage",
        "load_usage_summary",
    ):
        H.check(callable(getattr(usage, name)), f"{name} 必须是可调用")
    # record_usage / prune_usage are public root exports added by #157c / #157d;
    # when present they must be callable (their behaviour is tested by those tickets).
    for name in ("record_usage", "prune_usage"):
        if hasattr(usage, name):
            H.check(callable(getattr(usage, name)), f"{name} 必须是可调用")
    # Only the package root is public: no private helper leaked into __all__.
    exported = set(getattr(usage, "__all__", []))
    leaked = sorted(item for item in exported if item.startswith("_"))
    H.check(not leaked, f"se.usage.__all__ 不应导出私有符号：{leaked}")
    H.check(
        {
            "USAGE_RECORD_SCHEMA",
            "USAGE_SUMMARY_SCHEMA",
            "summarize_usage",
            "load_usage",
            "load_usage_summary",
        }
        <= exported,
        "se.usage.__all__ 缺核心公开符号",
    )


def scenario_schema_shape() -> None:
    usage = H.require_usage()
    record_schema = usage.USAGE_RECORD_SCHEMA
    summary_schema = usage.USAGE_SUMMARY_SCHEMA
    H.check(isinstance(record_schema, dict), "USAGE_RECORD_SCHEMA 必须是 dict 型 JSON Schema")
    H.check(isinstance(summary_schema, dict), "USAGE_SUMMARY_SCHEMA 必须是 dict 型 JSON Schema")
    for label, schema in (("record", record_schema), ("summary", summary_schema)):
        for key in ("$schema", "type", "required", "properties", "additionalProperties"):
            H.check(key in schema, f"USAGE_{label.upper()}_SCHEMA 缺 {key}")
        H.check("json-schema.org" in str(schema["$schema"]), f"{label} schema 的 $schema 非法")
        H.check(schema["type"] == "object", f"{label} schema type 必须是 object")
        H.check(
            schema["additionalProperties"] is False,
            f"{label} schema 必须 additionalProperties=false",
        )
        H.check(isinstance(schema["properties"], dict), f"{label} schema properties 必须是对象")
        H.check(isinstance(schema["required"], list), f"{label} schema required 必须是数组")
    H.check(
        set(record_schema["required"]) == H.RECORD_KEYS, "record schema required 字段集与契约不一致"
    )
    H.check(
        set(record_schema["properties"]) == H.RECORD_KEYS,
        "record schema properties 字段集与契约不一致",
    )
    H.check(
        record_schema["properties"]["schema_version"].get("const") == "usage-record/1",
        "record schema 的 schema_version const 非法",
    )
    H.check(
        summary_schema["properties"]["schema_version"].get("const") == "usage-summary/1",
        "summary schema 的 schema_version const 非法",
    )
    for name in (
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
    ):
        H.check(name in summary_schema["properties"], f"summary schema 缺字段 {name}")
    H.check(
        set(summary_schema["required"]) <= set(summary_schema["properties"]),
        "summary required 出现未知字段",
    )
    H.check("schema_version" in summary_schema["required"], "summary required 缺 schema_version")
    # Closed enums from the contract.
    props = record_schema["properties"]
    H.check(
        list(props["executor"].get("enum", [])) == ["cli", "direct"],
        "executor 枚举必须恰为 cli/direct",
    )
    H.check(
        set(props["status"].get("enum", [])) == {"reported", "unavailable"},
        "status 枚举必须恰为 reported/unavailable",
    )
    H.check(
        set(props["reporter"].get("enum", []))
        == {"claude", "pi", "dsh", "anthropic", "openai", "none"},
        "reporter 枚举必须是 claude/pi/dsh/anthropic/openai/none",
    )
    error_enum = props["error_code"].get("enum", [])
    H.check(None in error_enum, "error_code 枚举必须包含 null")
    H.check(
        set(H.ERROR_CODES) <= set(error_enum),
        f"error_code 枚举缺值：{sorted(set(H.ERROR_CODES) - set(error_enum))}",
    )
    tokens = props["tokens"]
    H.check(tokens.get("additionalProperties") is False, "tokens schema 必须拒绝未知键")
    H.check(
        set(tokens["required"]) == set(H.TOKEN_KEYS),
        "tokens schema 必须要求 input/output/cache_read/cache_write/total",
    )
    H.check(props["cost"].get("additionalProperties") is False, "cost schema 必须拒绝未知键")
    H.check(
        props["tool_calls"].get("anyOf") is not None or props["tool_calls"].get("type") is not None,
        "tool_calls 必须可空或对象",
    )
    # Every required record property is declared.
    H.check(
        set(record_schema["required"]) == set(record_schema["properties"]),
        "record schema required 与 properties 不一致",
    )


# --------------------------------------------------------------------------- #
# B. validators
# --------------------------------------------------------------------------- #


def scenario_validator_accepts_valid() -> None:
    usage = H.require_usage()
    usage.validate_usage_record(_record())
    usage.validate_usage_record(_unavailable())
    usage.validate_usage_record(
        _record(
            harness=None,
            model=None,
            cost={"usd": None, "source": "none"},
            requests=None,
            tool_calls=None,
            error_code="exit_nonzero",
        )
    )
    usage.validate_usage_record(
        _record(error_code="provider_contract", status="reported", reporter="anthropic")
    )
    # All closed error codes are accepted (with an otherwise valid record).
    for code in H.ERROR_CODES:
        usage.validate_usage_record(_record(seq=2, error_code=code))
    # Every reporter/executor/status value is accepted.
    for reporter in ("claude", "pi", "dsh", "anthropic", "openai", "none"):
        usage.validate_usage_record(_record(seq=2, reporter=reporter))
    for executor in ("cli", "direct"):
        usage.validate_usage_record(_record(seq=2, executor=executor))
    for status in ("reported", "unavailable"):
        usage.validate_usage_record(_record(seq=2, status=status))
    # A literal valid summary sample passes validate_usage_summary.
    usage.validate_usage_summary(_valid_summary())


def scenario_validator_rejects_invalid_records() -> None:
    usage = H.require_usage()

    def rejects(mutator: Any, needle: str, label: str) -> None:
        record = _record()
        mutator(record)
        try:
            usage.validate_usage_record(record)
        except ValueError as exc:
            text = str(exc)
            H.check(
                needle.lower() in text.lower(),
                f"{label}: ValueError 消息未含字段 {needle!r}：{text[:200]}，",
            )
        else:
            raise AssertionError(f"{label}: 非法 record 未被拒绝")

    rejects(lambda r: r.pop("tokens"), "tokens", "缺 tokens")
    rejects(lambda r: r.pop("run_id"), "run_id", "缺 run_id")
    rejects(lambda r: r.__setitem__("seq", 0), "seq", "seq=0")
    rejects(lambda r: r.__setitem__("seq", "1"), "seq", "seq 字符串")
    rejects(lambda r: r.__setitem__("attempt", 0), "attempt", "attempt=0")
    rejects(lambda r: r.__setitem__("executor", "shell"), "executor", "非法 executor")
    rejects(lambda r: r.__setitem__("status", "partial"), "status", "非法 status")
    rejects(lambda r: r.__setitem__("reporter", "bogus"), "reporter", "非法 reporter")
    rejects(lambda r: r.__setitem__("error_code", "boom"), "error_code", "非法 error_code")
    rejects(lambda r: r["tokens"].__setitem__("input", -1), "input", "负 token")
    rejects(lambda r: r["tokens"].__setitem__("total", "12"), "total", "tokens.total 类型错")
    rejects(lambda r: r["tokens"].pop("input"), "input", "tokens 缺 input")
    rejects(lambda r: r.__setitem__("cost", {"usd": -0.1, "source": "reported"}), "usd", "负 cost")
    rejects(
        lambda r: r.__setitem__("cost", {"usd": 0.1, "source": "estimated"}),
        "source",
        "非法 cost.source",
    )
    rejects(lambda r: r.__setitem__("requests", -1), "requests", "负 requests")
    rejects(lambda r: r["tool_calls"].__setitem__("errors", -1), "errors", "负 tool errors")
    rejects(lambda r: r.__setitem__("duration_ms", -1), "duration_ms", "负 duration_ms")
    rejects(lambda r: r.__setitem__("harness", 5), "harness", "harness 类型错")
    rejects(lambda r: r.__setitem__("model", 7), "model", "model 类型错")
    rejects(
        lambda r: r.__setitem__("schema_version", "usage-record/2"),
        "schema_version",
        "schema_version 错",
    )
    rejects(lambda r: r.__setitem__("ticket", ""), "ticket", "空 ticket")
    rejects(lambda r: r.__setitem__("cost", {"usd": 0.1}), "source", "cost 缺 source")
    rejects(
        lambda r: r.__setitem__("tool_calls", {"total": 1, "errors": 0}),
        "by_name",
        "tool_calls 缺 by_name",
    )
    # Unknown keys are rejected at every level.
    rejects(lambda r: r.__setitem__("api_key", "sk-secret"), "api_key", "根未知键")
    rejects(lambda r: r["tokens"].__setitem__("secret", 1), "secret", "tokens 未知键")
    rejects(lambda r: r["cost"].__setitem__("currency", "USD"), "currency", "cost 未知键")
    rejects(lambda r: r["tool_calls"].__setitem__("args", ["rm"]), "args", "tool_calls 未知键")
    rejects(lambda r: r["tool_calls"]["by_name"].__setitem__("bad", "x"), "bad", "by_name 值类型错")
    # A non-mapping / missing whole payload is also rejected.
    for bad in (None, [], "record", 3):
        try:
            usage.validate_usage_record(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"非对象 record {bad!r} 未被拒绝")


def scenario_validator_rejects_invalid_summaries() -> None:
    usage = H.require_usage()
    # Literal valid summary (schema/validate-only; summarize_usage is #157h's contract).
    valid = _valid_summary()
    usage.validate_usage_summary(valid)

    def rejects(mutator: Any, needle: str, label: str) -> None:
        summary = json.loads(json.dumps(valid))
        mutator(summary)
        try:
            usage.validate_usage_summary(summary)
        except ValueError as exc:
            text = str(exc)
            H.check(
                needle.lower() in text.lower(),
                f"{label}: ValueError 消息未含字段 {needle!r}：{text[:200]}",
            )
        else:
            raise AssertionError(f"{label}: 非法 summary 未被拒绝")

    rejects(lambda s: s.pop("totals"), "totals", "summary 缺 totals")
    rejects(
        lambda s: s.__setitem__("schema_version", "usage-summary/2"),
        "schema_version",
        "summary 版本错",
    )
    rejects(lambda s: s.__setitem__("records", -1), "records", "summary 负 records")
    rejects(lambda s: s.__setitem__("api_key", "secret"), "api_key", "summary 根未知键")
    rejects(lambda s: s["totals"]["tokens"].__setitem__("input", -1), "input", "summary 负 token")
    rejects(
        lambda s: s["totals"].__setitem__("cost_complete", "yes"),
        "cost_complete",
        "cost_complete 类型错",
    )
    rejects(lambda s: s["retention"].__setitem__("days", 0), "days", "retention.days=0")
    rejects(lambda s: s["by_ticket"][0].__setitem__("extra", 1), "extra", "by_ticket 行未知键")
    rejects(lambda s: s["totals"].__setitem__("bogus", 1), "bogus", "totals 未知键")
    rejects(lambda s: s.__setitem__("by_executor", []), "by_executor", "by_executor 类型错")
    rejects(lambda s: s.__setitem__("degraded", "x"), "degraded", "degraded 类型错")
    rejects(
        lambda s: s.__setitem__("retention", {"days": 30}), "expires_at", "retention 缺 expires_at"
    )


SCENARIOS = [
    ("A1 se.usage 公开导出", scenario_public_api),
    ("A2 JSON Schema 常量形状与封闭枚举", scenario_schema_shape),
    ("B1 合法 record/summary 通过校验", scenario_validator_accepts_valid),
    ("B2 非法 record 抛 ValueError 且含字段名", scenario_validator_rejects_invalid_records),
    (
        "B3 非法 summary 抛 ValueError（缺字段/错类型/未知键）",
        scenario_validator_rejects_invalid_summaries,
    ),
]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    return H.run_scenarios(
        "157a",
        SCENARIOS,
        "usage-record/1 + usage-summary/1 JSON Schema 与 validate_* 全部通过（聚合/加载归 157h）",
    )


if __name__ == "__main__":
    raise SystemExit(main())
