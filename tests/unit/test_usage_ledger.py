"""157c: usage ledger writer, [usage] config and sanitisation at the ledger boundary."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from se.config import load_config
from se.usage import (
    load_usage,
    load_usage_summary,
    record_usage,
    summarize_usage,
    validate_usage_record,
)

pytestmark = pytest.mark.unit

RUN_ID = "20261218T000000000000Z-aaaaaaaa"


def _ticket(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "T1.1-a1-N_code",
        "task_id": "T1.1",
        "attempt_no": 1,
        "node_id": "N_code",
        "kind": "coding",
        "role": "coder",
        "executor": "cli",
    }
    base.update(overrides)
    return base


def _report(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "reporter": "pi",
        "harness": "pi",
        "model": "deepseek-flash",
        "tokens": {"input": 100, "output": 20, "cache_read": 5, "cache_write": 0, "total": 125},
        "cost": {"usd": 0.012345, "source": "reported"},
        "requests": 2,
        "tool_calls": {"total": 3, "errors": 1, "by_name": {"read": 2, "bash": 1}},
    }
    base.update(overrides)
    return base


def _run_dir(tmp_path: Path) -> Path:
    run_dir = tmp_path / RUN_ID
    run_dir.mkdir()
    return run_dir


# --------------------------------------------------------------------------- #
# record_usage: writing, sequencing, summary refresh
# --------------------------------------------------------------------------- #


def test_record_usage_appends_record_and_refreshes_summary(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    record = record_usage(
        run_dir,
        ticket=_ticket(),
        outcome={"usage": _report()},
        duration_ms=1234,
        recorded_at="2026-12-18T00:00:00Z",
        retention_days=30,
    )
    assert record["schema_version"] == "usage-record/1"
    assert record["run_id"] == RUN_ID
    assert record["seq"] == 1
    assert record["ticket"] == "T1.1-a1-N_code"
    assert record["task_id"] == "T1.1"
    assert record["attempt"] == 1
    assert record["node"] == "N_code"
    assert record["kind"] == "coding"
    assert record["role"] == "coder"
    assert record["executor"] == "cli"
    assert record["harness"] == "pi"
    assert record["reporter"] == "pi"
    assert record["status"] == "reported"
    assert record["model"] == "deepseek-flash"
    assert record["tokens"]["total"] == 125
    assert record["cost"] == {"usd": 0.012345, "source": "reported"}
    assert record["requests"] == 2
    assert record["tool_calls"] == {"total": 3, "errors": 1, "by_name": {"bash": 1, "read": 2}}
    assert record["duration_ms"] == 1234
    assert record["error_code"] is None
    validate_usage_record(record)

    assert load_usage(run_dir) == [record]
    summary = load_usage_summary(run_dir)
    assert summary is not None
    assert summary["run_id"] == RUN_ID
    assert summary["records"] == 1
    assert summary["reported_records"] == 1
    assert summary["unavailable_records"] == 0
    assert summary["totals"]["tokens"] == {
        "input": 100,
        "output": 20,
        "cache_read": 5,
        "cache_write": 0,
        "total": 125,
    }
    assert summary["totals"]["cost_usd"] == 0.012345
    assert summary["totals"]["cost_complete"] is True
    assert summary["totals"]["requests"] == 2
    assert summary["totals"]["tool_calls"] == {
        "total": 3,
        "errors": 1,
        "by_name": {"bash": 1, "read": 2},
    }
    assert summary["by_ticket"][0]["ticket"] == "T1.1-a1-N_code"
    assert summary["retention"] == {"days": 30, "expires_at": "2027-01-17T00:00:00Z"}
    # The summary on disk is self-consistent with a fresh aggregation of the ledger.
    assert summary == summarize_usage(
        load_usage(run_dir),
        run_id=RUN_ID,
        generated_at="2026-12-18T00:00:00Z",
        retention_days=30,
    )


def test_record_usage_increments_seq_and_keeps_summary_in_sync(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    first = record_usage(
        run_dir,
        ticket=_ticket(),
        outcome={"usage": _report()},
        duration_ms=100,
        recorded_at="2026-12-18T00:00:00Z",
    )
    second = record_usage(
        run_dir,
        ticket=_ticket(id="T1.1-a1-N_review", kind="doc", role="reviewer", executor="direct"),
        outcome={},
        duration_ms=50,
        recorded_at="2026-12-18T00:00:05Z",
        error_code="timeout",
    )
    assert [first["seq"], second["seq"]] == [1, 2]
    records = load_usage(run_dir)
    assert [record["seq"] for record in records] == [1, 2]
    summary = load_usage_summary(run_dir)
    assert summary is not None
    assert summary["records"] == 2
    assert summary["reported_records"] == 1
    assert summary["unavailable_records"] == 1
    assert summary["degraded"] == ["T1.1-a1-N_review"]
    assert summary["totals"]["tokens"]["total"] == 125  # unavailable does not add 0 to reported
    assert summary["totals"]["duration_ms"] == 150
    assert summary["by_executor"]["direct"]["records"] == 1
    assert summary["by_executor"]["direct"]["unavailable"] == 1
    assert summary["by_harness"]["pi"]["records"] == 1
    assert summary["by_harness"]["none"]["records"] == 1
    assert summary["by_model"]["unknown"]["records"] == 1
    assert summary["retention"] == {"days": 30, "expires_at": "2027-01-17T00:00:05Z"}
    assert second["status"] == "unavailable"
    assert second["error_code"] == "timeout"
    assert second["reporter"] == "none"
    assert second["harness"] is None
    assert second["tokens"] == {
        "input": 0,
        "output": 0,
        "cache_read": 0,
        "cache_write": 0,
        "total": 0,
    }
    assert second["cost"] == {"usd": None, "source": "none"}
    assert second["requests"] is None
    assert second["tool_calls"] is None


def test_record_usage_unavailable_keeps_fallback_harness_and_attempt(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    record = record_usage(
        run_dir,
        ticket=_ticket(attempt_no=2),
        outcome={},
        duration_ms=10,
        harness="claude",
    )
    assert record["status"] == "unavailable"
    assert record["harness"] == "claude"
    assert record["attempt"] == 2
    assert record["reporter"] == "none"


def test_record_usage_uses_report_harness_over_argument(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    record = record_usage(
        run_dir,
        ticket=_ticket(),
        outcome={"usage": _report(harness="pi")},
        duration_ms=1,
        harness="claude",
    )
    assert record["harness"] == "pi"


def test_record_usage_rejects_bad_arguments(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    with pytest.raises(FileNotFoundError):
        record_usage(tmp_path / "nope", ticket=_ticket(), outcome={}, duration_ms=0)
    with pytest.raises(ValueError, match="retention_days"):
        record_usage(run_dir, ticket=_ticket(), outcome={}, duration_ms=0, retention_days=0)
    with pytest.raises(ValueError, match="retention_days"):
        record_usage(run_dir, ticket=_ticket(), outcome={}, duration_ms=0, retention_days=True)
    assert not (run_dir / "usage.jsonl").exists()


# --------------------------------------------------------------------------- #
# sanitisation / allow-listing at the ledger boundary
# --------------------------------------------------------------------------- #


def test_report_extra_fields_and_secret_text_never_reach_the_ledger(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    report = _report(
        api_key="sk-SUPER-SECRET-TOKEN",
        prompt="SECRET PROMPT TEXT",
        stdout="SECRET STDOUT TEXT",
        tool_calls={
            "total": 2,
            "errors": 0,
            "by_name": {"read": 1, "bad name!": 1},
            "args": ["SECRET TOOL ARG"],
            "result": "SECRET TOOL RESULT",
        },
    )
    outcome = {
        "usage": report,
        "stdout": "SECRET STDOUT TEXT",
        "stderr": "SECRET STDERR TEXT",
        "result": {"self_report": "SECRET SELF REPORT"},
    }
    record = record_usage(run_dir, ticket=_ticket(), outcome=outcome, duration_ms=5)
    raw_ledger = (run_dir / "usage.jsonl").read_text(encoding="utf-8")
    raw_summary = (run_dir / "usage.json").read_text(encoding="utf-8")
    for secret in (
        "sk-SUPER-SECRET-TOKEN",
        "SECRET PROMPT TEXT",
        "SECRET STDOUT TEXT",
        "SECRET STDERR TEXT",
        "SECRET SELF REPORT",
        "SECRET TOOL ARG",
        "SECRET TOOL RESULT",
    ):
        assert secret not in raw_ledger
        assert secret not in raw_summary
    assert record["tool_calls"]["by_name"] == {"other": 1, "read": 1}
    assert record["tool_calls"]["total"] == 2
    allowed = {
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
    }
    assert set(record) == allowed
    assert "api_key" not in raw_ledger and "prompt" not in record


def test_invalid_model_and_tool_names_are_normalised(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    many = {f"tool-{index:02d}": 1 for index in range(40)}
    report = _report(
        model="bad model with spaces\nand newline",
        tool_calls={"total": 40, "errors": -3, "by_name": many},
    )
    record = record_usage(run_dir, ticket=_ticket(), outcome={"usage": report}, duration_ms=1)
    assert record["model"] is None
    calls = record["tool_calls"]
    assert calls["errors"] == 0
    assert calls["total"] == 40
    assert len(calls["by_name"]) <= 32
    assert sum(calls["by_name"].values()) == 40
    assert "other" in calls["by_name"]


def test_error_code_is_closed_and_invalid_values_are_dropped(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    record = record_usage(
        run_dir, ticket=_ticket(), outcome={}, duration_ms=0, error_code="timeout"
    )
    assert record["error_code"] == "timeout"
    record2 = record_usage(
        run_dir, ticket=_ticket(), outcome={}, duration_ms=0, error_code="not-a-code"
    )
    assert record2["error_code"] is None


def test_record_usage_with_direct_executor(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    report = {
        "reporter": "anthropic",
        "harness": None,
        "model": "claude-opus-5-5",
        "tokens": {"input": 10, "output": 2, "cache_read": 0, "cache_write": 0, "total": 12},
        "cost": {"usd": None, "source": "none"},
        "requests": 1,
        "tool_calls": None,
    }
    record = record_usage(
        run_dir, ticket=_ticket(executor="direct"), outcome={"usage": report}, duration_ms=7
    )
    assert record["executor"] == "direct"
    assert record["harness"] is None
    assert record["reporter"] == "anthropic"
    assert record["cost"] == {"usd": None, "source": "none"}
    assert record["tool_calls"] is None
    assert record["requests"] == 1
    summary = load_usage_summary(run_dir)
    assert summary is not None
    assert summary["totals"]["cost_usd"] is None
    assert summary["totals"]["cost_complete"] is False
    assert summary["by_harness"]["none"]["records"] == 1


# --------------------------------------------------------------------------- #
# [usage] configuration
# --------------------------------------------------------------------------- #


def _config(tmp_path: Path, body: str = "") -> Any:
    path = tmp_path / "se.toml"
    path.write_text(body, encoding="utf-8")
    return load_config(path)


def test_usage_config_defaults(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert config.usage.enabled is True
    assert config.usage.retention_days == 30


def test_usage_config_overrides(tmp_path: Path) -> None:
    config = _config(tmp_path, "[usage]\nenabled = false\nretention_days = 7\n")
    assert config.usage.enabled is False
    assert config.usage.retention_days == 7


@pytest.mark.parametrize(
    "body",
    [
        '[usage]\nenabled = "yes"\n',
        "[usage]\nenabled = 1\n",
        "[usage]\nretention_days = 0\n",
        "[usage]\nretention_days = -3\n",
        '[usage]\nretention_days = "7"\n',
        "[usage]\nunknown_key = 1\n",
    ],
)
def test_usage_config_rejects_invalid_values(tmp_path: Path, body: str) -> None:
    with pytest.raises((TypeError, ValueError)):
        _config(tmp_path, body)


def test_tool_calls_total_is_normalised_to_the_by_name_sum(tmp_path: Path) -> None:
    """QA NIT: the documented ``sum(by_name) == total`` invariant always holds."""
    run_dir = _run_dir(tmp_path)
    report = _report(tool_calls={"total": 100, "errors": 2, "by_name": {"read": 1}})
    record = record_usage(run_dir, ticket=_ticket(), outcome={"usage": report}, duration_ms=1)
    assert record["tool_calls"] == {
        "total": 100,
        "errors": 2,
        "by_name": {"other": 99, "read": 1},
    }
    assert sum(record["tool_calls"]["by_name"].values()) == record["tool_calls"]["total"] == 100

    counts_above_total = _report(tool_calls={"total": 1, "errors": 0, "by_name": {"read": 3}})
    record2 = record_usage(
        run_dir, ticket=_ticket(), outcome={"usage": counts_above_total}, duration_ms=1
    )
    assert record2["tool_calls"] == {"total": 3, "errors": 0, "by_name": {"read": 3}}

    capped = _report(
        tool_calls={"total": 40, "errors": 0, "by_name": {f"tool-{i}": 1 for i in range(40)}}
    )
    record3 = record_usage(run_dir, ticket=_ticket(), outcome={"usage": capped}, duration_ms=1)
    calls = record3["tool_calls"]
    assert len(calls["by_name"]) <= 32
    assert sum(calls["by_name"].values()) == calls["total"] == 40


def test_validator_rejects_cross_field_inconsistencies(tmp_path: Path) -> None:
    run_dir = _run_dir(tmp_path)
    base = record_usage(run_dir, ticket=_ticket(), outcome={"usage": _report()}, duration_ms=1)

    bad_total = json.loads(json.dumps(base))
    bad_total["tokens"]["total"] = 999
    with pytest.raises(ValueError, match="tokens.total"):
        validate_usage_record(bad_total)

    bad_calls = json.loads(json.dumps(base))
    bad_calls["tool_calls"]["total"] = 99
    with pytest.raises(ValueError, match="by_name"):
        validate_usage_record(bad_calls)

    with pytest.raises(ValueError, match="retention_days"):
        record_usage(run_dir, ticket=_ticket(), outcome={}, duration_ms=1, retention_days=10**9)
