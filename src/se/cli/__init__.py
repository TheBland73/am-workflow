"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import se
from se import retention as retention_api
from se.config import load_config
from se.ops import read_audit


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--runs-dir", default=None, help="runs 根目录（默认取 se.toml paths.runs_dir）"
    )
    parser.add_argument("--config", default=argparse.SUPPRESS, help="se.toml 路径（默认当前目录）")


def _add_leaf(container: Any, name: str, help_text: str) -> argparse.ArgumentParser:
    parser = container.add_parser(name, help=help_text)
    _add_common(parser)
    return parser


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="se", description="本系统运行层编排器 CLI")
    parser.add_argument("--config", default=None, help="se.toml 路径（默认当前目录）")
    commands = parser.add_subparsers(dest="command", required=True)
    run_command = commands.add_parser("run", help="启动一个 run（D-021）")
    run_command.add_argument("--idea", required=True, help="一句话想法")
    run_command.add_argument("--config", default=argparse.SUPPRESS, help="se.toml 路径")

    gc_command = commands.add_parser("gc", help="清理已 sealed 的整 run（spec-infra §1.4）")
    _add_common(gc_command)
    gc_mode = gc_command.add_mutually_exclusive_group(required=True)
    gc_mode.add_argument("--older-than", default=None, help="按 sealed_at 早于 <N>d|<N>h|<N>m")
    gc_mode.add_argument("--all-sealed", action="store_true", help="删除全部已 sealed run")
    gc_command.add_argument("--dry-run", action="store_true", help="只打印将删除/跳过的 run")
    gc_command.add_argument("--yes", action="store_true", help="确认实际删除")
    gc_command.add_argument("--json", action="store_true", dest="as_json")

    retention_command = commands.add_parser("retention", help="运行产物保留策略（#158）")
    retention_sub = retention_command.add_subparsers(dest="retention_command", required=True)
    plan_parser = _add_leaf(retention_sub, "plan", "dry-run：按 [retention] 策略输出保留计划")
    plan_parser.add_argument("--json", action="store_true", dest="as_json")
    apply_parser = _add_leaf(retention_sub, "apply", "执行保留策略（先 plan；--yes 才真正执行）")
    apply_parser.add_argument("--yes", action="store_true")
    apply_parser.add_argument("--json", action="store_true", dest="as_json")
    pin_parser = _add_leaf(retention_sub, "pin", "人工标记一个 run 为保留（不被清理）")
    pin_parser.add_argument("run_id")
    pin_parser.add_argument("--reason", default=None)
    unpin_parser = _add_leaf(retention_sub, "unpin", "取消人工保留标记")
    unpin_parser.add_argument("run_id")
    pins_parser = _add_leaf(retention_sub, "pins", "列出人工保留标记")
    pins_parser.add_argument("--json", action="store_true", dest="as_json")
    restore_parser = _add_leaf(retention_sub, "restore", "把已归档的 run 恢复到 runs 目录")
    restore_parser.add_argument("run_id")
    audit_parser = _add_leaf(retention_sub, "audit", "查看治理操作审计（.se/audit.jsonl）")
    audit_parser.add_argument("--limit", type=int, default=None)
    audit_parser.add_argument("--json", action="store_true", dest="as_json")

    budget_command = commands.add_parser(
        "budget", help="成本预算状态、账本与 provider 对账（#158）"
    )
    budget_sub = budget_command.add_subparsers(dest="budget_command", required=True)
    budget_status_parser = _add_leaf(
        budget_sub, "status", "按 [budget] 策略评估各 scope 的 tokens/USD 预算"
    )
    budget_status_parser.add_argument("--run", default=None)
    budget_status_parser.add_argument("--json", action="store_true", dest="as_json")
    budget_ledger_parser = _add_leaf(
        budget_sub, "ledger", "列出预算账本事件（.se/budget/ledger.jsonl）"
    )
    budget_ledger_parser.add_argument("--run", default=None)
    budget_ledger_parser.add_argument("--json", action="store_true", dest="as_json")
    budget_reconcile_parser = _add_leaf(
        budget_sub, "reconcile", "用 provider 账单 statement 对账预算账本"
    )
    budget_reconcile_parser.add_argument("--statement", required=True)
    budget_reconcile_parser.add_argument("--format", choices=("jsonl", "csv"), default=None)
    budget_reconcile_parser.add_argument("--json", action="store_true", dest="as_json")
    return parser


