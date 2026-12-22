"""Pluggable provider-bill reconciliation against the budget ledger (#158).

A *statement* is a list of rows ``{provider, tokens, cost_usd}`` supplied as
JSONL (one object per line) or CSV (header ``provider,tokens,cost_usd``).
Callers may pass ``adapter=...`` — any callable ``(Path) -> Sequence[Mapping]`` —
to plug in another provider's invoice format without touching this module.
"""

from __future__ import annotations

import csv
import json
import os
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from ...ops import append_audit
from .ledger import load_ledger
from .policy import RECONCILE_SCHEMA_VERSION, iso_utc, parse_now

StatementAdapter = Callable[[Path], Sequence[Mapping[str, Any]]]
_TOLERANCE = 1e-9
_COST_FIELDS = ("cost_usd", "cost", "amount_usd")


def _nonneg_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    number = float(value)
    return number == number and number not in (float("inf"), float("-inf")) and number >= 0


def jsonl_statement_adapter(path: Path) -> list[dict[str, Any]]:
    """Default adapter for ``.jsonl`` statements (one JSON object per line)."""
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"statement 第 {number} 行不是合法 JSON：{exc}") from exc
        if not isinstance(row, Mapping):
            raise ValueError(f"statement 第 {number} 行必须是 JSON 对象")
        rows.append(dict(row))
    return rows


def csv_statement_adapter(path: Path) -> list[dict[str, Any]]:
    """Default adapter for ``.csv`` statements (header ``provider,tokens,cost_usd``)."""
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError("statement CSV 缺少表头")
        fields = {name.strip(): name for name in reader.fieldnames if name is not None}
        if "provider" not in fields:
            raise ValueError("statement CSV 表头缺少 provider 列")
        if "tokens" not in fields and not any(key in fields for key in _COST_FIELDS):
            raise ValueError("statement CSV 表头至少要有 tokens 或 cost_usd 列")
        rows: list[dict[str, Any]] = []
        for number, raw in enumerate(reader, start=2):
            row: dict[str, Any] = {
                "provider": (raw.get(fields["provider"]) or "").strip(),
            }
            try:
                row["tokens"] = (
                    int((raw.get(fields["tokens"]) or "0").strip()) if "tokens" in fields else 0
                )
            except ValueError as exc:
                raise ValueError(f"statement CSV 第 {number} 行 tokens 非法") from exc
            cost_field = next((key for key in _COST_FIELDS if key in fields), None)
            if cost_field is not None:
                text = (raw.get(fields[cost_field]) or "").strip()
                try:
                    row["cost_usd"] = float(text) if text else 0.0
                except ValueError as exc:
                    raise ValueError(f"statement CSV 第 {number} 行 cost_usd 非法") from exc
            else:
                row["cost_usd"] = 0.0
            rows.append(row)
        return rows


def _validate_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        raise ValueError("statement 为空：至少需要一行 provider 记录")
    clean: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, Mapping):
            raise ValueError(f"statement 第 {index} 行必须是对象")
        provider = row.get("provider")
        if not isinstance(provider, str) or not provider.strip():
            raise ValueError(f"statement 第 {index} 行缺少 provider")
        tokens = row.get("tokens", 0)
        if type(tokens) is not int or tokens < 0:
            raise ValueError(f"statement 第 {index} 行 tokens 必须是非负整数，当前为 {tokens!r}")
        cost = row.get("cost_usd", 0.0)
        if not _nonneg_number(cost):
            raise ValueError(
                f"statement 第 {index} 行 cost_usd 必须是非负有限数字，当前为 {cost!r}"
            )
        clean.append({"provider": provider.strip(), "tokens": tokens, "cost_usd": float(cost)})
    return clean


