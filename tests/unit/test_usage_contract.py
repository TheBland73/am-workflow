"""157a: usage-record/1 / usage-summary/1 contract, aggregation and loaders."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import se.usage as usage
from se.usage import (
    USAGE_ERROR_CODES,
    USAGE_EXECUTORS,
    USAGE_RECORD_SCHEMA,
    USAGE_RECORD_SCHEMA_VERSION,
    USAGE_REPORTERS,
    USAGE_STATUSES,
    USAGE_SUMMARY_SCHEMA,
    USAGE_SUMMARY_SCHEMA_VERSION,
    load_usage,
    load_usage_summary,
    summarize_usage,
    validate_usage_record,
    validate_usage_summary,
)

pytestmark = pytest.mark.unit


def _tokens(input_: int = 100, output: int = 20, cache_read: int = 5, cache_write: int = 0) -> dict:
    return {
        "input": input_,
        "output": output,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "total": input_ + output + cache_read + cache_write,
    }


def _record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema_version": USAGE_RECORD_SCHEMA_VERSION,
        "run_id": "20261218T000000000000Z-aaaaaaaa",
        "seq": 1,
        "recorded_at": "2026-12-18T00:00:00Z",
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
        "model": "claude-opus-5-5",
        "tokens": _tokens(),
        "cost": {"usd": 0.0125, "source": "reported"},
        "requests": 3,
        "tool_calls": {"total": 4, "errors": 0, "by_name": {"read": 3, "bash": 1}},
        "duration_ms": 1234,
        "error_code": None,
    }
    base.update(overrides)
    return base


def _summary(records: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("run_id", "20261218T000000000000Z-aaaaaaaa")
    kwargs.setdefault("generated_at", "2026-12-18T00:00:01Z")
    return summarize_usage(records, **kwargs)


# --------------------------------------------------------------------------- #
# contract constants / validators
# --------------------------------------------------------------------------- #


def test_schema_constants_are_versions_contracts() -> None:
    assert USAGE_RECORD_SCHEMA_VERSION == "usage-record/1"
    assert USAGE_SUMMARY_SCHEMA_VERSION == "usage-summary/1"
    assert USAGE_RECORD_SCHEMA["$id"] == "usage-record/1"
    assert USAGE_SUMMARY_SCHEMA["$id"] == "usage-summary/1"
    assert "2020-12" in USAGE_RECORD_SCHEMA["$schema"]
    assert USAGE_RECORD_SCHEMA["additionalProperties"] is False
    assert USAGE_RECORD_SCHEMA["properties"]["schema_version"]["const"] == "usage-record/1"
    assert USAGE_SUMMARY_SCHEMA["properties"]["schema_version"]["const"] == "usage-summary/1"
    assert USAGE_EXECUTORS == ("cli", "direct")
    assert USAGE_STATUSES == ("reported", "unavailable")
    assert USAGE_REPORTERS == ("claude", "pi", "dsh", "anthropic", "openai", "none")
    assert "provider_retryable" in USAGE_ERROR_CODES


def test_valid_record_and_summary_pass_validation() -> None:
    validate_usage_record(_record())
    validate_usage_record(
        _record(
            status="unavailable",
            reporter="none",
            harness=None,
            model=None,
            tokens=_tokens(0, 0, 0, 0),
            cost={"usd": None, "source": "none"},
            requests=None,
            tool_calls=None,
            error_code="timeout",
        )
    )
    summary = _summary([_record()])
    validate_usage_summary(summary)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", "usage-record/2"),
        ("executor", "unknown"),
        ("status", "partial"),
        ("reporter", "openai-compatible"),
        ("error_code", "boom"),
        ("seq", 0),
        ("attempt", 0),
        ("duration_ms", -1),
        ("tokens", {"input": -1, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0}),
        ("cost", {"usd": -0.1, "source": "reported"}),
        ("cost", {"usd": 0.1, "source": "estimated"}),
        ("requests", -2),
        ("tool_calls", {"total": 1, "errors": 0, "by_name": {"read": -1}}),
        ("harness", 5),
        ("model", 7),
        ("ticket", ""),
    ],
)
def test_invalid_record_values_raise_value_error(field: str, value: Any) -> None:
    record = _record(**{field: value})
    with pytest.raises(ValueError) as caught:
        validate_usage_record(record)
    assert "usage-record" in str(caught.value)


def test_missing_required_field_raises() -> None:
    record = _record()
    del record["tokens"]
    with pytest.raises(ValueError, match="tokens"):
        validate_usage_record(record)


@pytest.mark.parametrize(
    ("path", "mutate"),
    [
        ("root", lambda record: record.update(api_key="sk-secret")),
        ("root", lambda record: record["tokens"].update(secret=1)),
        ("root", lambda record: record["cost"].update(currency="USD")),
        ("root", lambda record: record["tool_calls"].update(args=["rm -rf"])),
    ],
)
def test_unknown_keys_are_rejected_at_every_level(path: str, mutate: Any) -> None:
    record = _record()
    mutate(record)
    with pytest.raises(ValueError, match="未声明字段"):
        validate_usage_record(record)


def test_summary_validator_rejects_bad_shape() -> None:
    summary = _summary([_record()])
    summary["totals"]["tokens"]["total"] = -1
    with pytest.raises(ValueError, match="totals"):
        validate_usage_summary(summary)


# --------------------------------------------------------------------------- #
# aggregation semantics
# --------------------------------------------------------------------------- #


def _reported(seq: int, **overrides: Any) -> dict[str, Any]:
    return _record(seq=seq, **overrides)


def _unavailable(seq: int, ticket: str, **overrides: Any) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "status": "unavailable",
        "reporter": "none",
        "model": None,
        "tokens": _tokens(0, 0, 0, 0),
        "cost": {"usd": None, "source": "none"},
        "requests": None,
        "tool_calls": None,
    }
    defaults.update(overrides)
    return _record(seq=seq, ticket=ticket, **defaults)


def test_unavailable_records_never_enter_metric_totals() -> None:
    summary = _summary(
        [
            _reported(1, tokens=_tokens(100, 20, 5, 0), cost={"usd": 0.5, "source": "reported"}),
            _unavailable(2, "T1.1-a1-N_code-2", error_code="timeout"),
        ]
    )
    totals = summary["totals"]
    assert summary["records"] == 2
    assert summary["reported_records"] == 1
    assert summary["unavailable_records"] == 1
    assert totals["tokens"] == {
        "input": 100,
        "output": 20,
        "cache_read": 5,
        "cache_write": 0,
        "total": 125,
    }
    assert totals["cost_usd"] == 0.5
    assert (
        totals["cost_complete"] is False
    )  # one unavailable record makes the cost picture incomplete
    assert totals["requests"] == 3
    assert totals["requests_known_records"] == 1
    assert totals["tool_calls"] == {"total": 4, "errors": 0, "by_name": {"bash": 1, "read": 3}}
    assert totals["tool_calls_known_records"] == 1
    assert totals["duration_ms"] == 1234 + 1234
    assert summary["degraded"] == ["T1.1-a1-N_code-2"]


def test_cost_nullable_and_completeness() -> None:
    no_cost = _reported(1, cost={"usd": None, "source": "none"}, reporter="dsh", harness="dsh")
    partial = _summary([no_cost])
    assert partial["totals"]["cost_usd"] is None
    assert partial["totals"]["cost_known_records"] == 0
    assert partial["totals"]["cost_complete"] is False

    mixed = _summary(
        [
            no_cost,
            _reported(2, cost={"usd": 0.25, "source": "reported"}, reporter="pi", harness="pi"),
        ]
    )
    assert mixed["totals"]["cost_usd"] == 0.25
    assert mixed["totals"]["cost_known_records"] == 1
    assert mixed["totals"]["cost_complete"] is False

    all_known = _summary([_reported(1), _reported(2, cost={"usd": 0.25, "source": "reported"})])
    assert all_known["totals"]["cost_usd"] == pytest.approx(0.2625)
    assert all_known["totals"]["cost_complete"] is True

    empty = _summary([])
    assert empty["totals"]["cost_usd"] is None
    assert empty["totals"]["cost_complete"] is False
    assert empty["retention"]["expires_at"] is None
    assert empty["degraded"] == []


def test_groups_by_executor_harness_and_model() -> None:
    records = [
        _reported(1, executor="cli", harness="pi", reporter="pi", model="deepseek-flash"),
        _reported(2, executor="cli", harness="pi", reporter="pi", model="deepseek-flash"),
        _reported(
            3,
            executor="cli",
            harness=None,
            reporter="claude",
            model="claude-opus-5-5",
            cost={"usd": None, "source": "none"},
        ),
        _reported(
            4,
            executor="direct",
            harness=None,
            reporter="anthropic",
            model=None,
            tokens=_tokens(10, 2, 0, 0),
            cost={"usd": None, "source": "none"},
            requests=1,
            tool_calls=None,
        ),
    ]
    summary = _summary(records)
    assert set(summary["by_executor"]) == {"cli", "direct"}
    assert summary["by_executor"]["cli"]["records"] == 3
    assert summary["by_executor"]["direct"]["records"] == 1
    assert summary["by_executor"]["direct"]["tokens"]["total"] == 12
    assert set(summary["by_harness"]) == {"pi", "none"}
    assert summary["by_harness"]["pi"]["records"] == 2
    assert summary["by_harness"]["none"]["records"] == 2
    assert set(summary["by_model"]) == {"deepseek-flash", "claude-opus-5-5", "unknown"}
    assert summary["by_model"]["unknown"]["records"] == 1
    assert summary["by_executor"]["cli"]["cost_usd"] == pytest.approx(0.025)
    assert summary["by_executor"]["direct"]["cost_usd"] is None
    assert summary["by_model"]["deepseek-flash"]["cost_complete"] is True


def test_by_ticket_rows_are_ordered_by_seq_and_complete() -> None:
    summary = _summary([_reported(2, ticket="T2.1-a1-N_code", task_id="T2.1"), _reported(1)])
    rows = summary["by_ticket"]
    assert [row["ticket"] for row in rows] == ["T1.1-a1-N_code", "T2.1-a1-N_code"]
    row = rows[0]
    assert row["attempt"] == 1
    assert row["executor"] == "cli"
    assert row["harness"] == "claude"
    assert row["reporter"] == "claude"
    assert row["status"] == "reported"
    assert row["tokens"]["total"] == 125
    assert row["cost_usd"] == 0.0125
    assert row["cost_source"] == "reported"
    assert row["requests"] == 3
    assert row["tool_calls"] == 4
    assert row["tool_call_errors"] == 0
    assert row["duration_ms"] == 1234
    assert row["error_code"] is None
    assert row["recorded_at"] == "2026-12-18T00:00:00Z"


def test_retention_expires_at_is_last_record_plus_days() -> None:
    summary = _summary(
        [
            _reported(1, recorded_at="2026-12-01T10:00:00Z"),
            _reported(2, recorded_at="2026-12-03T10:00:00Z"),
        ],
        retention_days=7,
    )
    assert summary["retention"] == {"days": 7, "expires_at": "2026-12-10T10:00:00Z"}
    with pytest.raises(ValueError, match="retention_days"):
        _summary([], retention_days=0)


def test_summarize_rejects_invalid_record_and_bad_arguments() -> None:
    with pytest.raises(ValueError, match="usage-record"):
        _summary([_record(executor="nope")])
    with pytest.raises(ValueError, match="run_id"):
        summarize_usage([], run_id="", generated_at="2026-12-18T00:00:00Z")
    with pytest.raises(ValueError, match="generated_at"):
        summarize_usage([], run_id="r", generated_at="")


def test_summary_matches_exports() -> None:
    assert usage.USAGE_SUMMARY_SCHEMA is USAGE_SUMMARY_SCHEMA
    assert usage.USAGE_RECORD_SCHEMA is USAGE_RECORD_SCHEMA
    assert usage.summarize_usage is summarize_usage


def test_validator_enforces_cross_field_invariants() -> None:
    """QA NIT: schema-valid records still have to satisfy the documented invariants."""
    validate_usage_record(_record())
    bad_total = _record()
    bad_total["tokens"]["total"] = 999
    with pytest.raises(ValueError, match="tokens.total"):
        validate_usage_record(bad_total)
    bad_calls = _record(tool_calls={"total": 5, "errors": 1, "by_name": {"read": 1}})
    with pytest.raises(ValueError, match="by_name"):
        validate_usage_record(bad_calls)
    bad_errors = _record(tool_calls={"total": 2, "errors": 5, "by_name": {"read": 2}})
    with pytest.raises(ValueError, match="errors"):
        validate_usage_record(bad_errors)
    bad_nan = _record()
    bad_nan["cost"]["usd"] = float("nan")
    with pytest.raises(ValueError, match="有限"):
        validate_usage_record(bad_nan)
    # Residual metrics on an unavailable record are deliberately tolerated by the
    # validator; the summariser excludes every unavailable record from totals.
    poisoned = _record(
        status="unavailable",
        reporter="none",
        tokens=_tokens(9999, 9999, 9999, 9999),
        cost={"usd": 9.99, "source": "reported"},
        requests=999,
        tool_calls={"total": 9, "errors": 9, "by_name": {"bash": 9}},
    )
    validate_usage_record(poisoned)
    summary = _summary([_record(seq=1), poisoned])
    assert summary["totals"]["tokens"]["total"] == 125
    assert summary["totals"]["cost_usd"] == 0.0125


@pytest.mark.parametrize(
    "recorded_at",
    ["2026-12-18T00:00:00Z", "2026-12-18T00:00:00.123456Z", "2026-12-18T00:00:00+00:00"],
)
def test_recorded_at_accepts_real_iso_utc(recorded_at: str) -> None:
    validate_usage_record(_record(recorded_at=recorded_at))


@pytest.mark.parametrize(
    "recorded_at",
    [
        "",
        "not-a-time",
        "2026-12-18",
        "2026-12-18T00:00:00",
        "2026-12-18T00:00:00+08:00",
        "2026-12-18 00:00:00Z",
        "2026-02-30T00:00:00Z",
        "2026-12-18T25:00:00Z",
        "2026-12-18T00:00:00.1234567Z",
        "2026-12-18T00:00:00z",
        "2026-12-18T00:00:00Zextra",
    ],
)
def test_recorded_at_rejects_non_utc_or_unparseable_stamps(recorded_at: str) -> None:
    with pytest.raises(ValueError, match="recorded_at"):
        validate_usage_record(_record(recorded_at=recorded_at))


@pytest.mark.parametrize(
    "model",
    ["bad model", " leading", "trailing ", "x" * 81, "bad\tmodel", "模型"],
)
def test_model_allowlist_is_enforced_by_the_record_validator(model: str) -> None:
    with pytest.raises(ValueError, match="model"):
        validate_usage_record(_record(model=model))


def test_tool_name_allowlist_and_bucket_limit_are_enforced_by_the_record_validator() -> None:
    validate_usage_record(
        _record(tool_calls={"total": 1, "errors": 0, "by_name": {"mcp__srv.tool:v1-2": 1}})
    )
    with pytest.raises(ValueError, match="by_name"):
        validate_usage_record(
            _record(tool_calls={"total": 1, "errors": 0, "by_name": {"bad name!": 1}})
        )
    with pytest.raises(ValueError, match="by_name"):
        validate_usage_record(_record(tool_calls={"total": 1, "errors": 0, "by_name": {7: 1}}))
    many = {f"tool-{index:02d}": 1 for index in range(33)}
    with pytest.raises(ValueError, match="最多允许 32"):
        validate_usage_record(_record(tool_calls={"total": 33, "errors": 0, "by_name": many}))


def test_summary_validator_enforces_derived_invariants() -> None:
    records = [
        _record(seq=1),
        _record(
            seq=2,
            status="unavailable",
            reporter="none",
            tokens=_tokens(0, 0, 0, 0),
            cost={"usd": None, "source": "none"},
            requests=None,
            tool_calls=None,
        ),
    ]
    original = _summary(records)
    validate_usage_summary(original)

    bad_counts = _summary(records)
    bad_counts["reported_records"] += 1
    with pytest.raises(ValueError, match="reported_records"):
        validate_usage_summary(bad_counts)

    bad_totals = _summary(records)
    bad_totals["totals"]["records"] = 99
    with pytest.raises(ValueError, match="totals"):
        validate_usage_summary(bad_totals)

    bad_row_stamp = _summary(records)
    bad_row_stamp["by_ticket"][0]["recorded_at"] = "not-a-time"
    with pytest.raises(ValueError, match="recorded_at"):
        validate_usage_summary(bad_row_stamp)

    bad_complete = _summary(records)
    bad_complete["totals"]["cost_complete"] = True
    with pytest.raises(ValueError, match="cost_complete"):
        validate_usage_summary(bad_complete)

    bad_group_tokens = _summary(records)
    bad_group_tokens["by_executor"]["cli"]["tokens"]["total"] += 1
    with pytest.raises(ValueError, match="tokens.total"):
        validate_usage_summary(bad_group_tokens)

    bad_group_counts = _summary(records)
    next(iter(bad_group_counts["by_executor"].values()))["unavailable"] += 1
    with pytest.raises(ValueError, match="reported \\+ unavailable"):
        validate_usage_summary(bad_group_counts)

    bad_degraded = _summary(records)
    bad_degraded["degraded"] = []
    with pytest.raises(ValueError, match="degraded"):
        validate_usage_summary(bad_degraded)

    bad_expiry = _summary(records)
    bad_expiry["retention"]["expires_at"] = "2027-01-18T00:00:00Z"
    with pytest.raises(ValueError, match="expires_at"):
        validate_usage_summary(bad_expiry)


def test_summarize_rejects_retention_above_max() -> None:
    with pytest.raises(ValueError, match="retention_days"):
        _summary([_record()], retention_days=10**9)


# --------------------------------------------------------------------------- #
# read-only loaders / degradation
# --------------------------------------------------------------------------- #


def test_load_usage_skips_malformed_and_invalid_lines(tmp_path: Path) -> None:
    valid = _record(seq=1)
    other_valid = _record(seq=2, ticket="T2.1-a1-N_code")
    invalid = _record(seq=3, executor="martian")
    lines = [
        json.dumps(valid, ensure_ascii=False),
        "",
        "{not json",
        json.dumps([1, 2, 3]),
        json.dumps(invalid, ensure_ascii=False),
        json.dumps(other_valid, ensure_ascii=False),
    ]
    (tmp_path / "usage.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert load_usage(tmp_path) == [valid, other_valid]
    assert load_usage(tmp_path / "missing") == []


def test_load_usage_summary_degrades_on_missing_or_corrupt(tmp_path: Path) -> None:
    assert load_usage_summary(tmp_path) is None
    summary = _summary([_record()])
    (tmp_path / "usage.json").write_text(json.dumps(summary), encoding="utf-8")
    assert load_usage_summary(tmp_path) == summary

    (tmp_path / "usage.json").write_text("{broken", encoding="utf-8")
    assert load_usage_summary(tmp_path) is None

    bad = dict(summary)
    bad["records"] = -1
    (tmp_path / "usage.json").write_text(json.dumps(bad), encoding="utf-8")
    assert load_usage_summary(tmp_path) is None


def test_loaders_are_read_only(tmp_path: Path) -> None:
    records = [_record(seq=1)]
    (tmp_path / "usage.jsonl").write_text(json.dumps(records[0]) + "\n", encoding="utf-8")
    before = sorted(path.name for path in tmp_path.iterdir())
    load_usage(tmp_path)
    load_usage_summary(tmp_path)
    assert sorted(path.name for path in tmp_path.iterdir()) == before