def _config(args: argparse.Namespace) -> Any:
    return load_config(getattr(args, "config", None))


def _runs_dir(args: argparse.Namespace) -> Path:
    explicit = getattr(args, "runs_dir", None)
    if explicit:
        return Path(explicit)
    return Path(_config(args).paths.runs_dir)


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def _render_plan(report: dict[str, Any]) -> str:
    totals = report.get("totals", {})
    lines = [
        f"retention plan · {report.get('runs_dir')} · dry_run={report.get('dry_run')}",
        f"scanned={report.get('scanned', 0)} eligible={totals.get('eligible_runs', 0)} "
        f"({totals.get('eligible_bytes', 0)} B) kept={totals.get('kept_runs', 0)} "
        f"({totals.get('kept_bytes', 0)} B) over_capacity={totals.get('over_capacity', False)}",
    ]
    for entry in report.get("eligible", []):
        lines.append(
            f"  - {entry['run_id']} [{entry['action']}] status={entry.get('status')} "
            f"age_days={entry.get('age_days')} bytes={entry.get('bytes')} "
            f"reasons={','.join(entry.get('reasons', []))}"
        )
    if not report.get("eligible"):
        lines.append("  (无可清理 run)")
    counts = Counter(item.get("reason", "?") for item in report.get("skipped", []))
    if counts:
        lines.append(
            "skipped: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))
        )
    return "\n".join(lines)


def _render_apply(report: dict[str, Any]) -> str:
    lines = [_render_plan(report)]
    lines.append(
        f"applied: deleted={len(report.get('deleted', []))} archived={len(report.get('archived', []))} "
        f"failed={len(report.get('failed', []))} audit_written={report.get('audit_written', False)}"
    )
    for item in report.get("failed", []):
        lines.append(f"  FAILED {item.get('run_id')}: {item.get('error')}")
    return "\n".join(lines)


def _render_gc(report: dict[str, Any]) -> str:
    lines = [f"se gc · {report.get('runs_dir')} · dry_run={report.get('dry_run')}"]
    planned = report.get("would_delete", [])
    deleted = report.get("deleted", [])
    if report.get("dry_run"):
        lines.append(
            f"would_delete={len(planned)}: " + (", ".join(planned) if planned else "(none)")
        )
    else:
        lines.append(f"deleted={len(deleted)}: " + (", ".join(deleted) if deleted else "(none)"))
    counts = Counter(item.get("reason", "?") for item in report.get("skipped", []))
    if counts:
        lines.append(
            "skipped: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items()))
        )
    if report.get("corrupt"):
        lines.append("corrupt: " + ", ".join(report["corrupt"]))
    for item in report.get("failed", []):
        lines.append(f"  FAILED {item.get('run_id')}: {item.get('error')}")
    if not report.get("dry_run"):
        lines.append(
            f"audit_written={report.get('audit_written', False)} "
            f"audit_errors={len(report.get('audit_errors', []))}"
        )
    for item in report.get("audit_errors", []):
        lines.append(
            f"  AUDIT_FAILED {item.get('run_id')}: {item.get('event')} {item.get('error')}"
        )
    return "\n".join(lines)


