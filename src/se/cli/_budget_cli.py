"""Budget CLI handlers (``se budget status|ledger|reconcile``, #158)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from se import budget as budget_api


def _json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def _render_reconcile(report: dict[str, Any]) -> str:
    lines = [
        f"budget reconcile · {report.get('statement_path')} · reconciled={report.get('reconciled')}"
    ]
    for item in report.get("providers", []):
        mark = "OK" if item.get("matched") else "DIFF"
        lines.append(
            f"  [{mark}] {item.get('provider')} tokens ledger={item.get('ledger_tokens')} "
            f"statement={item.get('statement_tokens')} delta={item.get('token_delta')} "
            f"cost_delta={item.get('cost_delta')} unknown_cost={item.get('ledger_cost_unknown_records')}"
        )
    if report.get("ledger_only_providers"):
        lines.append("ledger_only: " + ", ".join(report["ledger_only_providers"]))
    if report.get("statement_only_providers"):
        lines.append("statement_only: " + ", ".join(report["statement_only_providers"]))
    return "\n".join(lines)


def run(args: Any, config: Any, runs_dir: Path) -> int:
    """Dispatch one ``se budget`` subcommand; returns the CLI exit code."""
    sub = getattr(args, "budget_command", None)
    if sub == "status":
        status = budget_api.evaluate_budget(runs_dir, policy=config.budget, run_id=args.run)
        if args.as_json:
            _json(status)
        else:
            print(budget_api.render_budget_status(status))
        return 0
    if sub == "ledger":
        events = budget_api.load_ledger(runs_dir)
        if args.run:
            events = [event for event in events if event.get("run_id") == args.run]
        if args.as_json:
            _json(events)
        else:
            if not events:
                print("（暂无预算账本记录）")
            for event in events:
                print(
                    f"#{event.get('seq')} {event.get('recorded_at')} run={event.get('run_id')} "
                    f"ticket={event.get('ticket_id')} role={event.get('role')} "
                    f"tokens={event.get('tokens')} cost_usd={event.get('cost_usd')}"
                )
        return 0
    if sub == "reconcile":
        report = budget_api.reconcile_statement(
            runs_dir,
            args.statement,
            format=getattr(args, "format", None),
            actor="cli",
        )
        if args.as_json:
            _json(report)
        else:
            print(_render_reconcile(report))
        return 0 if report.get("reconciled") else 1
    return 2