def _rows_from_statement(
    path: Path, adapter: StatementAdapter | None, fmt: str | None
) -> list[dict[str, Any]]:
    if adapter is not None:
        rows = adapter(path)
        return _validate_rows(rows)
    if fmt is None:
        suffix = path.suffix.lower()
        if suffix == ".jsonl":
            fmt = "jsonl"
        elif suffix == ".csv":
            fmt = "csv"
        else:
            raise ValueError(
                f"无法从扩展名推断 statement 格式：{path.name}（用 format 指定 jsonl/csv）"
            )
    if fmt not in {"jsonl", "csv"}:
        raise ValueError(f"format 必须是 jsonl 或 csv，当前为 {fmt!r}")
    loader = jsonl_statement_adapter if fmt == "jsonl" else csv_statement_adapter
    return _validate_rows(loader(path))


def reconcile_statement(
    runs_dir: str | os.PathLike[str],
    statement_path: str | os.PathLike[str],
    *,
    adapter: StatementAdapter | None = None,
    format: str | None = None,
    now: str | datetime | None = None,
    actor: str = "cli",
) -> dict[str, Any]:
    """Compare a provider statement with the budget ledger, per provider."""
    path = Path(statement_path)
    if adapter is None and not path.is_file():
        raise FileNotFoundError(f"statement 不存在：{path}")
    rows = _rows_from_statement(path, adapter, format)
    moment = parse_now(now)
    events = load_ledger(runs_dir)

    ledger: dict[str, dict[str, Any]] = {}
    for event in events:
        provider = event.get("provider")
        name = provider if isinstance(provider, str) and provider.strip() else "unknown"
        bucket = ledger.setdefault(name, {"tokens": 0, "cost_usd": 0.0, "records": 0, "unknown": 0})
        bucket["tokens"] += int(event["tokens"])
        bucket["records"] += 1
        if event.get("cost_usd") is None:
            bucket["unknown"] += 1
        else:
            bucket["cost_usd"] = round(bucket["cost_usd"] + float(event["cost_usd"]), 12)

    statement: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = statement.setdefault(row["provider"], {"tokens": 0, "cost_usd": 0.0})
        bucket["tokens"] += int(row["tokens"])
        bucket["cost_usd"] = round(bucket["cost_usd"] + float(row["cost_usd"]), 12)

    providers: list[dict[str, Any]] = []
    ledger_unknown_total = sum(bucket["unknown"] for bucket in ledger.values())
    for name in sorted(set(ledger) | set(statement)):
        ledger_bucket = ledger.get(name, {"tokens": 0, "cost_usd": 0.0, "records": 0, "unknown": 0})
        statement_bucket = statement.get(name, {"tokens": 0, "cost_usd": 0.0})
        token_delta = statement_bucket["tokens"] - ledger_bucket["tokens"]
        cost_delta = round(statement_bucket["cost_usd"] - ledger_bucket["cost_usd"], 12)
        matched = (
            token_delta == 0 and abs(cost_delta) < _TOLERANCE and ledger_bucket["unknown"] == 0
        )
        providers.append(
            {
                "provider": name,
                "ledger_tokens": ledger_bucket["tokens"],
                "ledger_cost_usd": ledger_bucket["cost_usd"],
                "ledger_records": ledger_bucket["records"],
                "ledger_cost_unknown_records": ledger_bucket["unknown"],
                "statement_tokens": statement_bucket["tokens"],
                "statement_cost_usd": statement_bucket["cost_usd"],
                "token_delta": token_delta,
                "cost_delta": cost_delta,
                "matched": matched,
            }
        )
    ledger_only = sorted(set(ledger) - set(statement))
    statement_only = sorted(set(statement) - set(ledger))
    reconciled = (
        not ledger_only and not statement_only and all(item["matched"] for item in providers)
    )
    report = {
        "schema_version": RECONCILE_SCHEMA_VERSION,
        "generated_at": iso_utc(moment),
        "statement_path": str(path),
        "providers": providers,
        "ledger_only_providers": ledger_only,
        "statement_only_providers": statement_only,
        "ledger_cost_unknown_records": ledger_unknown_total,
        "reconciled": reconciled,
    }
    append_audit(
        runs_dir,
        event="budget.reconcile",
        actor=actor,
        run_id=None,
        details={
            "statement_path": str(path),
            "reconciled": reconciled,
            "providers": [item["provider"] for item in providers],
            "ledger_only_providers": ledger_only,
            "statement_only_providers": statement_only,
        },
        now=moment,
    )
    return report
