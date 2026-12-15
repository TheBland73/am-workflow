"""CLI entry point (D-080, spec-infra §1.4); ``main()`` is its only public API."""

from __future__ import annotations

import argparse
import dataclasses
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import se
from se.benchmark import default_registry, snapshot_task


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="se", description="本系统运行层编排器 CLI")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="启动一个 run（D-021）").add_argument("--idea", required=True)
    bench = commands.add_parser("benchmark", help="基准任务库工具（D-105）")
    bench.add_argument("bench_cmd", choices=("list", "validate", "snapshot", "init", "score"))
    bench.add_argument("task_id", nargs="?")
    for flag in ("--root", "--dest", "--workspace"):
        bench.add_argument(flag)
    for flag in ("--include-inactive", "--allow-inactive", "--overwrite", "--json"):
        bench.add_argument(flag, action="store_true")
    return parser


def _run_benchmark(args: argparse.Namespace) -> int:
    ad = default_registry(Path(args.root) if args.root else None).get("internal")
    cmd, tid, inc = args.bench_cmd, args.task_id, args.include_inactive
    out: Any
    code = 0
    if cmd == "list":
        tasks = ad.list_tasks(include_inactive=inc)
        out = [{"id": t.id, "version": t.version, "domain": t.domain} for t in tasks]
        if not args.json:
            print("\n".join(f"{r['id']}\t{r['version']}\t{r['domain']}" for r in out))
            return 0
    elif cmd in ("validate", "snapshot"):
        flag = inc or cmd == "validate"
        items = (ad.load_task(tid),) if tid else ad.list_tasks(include_inactive=flag)
        if cmd == "validate":
            out = {"valid": True, "count": len(items), "ids": [t.id for t in items]}
        else:
            out = snapshot_task(items[0]) if tid else [snapshot_task(t) for t in items]
    elif not tid or (cmd == "init" and not args.dest) or (cmd == "score" and not args.workspace):
        raise ValueError(f"benchmark {cmd} 缺少必要参数")
    else:
        task = ad.load_task(tid)
        if cmd == "init":
            kw = {"allow_inactive": args.allow_inactive, "overwrite": args.overwrite}
            out = dataclasses.asdict(ad.prepare_workspace(task, args.dest, **kw))
        else:
            sr = ad.score(task, args.workspace, allow_inactive=args.allow_inactive)
            out, code = dataclasses.asdict(sr), (0 if sr.passed else 1)
    print(json.dumps(out, ensure_ascii=False, default=str))
    return code


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``se`` subcommands and return process exit code."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        run_dir = se.run(args.idea)
        print(run_dir.name)
        return 0
    if args.command == "benchmark":
        return _run_benchmark(args)
    return 2


__all__ = ["main"]
