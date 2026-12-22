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
from se.scheduler import Budget, ExecutionResult, RunSpec, Scheduler, TaskSpec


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
    sched = commands.add_parser("schedule", help="全局多 run 调度（Issue #142）")
    sched.add_argument(
        "schedule_cmd", choices=("enqueue", "status", "pause", "resume", "run-queue")
    )
    sched.add_argument("--state-dir", default=".se/scheduler")
    sched.add_argument("--run-id")
    sched.add_argument("--priority", type=int, default=0)
    sched.add_argument("--max-concurrency", type=int, default=1)
    sched.add_argument("--tasks", type=int, default=1)
    sched.add_argument("--max-tokens", type=int)
    sched.add_argument("--max-cost", type=float)
    sched.add_argument("--max-duration-s", type=float)
    sched.add_argument("--max-attempts", type=int)
    sched.add_argument("--on-exceed", choices=("pause", "terminate"), default="pause")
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


def _run_schedule(args: argparse.Namespace) -> int:
    state_dir, cmd = args.state_dir, args.schedule_cmd
    if cmd == "enqueue":
        if not args.run_id or args.tasks < 1:
            raise ValueError("schedule enqueue 需要 --run-id 且 --tasks >= 1")
        budget = None
        limits = (args.max_tokens, args.max_cost, args.max_duration_s, args.max_attempts)
        if any(limit is not None for limit in limits):
            budget = Budget(
                args.max_tokens,
                args.max_cost,
                args.max_duration_s,
                args.max_attempts,
                args.on_exceed,
            )
        tasks = tuple(TaskSpec(f"T{i}") for i in range(1, args.tasks + 1))
        scheduler = Scheduler(state_dir)
        scheduler.enqueue(RunSpec(args.run_id, tasks, args.priority, args.max_concurrency, budget))
        out: Any = scheduler.status()
    else:
        scheduler = Scheduler(state_dir)
        if cmd == "status":
            out = scheduler.status()
        elif cmd in ("pause", "resume"):
            getattr(scheduler, cmd)()
            out = scheduler.status()
        else:
            code = scheduler.run_until_idle(lambda _: ExecutionResult(status="done"))
            print(json.dumps({"exit_code": code, "status": scheduler.status()}, ensure_ascii=False))
            return code
    print(json.dumps(out, ensure_ascii=False))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``se`` subcommands and return process exit code."""
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        run_dir = se.run(args.idea)
        print(run_dir.name)
        return 0
    if args.command == "benchmark":
        return _run_benchmark(args)
    if args.command == "schedule":
        return _run_schedule(args)
    return 2


__all__ = ["main"]
