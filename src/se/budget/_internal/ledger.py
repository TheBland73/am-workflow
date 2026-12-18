"""Budget spend ledger, evaluation and human rendering (#158)."""

from __future__ import annotations

import dataclasses
import json
import math
import os
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from ...ops import append_audit, ops_dir
from .policy import (
    BUDGET_STATUS_SCHEMA_VERSION,
    SPEND_SCHEMA_VERSION,
    BudgetPolicy,
    iso_utc,
    parse_now,
)

_SCOPE_ORDER = {"run": 0, "ticket": 1, "role": 2, "global": 3}
_FLOAT_MAX = 1.7976931348623157e308


def _safe_ratio(spent: float, limit: float) -> float:
    """``spent / limit`` clamped to a finite float (huge ints / tiny limits)."""
    try:
        ratio = spent / limit
    except OverflowError:
        return _FLOAT_MAX
    return ratio if math.isfinite(ratio) else _FLOAT_MAX


def budget_dir(runs_dir: str | os.PathLike[str]) -> Path:
    """Return the budget sidecar directory (``<ops_dir>/budget``)."""
    return ops_dir(runs_dir) / "budget"


def ledger_path(runs_dir: str | os.PathLike[str]) -> Path:
    """Return ``<ops_dir>/budget/ledger.jsonl`` for *runs_dir*."""
    return budget_dir(runs_dir) / "ledger.jsonl"


def _is_nonneg_int(value: Any) -> bool:
    return type(value) is int and value >= 0


def _is_nonneg_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) >= 0


def _nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _valid_event(row: Any) -> bool:
    if not isinstance(row, Mapping):
        return False
    if type(row.get("seq")) is not int or row["seq"] < 1:
        return False
    if not _nonempty(row.get("run_id")) or not _nonempty(row.get("ticket_id")):
        return False
    if not _is_nonneg_int(row.get("tokens")):
        return False
    cost = row.get("cost_usd")
    if cost is not None and not _is_nonneg_number(cost):
        return False
    return True


