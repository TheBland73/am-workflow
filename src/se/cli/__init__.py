"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import se
from se import usage as usage_api
from se.cli._internal.gc import duration_arg, run_gc
from se.config import load_config
from se.contracts import check_refs, check_schema, check_vocab
from se.orchestrator import Sealer

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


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
    check_command = commands.add_parser("check", help="运行 C 域三个检查器（§1.4）")
    check_command.add_argument("run_id", help="run-id")
    seal_command = commands.add_parser("seal", help="幂等补写封存（§1.4）")
    seal_command.add_argument("run_id", help="run-id")
    gc_command = commands.add_parser("gc", help="清理已封存 run（§1.4）")
    gc_command.add_argument("--runs-dir", metavar="PATH", help="run 根目录")
    older = gc_command.add_mutually_exclusive_group(required=True)
    older.add_argument("--older-than", metavar="DURATION", type=duration_arg)
    older.add_argument("--all-sealed", action="store_true")
    gc_command.add_argument("--dry-run", action="store_true")
    gc_command.add_argument("--yes", action="store_true")
    gc_command.add_argument("--json", action="store_true")
    return parser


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
    findings = []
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


def _default_usage_runs_dir() -> str:
    try:
        return load_config().paths.runs_dir
    except Exception:
        return "runs"


def _resolve_usage_run(run: str, runs_dir: str | None) -> Path | None:
    direct = Path(run)
    if direct.is_dir():
        return direct
    base = Path(runs_dir) if runs_dir else Path(_default_usage_runs_dir())
    candidate = base / run
    if candidate.is_dir():
        return candidate
    return None


def _usage_show(args: argparse.Namespace) -> int:
    run_dir = _resolve_usage_run(args.run, args.runs_dir)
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
    run_dir = _resolve_usage_run(args.run, args.runs_dir)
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
    runs_dir = args.runs_dir or _default_usage_runs_dir()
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
    """Run ``se run --idea <text>``, ``se check <run-id>`` or ``se seal <run-id>``."""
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
        except (OSError, ValueError) as exc:
            return _fail("gc", exc)
    return 2


__all__ = ["main"]
