"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import se
from se.benchmark import run_benchmark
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
    benchmark_command = commands.add_parser("benchmark", help="离线基准评测（Issue #138）")
    benchmark_sub = benchmark_command.add_subparsers(dest="benchmark_command", required=True)
    benchmark_run = benchmark_sub.add_parser("run", help="按固定协议执行任务集并导出报告")
    benchmark_run.add_argument("--tasks", required=True, metavar="PATH", help="任务清单 JSON")
    benchmark_run.add_argument("--configs", required=True, metavar="PATH", help="配置清单 JSON")
    benchmark_run.add_argument("--out", required=True, metavar="DIR", help="输出目录")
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


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``se run --idea <text>``, ``se check <run-id>`` or ``se seal <run-id>``."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        run_dir = se.run(args.idea, wait_for_control=True)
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
        except (OSError, ValueError) as exc:
            return _fail("gc", exc)
    if args.command == "benchmark":
        try:
            report = run_benchmark(args.tasks, args.configs, args.out)
            name = "report.json" if "json" in report["protocol"]["export"] else "report.md"
            print(Path(args.out) / name)
            return 0
        except (OSError, ValueError, RuntimeError) as exc:
            return _fail("benchmark", exc)
    return 2


__all__ = ["main"]