def load_ledger(runs_dir: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Read valid spend events sorted by ``seq``; missing file → [], bad lines skip."""
    try:
        lines = ledger_path(runs_dir).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if _valid_event(row):
            rows.append(dict(row))
    rows.sort(key=lambda item: item["seq"])
    return rows


def _next_seq(path: Path) -> int:
    highest = 0
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return 1
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if _valid_event(row) and row["seq"] > highest:
            highest = row["seq"]
    return highest + 1


def _breach(
    scope: str, key: str | None, metric: str, spent: float, limit: float, warn_percent: int
) -> dict[str, Any] | None:
    if limit <= 0:
        return None
    if spent >= limit:
        state = "exceeded"
    elif spent * 100 >= limit * warn_percent:
        state = "warn"
    else:
        return None
    return {
        "scope": scope,
        "key": key,
        "metric": metric,
        "limit": limit,
        "spent": spent,
        "ratio": _safe_ratio(spent, limit),
        "state": state,
    }


def evaluate_budget(
    runs_dir: str | os.PathLike[str],
    *,
    policy: BudgetPolicy | None = None,
    run_id: str | None = None,
    now: str | datetime | None = None,
) -> dict[str, Any]:
    """Evaluate token/USD budgets for run/ticket/role/global scopes."""
    active = policy if policy is not None else BudgetPolicy()
    moment = parse_now(now)
    events = load_ledger(runs_dir)
    breaches: list[dict[str, Any]] = []

    global_tokens = sum(int(event["tokens"]) for event in events)
    global_cost = round(
        sum(float(event["cost_usd"]) for event in events if event.get("cost_usd") is not None), 12
    )
    global_runs = len({str(event["run_id"]) for event in events})
    global_summary = {
        "tokens": global_tokens,
        "cost_usd": global_cost,
        "runs": global_runs,
        "records": len(events),
    }

    run_summary: dict[str, Any] | None = None
    by_ticket: dict[str, dict[str, Any]] = {}
    by_role: dict[str, dict[str, Any]] = {}
    if run_id is not None:
        selected = [event for event in events if event.get("run_id") == run_id]
        run_tokens = sum(int(event["tokens"]) for event in selected)
        run_cost = round(
            sum(
                float(event["cost_usd"]) for event in selected if event.get("cost_usd") is not None
            ),
            12,
        )
        run_summary = {
            "run_id": run_id,
            "tokens": run_tokens,
            "cost_usd": run_cost,
            "records": len(selected),
        }
        for event in selected:
            ticket = str(event["ticket_id"])
            bucket = by_ticket.setdefault(
                ticket,
                {"tokens": 0, "cost_usd": 0.0, "role": event.get("role"), "records": 0},
            )
            bucket["tokens"] += int(event["tokens"])
            bucket["records"] += 1
            if event.get("cost_usd") is not None:
                bucket["cost_usd"] = round(bucket["cost_usd"] + float(event["cost_usd"]), 12)
            if bucket.get("role") is None and event.get("role") is not None:
                bucket["role"] = event.get("role")
            role = event.get("role")
            role_key = role if isinstance(role, str) and role.strip() else "unknown"
            role_bucket = by_role.setdefault(role_key, {"tokens": 0, "cost_usd": 0.0, "records": 0})
            role_bucket["tokens"] += int(event["tokens"])
            role_bucket["records"] += 1
            if event.get("cost_usd") is not None:
                role_bucket["cost_usd"] = round(
                    role_bucket["cost_usd"] + float(event["cost_usd"]), 12
                )

    if active.enabled:
        if run_summary is not None:
            for metric, spent, limit in (
                ("tokens", run_summary["tokens"], active.run_tokens),
                ("cost_usd", run_summary["cost_usd"], active.run_cost_usd),
            ):
                hit = _breach("run", None, metric, spent, limit, active.warn_percent)
                if hit is not None:
                    breaches.append(hit)
            for ticket in sorted(by_ticket):
                bucket = by_ticket[ticket]
                for metric, spent, limit in (
                    ("tokens", bucket["tokens"], active.ticket_tokens),
                    ("cost_usd", bucket["cost_usd"], active.ticket_cost_usd),
                ):
                    hit = _breach("ticket", ticket, metric, spent, limit, active.warn_percent)
                    if hit is not None:
                        breaches.append(hit)
            for role in sorted(by_role):
                bucket = by_role[role]
                for metric, spent, limit in (
                    ("tokens", bucket["tokens"], active.role_tokens),
                    ("cost_usd", bucket["cost_usd"], active.role_cost_usd),
                ):
                    hit = _breach("role", role, metric, spent, limit, active.warn_percent)
                    if hit is not None:
                        breaches.append(hit)
        for metric, spent, limit in (
            ("tokens", global_summary["tokens"], active.global_tokens),
            ("cost_usd", global_summary["cost_usd"], active.global_cost_usd),
        ):
            hit = _breach("global", None, metric, spent, limit, active.warn_percent)
            if hit is not None:
                breaches.append(hit)

    breaches.sort(
        key=lambda item: (
            _SCOPE_ORDER[item["scope"]],
            item["key"] or "",
            0 if item["metric"] == "tokens" else 1,
        )
    )
    return {
        "schema_version": BUDGET_STATUS_SCHEMA_VERSION,
        "generated_at": iso_utc(moment),
        "enabled": active.enabled,
        "policy": dataclasses.asdict(active),
        "run": run_summary,
        "by_ticket": by_ticket,
        "by_role": by_role,
        "global": global_summary,
        "breaches": breaches,
        "exceeded": any(item["state"] == "exceeded" for item in breaches),
    }


def _audit_crossings(
    runs_dir: str | os.PathLike[str],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    actor: str,
    now: str,
    run_id: str,
) -> None:
    previous = {
        (item["scope"], item["key"], item["metric"]): item["state"]
        for item in before.get("breaches", [])
    }
    for item in after.get("breaches", []):
        key = (item["scope"], item["key"], item["metric"])
        state = item["state"]
        prior = previous.get(key)
        if state == "exceeded" and prior != "exceeded":
            event = "budget.exceeded"
        elif state == "warn" and prior not in {"warn", "exceeded"}:
            event = "budget.warn"
        else:
            continue
        append_audit(
            runs_dir,
            event=event,
            actor=actor,
            run_id=run_id,
            details={**item, "state": state, "actor": actor},
            now=now,
        )


def record_spend(
    runs_dir: str | os.PathLike[str],
    *,
    run_id: str,
    ticket_id: str,
    task_id: str | None = None,
    role: str | None = None,
    tokens: int = 0,
    cost_usd: float | None = None,
    provider: str | None = None,
    model: str | None = None,
    recorded_at: str | datetime | None = None,
    policy: BudgetPolicy | None = None,
    actor: str = "orchestrator",
) -> dict[str, Any]:
    """Append one spend event and audit threshold crossings (when *policy* given)."""
    if not _nonempty(run_id):
        raise ValueError(f"run_id 必须是非空字符串，当前为 {run_id!r}")
    if not _nonempty(ticket_id):
        raise ValueError(f"ticket_id 必须是非空字符串，当前为 {ticket_id!r}")
    for label, value in (
        ("task_id", task_id),
        ("role", role),
        ("provider", provider),
        ("model", model),
    ):
        if value is not None and not _nonempty(value):
            raise ValueError(f"{label} 必须为 None 或非空字符串，当前为 {value!r}")
    if not _is_nonneg_int(tokens):
        raise ValueError(f"tokens 必须是非负整数，当前为 {tokens!r}")
    if cost_usd is not None and not _is_nonneg_number(cost_usd):
        raise ValueError(f"cost_usd 必须为 None 或非负有限数字，当前为 {cost_usd!r}")
    if not _nonempty(actor):
        raise ValueError(f"actor 必须是非空字符串，当前为 {actor!r}")
    moment = parse_now(recorded_at)
    stamp = iso_utc(moment)
    before = (
        evaluate_budget(runs_dir, policy=policy, run_id=run_id, now=moment)
        if policy is not None and policy.enabled
        else None
    )
    path = ledger_path(runs_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "schema_version": SPEND_SCHEMA_VERSION,
        "seq": _next_seq(path),
        "recorded_at": stamp,
        "run_id": run_id,
        "ticket_id": ticket_id,
        "task_id": task_id,
        "role": role,
        "tokens": tokens,
        "cost_usd": None if cost_usd is None else float(cost_usd),
        "provider": provider,
        "model": model,
    }
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    if before is not None and policy is not None:
        after = evaluate_budget(runs_dir, policy=policy, run_id=run_id, now=moment)
        _audit_crossings(runs_dir, before, after, actor=actor, now=stamp, run_id=run_id)
    return event
