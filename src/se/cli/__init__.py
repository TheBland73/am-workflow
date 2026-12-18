"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

import se
from .. import usage as usage_api
from ..config import load_config


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="se", description="本系统运行层编排器 CLI")
    commands = parser.add_subparsers(dest="command", required=True)
    run_command = commands.add_parser("run", help="启动一个 run（D-021）")
    run_command.add_argument("--idea", required=True, help="一句话想法")

    usage_command = commands.add_parser(
        "usage", help="查看 / 导出 / 清理 tool·token 用量账本（#157）"
    )
    usage_commands = usage_command.add_subparsers(dest="usage_command", required=True)
    show = usage_commands.add_parser("show", help="显示一次 run 的用量/成本摘要")
    show.add_argument("--run", required=True, help="run 目录路径或 run-id")
    show.add_argument(
        "--runs-dir", default=None, help="runs 根目录（缺省取 config.paths.runs_dir）"
    )
    show.add_argument("--json", action="store_true", dest="as_json")
    export = usage_commands.add_parser("export", help="导出 usage 摘要或记录（JSON）")
    export.add_argument("--run", required=True, help="run 目录路径或 run-id")
    export.add_argument(
        "--runs-dir", default=None, help="runs 根目录（缺省取 config.paths.runs_dir）"
    )
    export.add_argument(
        "--records",
        action="store_true",
        help="逐行导出 ledger 原始记录（默认导出 summary 单行 JSON）",
    )
    prune = usage_commands.add_parser(
        "prune", help="清理已过期 usage 侧车文件（默认 dry-run；只动 usage.jsonl/usage.json）"
    )
    prune.add_argument(
        "--runs-dir", default=None, help="runs 根目录（缺省取 config.paths.runs_dir）"
    )
    prune.add_argument("--days", type=int, default=None, help="覆盖留存天数（默认取 summary/配置）")
    prune.add_argument("--apply", action="store_true", help="真正删除（缺省只 dry-run）")
    prune.add_argument("--json", action="store_true", dest="as_json")
    return parser


def _default_runs_dir() -> str:
    try:
        return load_config().paths.runs_dir
    except Exception:
        return "runs"


def _resolve_run(run: str, runs_dir: str | None) -> Path | None:
    direct = Path(run)
    if direct.is_dir():
        return direct
    base = Path(runs_dir) if runs_dir else Path(_default_runs_dir())
    candidate = base / run
    if candidate.is_dir():
        return candidate
    return None


def _usage_show(args: argparse.Namespace) -> int:
    run_dir = _resolve_run(args.run, args.runs_dir)
    if run_dir is None:
        print(f"错误：找不到 run：{args.run}", file=sys.stderr)
        return 1
    summary = usage_api.summary_for_run(run_dir)
    if summary is None:
        if args.as_json:
            # Keep stdout machine-readable (JSON-only contract for --json):
            # the hint goes to stderr like export does.
            print("该 run 无 usage 记录（usage 未启用、旧 run 或尚未执行）", file=sys.stderr)
        else:
            print("该 run 无 usage 记录（usage 未启用、旧 run 或尚未执行）")
        return 0
    if args.as_json:
        print(json.dumps(summary, ensure_ascii=False))
    else:
        print(usage_api.render_usage_summary(summary))
    return 0


def _usage_export(args: argparse.Namespace) -> int:
    run_dir = _resolve_run(args.run, args.runs_dir)
    if run_dir is None:
        print(f"错误：找不到 run：{args.run}", file=sys.stderr)
        return 1
    if args.records:
        records = usage_api.load_usage(run_dir)
        if not records:
            print("该 run 无 usage 记录（usage 未启用、旧 run 或尚未执行）", file=sys.stderr)
            return 0
        for record in records:
            print(json.dumps(record, ensure_ascii=False))
        return 0
    summary = usage_api.summary_for_run(run_dir)
    if summary is None:
        print("该 run 无 usage 记录（usage 未启用、旧 run 或尚未执行）", file=sys.stderr)
        return 0
    print(json.dumps(summary, ensure_ascii=False))
    return 0


def _usage_prune(args: argparse.Namespace) -> int:
    if args.days is not None and args.days < 1:
        print("错误：--days 必须是正整数", file=sys.stderr)
        return 2
    runs_dir = args.runs_dir or _default_runs_dir()
    try:
        report = usage_api.prune_usage(runs_dir, retention_days=args.days, apply=args.apply)
    except (FileNotFoundError, ValueError, OSError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False))
        return 0
    mode = "apply" if args.apply else "dry-run"
    print(f"usage prune（{mode}）· runs_dir={runs_dir}")
    print(
        f"scanned: {report['scanned']} | eligible: {len(report['eligible'])} | "
        f"removed: {len(report['removed'])}"
    )
    for name in report["eligible"]:
        print(f"  eligible: {name}")
    for name in report["removed"]:
        print(f"  removed: {name}")
    for item in report["skipped"]:
        print(f"  skipped: {item['run']}（{item['reason']}）")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``se run --idea <text>`` in-process and print the new run-id."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        run_dir = se.run(args.idea, wait_for_control=True)
        print(run_dir.name)
        return 0
    if args.command == "usage":
        if args.usage_command == "show":
            return _usage_show(args)
        if args.usage_command == "export":
            return _usage_export(args)
        if args.usage_command == "prune":
            return _usage_prune(args)
    return 2


__all__ = ["main"]
