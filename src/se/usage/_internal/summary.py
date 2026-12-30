"""Aggregation and read-only loading for the usage ledger (#157 / D-129).

Only records with ``status == "reported"`` contribute to token, cost, request
and tool-call totals.  ``unavailable`` records are still counted (and listed in
``degraded``) so an operator can see where usage could not be observed without
mistaking those places for zero consumption.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .contract import (
    MAX_RETENTION_DAYS,
    USAGE_RECORD_SCHEMA_VERSION,
    USAGE_SUMMARY_SCHEMA_VERSION,
    validate_usage_record,
    validate_usage_summary,
)

_TOKEN_KEYS = ("input", "output", "cache_read", "cache_write", "total")


def _empty_bucket() -> dict[str, Any]:
    return {
        "records": 0,
        "reported": 0,
        "unavailable": 0,
        "tokens": {key: 0 for key in _TOKEN_KEYS},
        "cost_usd": None,
        "cost_known_records": 0,
        "cost_complete": False,
        "requests": 0,
        "requests_known_records": 0,
        "tool_calls": {"total": 0, "errors": 0, "by_name": {}},
        "tool_calls_known_records": 0,
        "duration_ms": 0,
    }


def _accumulate(bucket: dict[str, Any], record: Mapping[str, Any]) -> None:
    bucket["records"] += 1
    bucket["duration_ms"] += int(record["duration_ms"])
    if record["status"] != "reported":
        bucket["unavailable"] += 1
        return
    bucket["reported"] += 1
    for key in _TOKEN_KEYS:
        bucket["tokens"][key] += int(record["tokens"][key])
    cost = record["cost"]
    if cost["usd"] is not None:
        bucket["cost_known_records"] += 1
        bucket["cost_usd"] = float(bucket["cost_usd"] or 0.0) + float(cost["usd"])
    requests = record["requests"]
    if requests is not None:
        bucket["requests"] += int(requests)
        bucket["requests_known_records"] += 1
    calls = record["tool_calls"]
    if calls is not None:
        bucket["tool_calls_known_records"] += 1
        bucket["tool_calls"]["total"] += int(calls["total"])
        bucket["tool_calls"]["errors"] += int(calls["errors"])
        for name, count in calls["by_name"].items():
            by_name = bucket["tool_calls"]["by_name"]
            by_name[name] = by_name.get(name, 0) + int(count)


def _finalize_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    # "complete" means every record in the bucket supplied a reported cost:
    # any unavailable record makes the cost picture incomplete as well.
    bucket["cost_complete"] = (
        bucket["records"] > 0
        and bucket["unavailable"] == 0
        and bucket["cost_known_records"] == bucket["reported"]
    )
    bucket["tool_calls"]["by_name"] = dict(sorted(bucket["tool_calls"]["by_name"].items()))
    return bucket


def _ticket_row(record: Mapping[str, Any]) -> dict[str, Any]:
    calls = record["tool_calls"]
    return {
        "ticket": record["ticket"],
        "task_id": record["task_id"],
        "attempt": record["attempt"],
        "node": record["node"],
        "kind": record["kind"],
        "role": record["role"],
        "executor": record["executor"],
        "harness": record["harness"],
        "reporter": record["reporter"],
        "status": record["status"],
        "model": record["model"],
        "tokens": dict(record["tokens"]),
        "cost_usd": record["cost"]["usd"],
        "cost_source": record["cost"]["source"],
        "requests": record["requests"],
        "tool_calls": None if calls is None else calls["total"],
        "tool_call_errors": None if calls is None else calls["errors"],
        "duration_ms": record["duration_ms"],
        "error_code": record["error_code"],
        "recorded_at": record["recorded_at"],
    }


def _parse_recorded_at(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _iso_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def summarize_usage(
    records: Sequence[Mapping[str, Any]],
    *,
    run_id: str,
    generated_at: str,
    retention_days: int = 30,
) -> dict[str, Any]:
    """Aggregate ``usage-record/1`` *records* into a ``usage-summary/1`` mapping.

    Every record is validated first: an invalid record is a programming/contract
    error (``ValueError``) rather than silently folded into totals.
    """
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id 必须是非空字符串")
    if not isinstance(generated_at, str) or not generated_at.strip():
        raise ValueError("generated_at 必须是非空字符串")
    if type(retention_days) is not int or not 1 <= retention_days <= MAX_RETENTION_DAYS:
        raise ValueError(
            f"retention_days 必须是 1..{MAX_RETENTION_DAYS} 的整数，当前为 {retention_days!r}"
        )

    validated: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise ValueError(f"records[{index}] 不是对象：{type(record).__name__}")
        validate_usage_record(record)
        validated.append(dict(record))
    validated.sort(key=lambda item: int(item["seq"]))

    totals = _empty_bucket()
    by_executor: dict[str, dict[str, Any]] = {}
    by_harness: dict[str, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    degraded: list[str] = []
    latest: datetime | None = None

    for record in validated:
        _accumulate(totals, record)
        _accumulate(by_executor.setdefault(record["executor"], _empty_bucket()), record)
        harness_key = record["harness"] if record["harness"] is not None else "none"
        _accumulate(by_harness.setdefault(harness_key, _empty_bucket()), record)
        model_key = record["model"] if record["model"] is not None else "unknown"
        _accumulate(by_model.setdefault(model_key, _empty_bucket()), record)
        rows.append(_ticket_row(record))
        if record["status"] == "unavailable":
            degraded.append(record["ticket"])
        moment = _parse_recorded_at(record["recorded_at"])
        if moment is not None and (latest is None or moment > latest):
            latest = moment

    expires_at = _iso_utc(latest + timedelta(days=retention_days)) if latest is not None else None
    summary: dict[str, Any] = {
        "schema_version": USAGE_SUMMARY_SCHEMA_VERSION,
        "run_id": run_id,
        "generated_at": generated_at,
        "records": len(validated),
        "reported_records": totals["reported"],
        "unavailable_records": totals["unavailable"],
        "totals": _finalize_bucket(totals),
        "by_executor": {key: _finalize_bucket(value) for key, value in by_executor.items()},
        "by_harness": {key: _finalize_bucket(value) for key, value in by_harness.items()},
        "by_model": {key: _finalize_bucket(value) for key, value in by_model.items()},
        "by_ticket": rows,
        "degraded": degraded,
        "retention": {"days": retention_days, "expires_at": expires_at},
    }
    validate_usage_summary(summary)
    return summary


def load_usage(run_dir: str | Path) -> list[dict[str, Any]]:
    """Read ``usage.jsonl`` records; malformed lines are skipped (read-only)."""
    path = Path(run_dir) / "usage.jsonl"
    if not path.is_file():
        return []
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    records: list[dict[str, Any]] = []
    for raw_line in raw.splitlines():
        try:
            line = raw_line.decode("utf-8")
        except UnicodeDecodeError:
            continue
        stripped = line.strip()
        if not stripped:
            continue
        try:
            loaded = json.loads(stripped)
        except ValueError:
            continue
        if not isinstance(loaded, Mapping):
            continue
        try:
            validate_usage_record(loaded)
        except ValueError:
            continue
        records.append(dict(loaded))
    return records


def load_usage_summary(run_dir: str | Path) -> dict[str, Any] | None:
    """Read ``usage.json``; missing, unreadable or invalid → ``None``."""
    path = Path(run_dir) / "usage.json"
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(loaded, Mapping):
        return None
    try:
        validate_usage_summary(loaded)
    except ValueError:
        return None
    return dict(loaded)


__all__ = [
    "USAGE_RECORD_SCHEMA_VERSION",
    "USAGE_SUMMARY_SCHEMA_VERSION",
    "load_usage",
    "load_usage_summary",
    "summarize_usage",
]
