"""Usage ledger writer (#157 / D-110, D-113, D-114).

``record_usage`` appends one validated ``usage-record/1`` line to
``runs/<run-id>/usage.jsonl`` and atomically rewrites ``usage.json`` (a
``usage-summary/1`` aggregate).  The ledger is a *side channel*: the caller
(orchestrator) treats every failure as best-effort and never lets it change a
verdict, an attempt count, the run status or the seal.

Sanitisation is enforced here, at the single ledger boundary: only allow-listed
scalar fields are copied out of the executor's usage report, tool names are
allow-listed/bounded, model ids are allow-listed/truncated, and the completed
record is validated against ``usage-record/1`` (unknown keys are rejected).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .contract import (
    MAX_RETENTION_DAYS,
    USAGE_ERROR_CODES,
    USAGE_EXECUTORS,
    USAGE_RECORD_SCHEMA_VERSION,
    USAGE_REPORTERS,
    validate_usage_record,
)
from .summary import load_usage, summarize_usage

#: Sanitisation limits/helpers enforced at the ledger boundary (D-113).
MAX_TOOL_NAMES = 32
MAX_MODEL_LEN = 80
_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,79}$")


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
    ``other``.  ``sum(by_name.values())`` always equals ``total``: when the
    harness reports a total larger than the named breakdown, the difference is
    folded into ``other``; a smaller reported total is raised to the sum.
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
    reported_total = _clean(total)
    counted = sum(cleaned.values())
    if reported_total > counted:
        cleaned["other"] = cleaned.get("other", 0) + (reported_total - counted)
    total_value = max(reported_total, counted)
    if len(cleaned) > MAX_TOOL_NAMES:
        ordered = sorted(cleaned.items(), key=lambda item: (-item[1], item[0]))
        kept = dict(ordered[: MAX_TOOL_NAMES - 1])
        overflow = sum(count for _, count in ordered[MAX_TOOL_NAMES - 1 :])
        if overflow:
            kept["other"] = kept.get("other", 0) + overflow
        cleaned = kept
    return {
        "total": total_value,
        "errors": min(_clean(errors), total_value),
        "by_name": dict(sorted(cleaned.items())),
    }


_HARNESS_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
_VALID_ERROR_CODES = frozenset(USAGE_ERROR_CODES)
_VALID_REPORTERS = frozenset(USAGE_REPORTERS) - {"none"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _nonneg_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(int(value), 0)


def _usd(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    amount = float(value)
    if amount != amount or amount in (float("inf"), float("-inf")) or amount < 0:
        return None
    return amount


def _harness_label(value: Any) -> str | None:
    if isinstance(value, str) and _HARNESS_RE.fullmatch(value.strip()):
        return value.strip()
    return None


def _text(value: Any, fallback: str) -> str:
    if isinstance(value, str) and value.strip():
        return value.strip()[:200]
    return fallback


def _build_record(
    *,
    run_id: str,
    seq: int,
    ticket: Mapping[str, Any],
    outcome: Mapping[str, Any] | None,
    duration_ms: int,
    error_code: str | None,
    recorded_at: str,
    harness: str | None,
) -> dict[str, Any]:
    outcome_map: Mapping[str, Any] = outcome if isinstance(outcome, Mapping) else {}
    report = outcome_map.get("usage")
    reported = isinstance(report, Mapping)
    reporter = "none"
    status = "unavailable"
    tokens = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "total": 0}
    cost: dict[str, Any] = {"usd": None, "source": "none"}
    requests: int | None = None
    tool_calls: dict[str, Any] | None = None
    model: str | None = None
    report_harness: str | None = None

    if reported and isinstance(report, Mapping):
        candidate = report.get("reporter")
        if isinstance(candidate, str) and candidate in _VALID_REPORTERS:
            reporter = candidate
            status = "reported"
            raw_tokens = report.get("tokens")
            if isinstance(raw_tokens, Mapping):
                tokens = {
                    "input": _nonneg_int(raw_tokens.get("input")),
                    "output": _nonneg_int(raw_tokens.get("output")),
                    "cache_read": _nonneg_int(raw_tokens.get("cache_read")),
                    "cache_write": _nonneg_int(raw_tokens.get("cache_write")),
                }
                tokens["total"] = (
                    tokens["input"]
                    + tokens["output"]
                    + tokens["cache_read"]
                    + tokens["cache_write"]
                )
            raw_cost = report.get("cost")
            if isinstance(raw_cost, Mapping):
                usd = _usd(raw_cost.get("usd"))
                cost = {"usd": usd, "source": "reported" if usd is not None else "none"}
            raw_requests = report.get("requests")
            if type(raw_requests) is int and raw_requests >= 0:
                requests = raw_requests
            raw_tools = report.get("tool_calls")
            if isinstance(raw_tools, Mapping):
                by_name = raw_tools.get("by_name")
                tool_calls = sanitize_tool_calls(
                    raw_tools.get("total"),
                    raw_tools.get("errors"),
                    by_name if isinstance(by_name, Mapping) else {},
                )
            model = sanitize_model(report.get("model"))
            report_harness = _harness_label(report.get("harness"))

    executor = ticket.get("executor")
    if executor not in USAGE_EXECUTORS:
        executor = "cli"
    attempt_raw = ticket.get("attempt_no")
    if attempt_raw is None:
        attempt_raw = ticket.get("attempt")
    attempt = attempt_raw if type(attempt_raw) is int and attempt_raw >= 1 else 1
    record: dict[str, Any] = {
        "schema_version": USAGE_RECORD_SCHEMA_VERSION,
        "run_id": _text(run_id, "unknown-run"),
        "seq": seq,
        "recorded_at": _text(recorded_at, _now_iso()),
        "ticket": _text(ticket.get("id"), "unknown-ticket"),
        "task_id": _text(ticket.get("task_id"), "unknown-task"),
        "attempt": attempt,
        "node": _text(ticket.get("node_id"), "unknown-node"),
        "kind": _text(ticket.get("kind"), "unknown"),
        "role": _text(ticket.get("role"), "unknown"),
        "executor": executor,
        "harness": report_harness or _harness_label(harness),
        "status": status,
        "reporter": reporter,
        "model": model,
        "tokens": tokens,
        "cost": cost,
        "requests": requests,
        "tool_calls": tool_calls,
        "duration_ms": _nonneg_int(duration_ms),
        "error_code": error_code if error_code in _VALID_ERROR_CODES else None,
    }
    validate_usage_record(record)
    return record


def _write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """Same-directory temp + fsync + replace (D-015 style), bounded Windows retry."""
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    attempt = 0
    while True:
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, path)
            return
        except PermissionError:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            if attempt >= 5:
                raise
            time.sleep(0.01 * (2**attempt))
            attempt += 1
        except BaseException:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise


def record_usage(
    run_dir: str | Path,
    *,
    ticket: Mapping[str, Any],
    outcome: Mapping[str, Any] | None,
    duration_ms: int,
    error_code: str | None = None,
    recorded_at: str | None = None,
    retention_days: int = 30,
    harness: str | None = None,
) -> dict[str, Any]:
    """Append one usage record and refresh ``usage.json``; return the record.

    Raises on I/O or contract errors; the orchestrator catches them
    (best-effort side channel, D-114).  ``retention_days`` must be a positive
    integer.
    """
    run_path = Path(run_dir)
    if not run_path.is_dir():
        raise FileNotFoundError(f"run 目录不存在：{run_path}")
    if type(retention_days) is not int or not 1 <= retention_days <= MAX_RETENTION_DAYS:
        raise ValueError(
            f"retention_days 必须是 1..{MAX_RETENTION_DAYS} 的整数，当前为 {retention_days!r}"
        )
    records = load_usage(run_path)
    seq = max((int(record["seq"]) for record in records), default=0) + 1
    stamp = recorded_at if isinstance(recorded_at, str) and recorded_at.strip() else _now_iso()
    record = _build_record(
        run_id=run_path.name,
        seq=seq,
        ticket=ticket,
        outcome=outcome,
        duration_ms=duration_ms,
        error_code=error_code,
        recorded_at=stamp,
        harness=harness,
    )
    ledger_path = run_path / "usage.jsonl"
    with ledger_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    records.append(record)
    summary = summarize_usage(
        records,
        run_id=run_path.name,
        generated_at=stamp,
        retention_days=retention_days,
    )
    _write_json_atomic(run_path / "usage.json", summary)
    return record


__all__ = ["record_usage"]
