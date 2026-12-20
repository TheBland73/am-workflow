"""Read-only query helpers for the usage ledger (#157 / D-112, D-113).

``summary_for_run`` prefers the on-disk ``usage.json`` snapshot and falls back
to re-summarising ``usage.jsonl`` when the snapshot is missing, invalid or
behind the ledger (e.g. a crash between the append and the snapshot rewrite).
``render_usage_summary`` is the human-readable ``se usage show`` text.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .summary import load_usage, load_usage_summary, summarize_usage


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _manifest_retention_days(run_dir: Path) -> int | None:
    try:
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, Mapping):
        return None
    config = manifest.get("config")
    usage = config.get("usage") if isinstance(config, Mapping) else None
    days = usage.get("retention_days") if isinstance(usage, Mapping) else None
    return days if type(days) is int and days >= 1 else None


def summary_for_run(
    run_dir: str | Path,
    *,
    retention_days: int | None = None,
    generated_at: str | None = None,
) -> dict[str, Any] | None:
    """Return the best available ``usage-summary/1`` for *run_dir*, or ``None``.

    The on-disk ``usage.json`` is trusted only when it equals a read-only
    re-aggregation of ``usage.jsonl`` (same run id, record count, tokens, cost,
    groups, degraded list and retention).  Anything missing, corrupt, stale,
    tampered or belonging to another run is recomputed from the ledger;
    nothing is written back.
    """
    run_path = Path(run_dir)
    records = load_usage(run_path)
    summary = load_usage_summary(run_path)
    if not records:
        # An empty ledger is consistent only with an empty, same-run summary.
        if (
            summary is not None
            and retention_days is None
            and summary.get("records") == 0
            and summary.get("run_id") == run_path.name
        ):
            return summary
        return None
    days = retention_days
    if days is None:
        if summary is not None:
            candidate = summary.get("retention", {}).get("days")
            if type(candidate) is int and candidate >= 1:
                days = candidate
        if days is None:
            days = _manifest_retention_days(run_path) or 30
    if type(days) is not int or days < 1:
        days = 30
    stamp = generated_at
    if stamp is None and summary is not None:
        candidate_stamp = summary.get("generated_at")
        if isinstance(candidate_stamp, str) and candidate_stamp.strip():
            stamp = candidate_stamp
    if stamp is None:
        stamp = _now_iso()
    fresh = summarize_usage(
        records,
        run_id=run_path.name,
        generated_at=stamp,
        retention_days=days,
    )
    if summary is not None and summary == fresh:
        return summary
    return fresh


def _cost_text(totals: Mapping[str, Any]) -> str:
    usd = totals.get("cost_usd")
    known = totals.get("cost_known_records", 0)
    reported = totals.get("reported", 0)
    if usd is None:
        return "未上报（无已知成本）"
    label = "完整" if totals.get("cost_complete") else "不完整"
    return (
        f"USD {float(usd):.6f}（{label}：known {known}/{reported} reported；"
        f"cost_complete={'yes' if totals.get('cost_complete') else 'no'}）"
    )


def render_usage_summary(summary: Mapping[str, Any]) -> str:
    """Render one usage summary as the ``se usage show`` human text."""
    totals = summary["totals"]
    tokens = totals["tokens"]
    tools = totals["tool_calls"]
    lines: list[str] = [
        f"usage · run {summary['run_id']}",
        f"records: {summary['records']}（reported {summary['reported_records']}，"
        f"unavailable {summary['unavailable_records']}）",
        f"tokens: input={tokens['input']} output={tokens['output']} "
        f"cache_read={tokens['cache_read']} cache_write={tokens['cache_write']} total={tokens['total']}",
        f"cost: {_cost_text(totals)}",
        f"requests: {totals['requests']}（known {totals['requests_known_records']} 条）",
        f"tool_calls: total={tools['total']} errors={tools['errors']} "
        f"（known {totals['tool_calls_known_records']} 条）"
        + (
            " · " + ", ".join(f"{name}={count}" for name, count in tools["by_name"].items())
            if tools["by_name"]
            else ""
        ),
        f"duration_ms: {totals['duration_ms']}",
        f"retention: {summary['retention']['days']} 天（expires_at "
        f"{summary['retention']['expires_at'] or '—'}）",
    ]
    degraded = summary["degraded"]
    if degraded:
        shown = ", ".join(degraded[:6])
        more = f" …共 {len(degraded)} 条" if len(degraded) > 6 else ""
        lines.append(f"degraded: {shown}{more}")
    else:
        lines.append("degraded: none")
    lines.append("by_executor:")
    for name, bucket in summary["by_executor"].items():
        lines.append(
            f"  {name}: records={bucket['records']} reported={bucket['reported']} "
            f"unavailable={bucket['unavailable']} tokens.total={bucket['tokens']['total']} "
            f"cost={_cost_text(bucket)}"
        )
    lines.append("by_harness:")
    for name, bucket in summary["by_harness"].items():
        lines.append(
            f"  {name}: records={bucket['records']} tokens.total={bucket['tokens']['total']} "
            f"cost={_cost_text(bucket)}"
        )
    lines.append("by_ticket:")
    lines.append(
        "  ticket | executor | harness | reporter | status | tokens.total | cost_usd | "
        "requests | tool_calls | duration_ms"
    )
    for row in summary["by_ticket"]:
        cost = "—" if row["cost_usd"] is None else f"{row['cost_usd']:.6f}"
        lines.append(
            f"  {row['ticket']} | {row['executor']} | {row['harness'] or '-'} | "
            f"{row['reporter']} | {row['status']} | {row['tokens']['total']} | {cost} | "
            f"{row['requests'] if row['requests'] is not None else '-'} | "
            f"{row['tool_calls'] if row['tool_calls'] is not None else '-'} | {row['duration_ms']}"
        )
    return "\n".join(lines)


__all__ = ["render_usage_summary", "summary_for_run"]
