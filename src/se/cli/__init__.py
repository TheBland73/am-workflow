"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import se
from se import retention as retention_api
from se.cli._internal.gc import duration_arg, run_gc
from se.config import load_config
from se.contracts import check_refs, check_schema, check_vocab
from se.ops import read_audit
from se.orchestrator import Sealer

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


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
    check_command = commands.add_parser("check", help="运行 C 域三个检查器（§1.4）")
    check_command.add_argument("run_id", help="run-id")
    seal_command = commands.add_parser("seal", help="幂等补写封存（§1.4）")
    seal_command.add_argument("run_id", help="run-id")
    gc_command = commands.add_parser("gc", help="清理已 sealed 的整 run（spec-infra §1.4）")
    _add_common(gc_command)
    gc_mode = gc_command.add_mutually_exclusive_group(required=True)
    gc_mode.add_argument(
        "--older-than", default=None, type=duration_arg, help="按 sealed_at 早于 <N>d|<N>h|<N>m"
    )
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


def _resolve_run(run_id: str) -> Path:
    if _RUN_ID.fullmatch(run_id) is None or run_id in {".", ".."} or run_id.endswith("."):
        raise ValueError(f"非法 run-id：{run_id!r}")
    runs_dir = Path(load_config().paths.runs_dir)
    run_dir = runs_dir / run_id
    if not run_dir.is_dir():
        raise FileNotFoundError(f"run 不存在：{run_dir}")
    resolved_root = runs_dir.resolve(strict=True)
    if run_dir.resolve(strict=True).parent != resolved_root:
        raise ValueError(f"run 路径越界：{run_dir}")
    return run_dir


def _check(run_id: str) -> int:
    run_dir = _resolve_run(run_id)
    findings: list[dict[str, Any]] = []
    for checker in (check_schema, check_vocab, check_refs):
        findings.extend(checker(run_dir))
    findings.sort(key=lambda item: (item["file"], item["rule"], item["path"], item["message"]))
    for finding in findings:
        print(json.dumps(finding, ensure_ascii=True, sort_keys=True))
    return 1 if findings else 0


def _seal(run_id: str) -> int:
    run_dir = _resolve_run(run_id)
    sealed_at = Sealer(run_dir).seal()
    print(f"sealed {run_id} at {sealed_at}")
    return 0


def _fail(command: str, exc: BaseException) -> int:
    message = f"se {command} 失败：{exc}"
    try:
        print(message, file=sys.stderr)
    except UnicodeEncodeError:
        print(f"se {command} failed: {ascii(str(exc))}", file=sys.stderr)
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    """Run the ``se`` CLI in-process; returns the process exit code."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        try:
            run_dir = se.run(args.idea, wait_for_control=True, config=_config(args))
        except (ValueError, TypeError, OSError) as exc:
            return _fail("run", exc)
        print(run_dir.name)
        return 0
    if args.command == "check":
        try:
            return _check(args.run_id)
        except (OSError, ValueError) as exc:
            return _fail("check", exc)
    if args.command == "seal":
        try:
            return _seal(args.run_id)
        except (OSError, ValueError) as exc:
            return _fail("seal", exc)
    if args.command == "gc":
        try:
            return run_gc(args)
        except (ValueError, TypeError, OSError) as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1
    try:
        if args.command == "retention":
            return _cmd_retention(args)
        if args.command == "budget":
            return _cmd_budget(args)
    except (ValueError, TypeError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 2


__all__ = ["main"]