def _cmd_gc(args: argparse.Namespace) -> int:
    runs_dir = _runs_dir(args)
    if args.dry_run:
        report = retention_api.gc_runs(
            runs_dir,
            older_than=args.older_than,
            all_sealed=args.all_sealed,
            dry_run=True,
        )
        if args.as_json:
            _print_json(report)
        else:
            print(_render_gc(report))
        return 1 if report.get("corrupt") else 0
    plan = retention_api.gc_runs(
        runs_dir,
        older_than=args.older_than,
        all_sealed=args.all_sealed,
        dry_run=True,
    )
    if not args.yes:
        if args.as_json:
            _print_json(plan)
        else:
            print(_render_gc(plan))
        print("缺少 --yes：未执行删除（dry-run 计划见上）", file=sys.stderr)
        return 2
    report = retention_api.gc_runs(
        runs_dir,
        older_than=args.older_than,
        all_sealed=args.all_sealed,
        dry_run=False,
    )
    if args.as_json:
        _print_json(report)
    else:
        print(_render_gc(report))
    audit_bad = bool(report.get("audit_errors")) or (
        bool(report.get("deleted")) and not report.get("audit_written")
    )
    return 1 if report.get("failed") or report.get("corrupt") or audit_bad else 0


def _cmd_retention(args: argparse.Namespace) -> int:
    runs_dir = _runs_dir(args)
    sub = args.retention_command
    if sub == "plan":
        report = retention_api.plan_retention(runs_dir, policy=_config(args).retention)
        if args.as_json:
            _print_json(report)
        else:
            print(_render_plan(report))
        return 0
    if sub == "apply":
        policy = _config(args).retention
        plan = retention_api.plan_retention(runs_dir, policy=policy)
        if not args.yes:
            if args.as_json:
                _print_json(plan)
            else:
                print(_render_plan(plan))
            print("缺少 --yes：未执行清理（dry-run 计划见上）", file=sys.stderr)
            return 2
        report = retention_api.apply_retention(runs_dir, policy=policy, dry_run=False, actor="cli")
        if args.as_json:
            _print_json(report)
        else:
            print(_render_apply(report))
        return 1 if report.get("failed") or report.get("audit_errors") else 0
    if sub == "pin":
        record = retention_api.pin_run(runs_dir, args.run_id, reason=args.reason)
        print(f"已标记保留：{record['run_id']}（reason={record.get('reason')!r}）")
        return 0
    if sub == "unpin":
        removed = retention_api.unpin_run(runs_dir, args.run_id)
        print(f"已取消保留：{args.run_id}" if removed else f"未找到保留标记：{args.run_id}")
        return 0
    if sub == "pins":
        pins = retention_api.list_pins(runs_dir)
        if args.as_json:
            _print_json(pins)
        else:
            if not pins:
                print("（没有人工保留标记）")
            for run_id, entry in pins.items():
                print(
                    f"- {run_id} pinned_at={entry.get('pinned_at')} reason={entry.get('reason')!r}"
                )
        return 0
    if sub == "restore":
        result = retention_api.restore_archive(runs_dir, args.run_id)
        print(f"已恢复归档 run：{result['run_id']} → {result['destination']}")
        return 0
    if sub == "audit":
        rows = read_audit(runs_dir, limit=args.limit)
        if args.as_json:
            _print_json(rows)
        else:
            if not rows:
                print("（暂无治理审计记录）")
            for row in rows:
                print(
                    f"#{row['seq']} {row['ts']} {row['actor']} {row['event']} run={row.get('run_id')}"
                )
        return 0
    return 2


def _cmd_budget(args: argparse.Namespace) -> int:
    from . import _budget_cli

    return _budget_cli.run(args, _config(args), _runs_dir(args))


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``se`` CLI in-process; returns the process exit code."""
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "run":
            run_dir = se.run(args.idea, wait_for_control=True, config=_config(args))
            print(run_dir.name)
            return 0
        if args.command == "gc":
            return _cmd_gc(args)
        if args.command == "retention":
            return _cmd_retention(args)
        if args.command == "budget":
            return _cmd_budget(args)
    except (ValueError, TypeError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 2


__all__ = ["main"]
