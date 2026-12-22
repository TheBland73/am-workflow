"""``se gc`` cleanup CLI (spec-infra §1.4; #62 contract, #158 protections).

The public CLI contract is the one established by #62: a three-key JSON report
(``dry_run`` / ``deleted`` / ``skipped``) and exit codes 0 / 1 / 2.  The engine
is :func:`se.retention.gc_runs` (#158), which adds pins / protect / NEEDS_HUMAN
protection, Windows long-path handling and the global ops audit
(``.se/audit.jsonl``).  This module only adapts the engine report to the #62
CLI shape and validates ``--older-than``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from se.config import load_config
from se.retention import gc_runs

_DURATION = re.compile(r"^([1-9][0-9]*)([dhm])$")
_MAX_DURATION = timedelta(days=36500)


def duration_arg(raw: str) -> timedelta:
    """argparse ``--older-than``: strict ``<positive int><d|h|m>`` (max 36500d)."""
    match = _DURATION.fullmatch(raw)
    if match is None:
        raise argparse.ArgumentTypeError(f"非法 --older-than 时长：{raw!r}（需 <正整数><d|h|m>）")
    number = int(match.group(1))
    unit = match.group(2)
    limit = {"d": 36500, "h": 36500 * 24, "m": 36500 * 24 * 60}[unit]
    if number > limit:
        raise argparse.ArgumentTypeError(f"非法 --older-than 时长：{raw!r}（上限 36500d）")
    if unit == "d":
        return timedelta(days=number)
    if unit == "h":
        return timedelta(hours=number)
    return timedelta(minutes=number)


def _add_dotdot_guard(raw: str) -> None:
    parts = raw.replace("\\", "/").split("/")
    if ".." in parts:
        raise ValueError(f"--runs-dir 不得包含 '..'：{raw!r}")


def run_gc(args: argparse.Namespace) -> int:
    raw_runs_dir = getattr(args, "runs_dir", None)
    if raw_runs_dir is None:
        runs_dir = Path(load_config().paths.runs_dir)
    else:
        _add_dotdot_guard(raw_runs_dir)
        runs_dir = Path(raw_runs_dir)
    if runs_dir.exists() and not runs_dir.is_dir():
        raise NotADirectoryError(f"runs-dir 不是目录：{runs_dir}")
    preview = bool(args.dry_run) or not bool(args.yes)
    report = gc_runs(
        runs_dir,
        older_than=args.older_than,
        all_sealed=bool(args.all_sealed),
        dry_run=preview,
        actor="cli",
    )
    deleted = report["would_delete"] if preview else report["deleted"]
    skipped: list[dict[str, str]] = [
        {"run_id": item["run_id"], "reason": str(item["reason"])} for item in report["skipped"]
    ]
    for item in report["failed"]:
        skipped.append({"run_id": item["run_id"], "reason": f"delete failed: {item['error']}"})
    payload: dict[str, Any] = {
        "dry_run": bool(preview),
        "deleted": list(deleted),
        "skipped": skipped,
    }
    as_json = bool(getattr(args, "as_json", getattr(args, "json", False)))
    if as_json:
        print(json.dumps(payload, ensure_ascii=True, sort_keys=True))
    else:
        verb = "would delete" if preview else "deleted"
        for run_id in deleted:
            print(f"{verb} {run_id}")
        for item in skipped:
            print(f"skip {item['run_id']}: {item['reason']}")
    audit_bad = bool(report.get("audit_errors")) or (
        bool(report.get("deleted")) and not report.get("audit_written")
    )
    if audit_bad:
        print(
            f"错误：gc 审计写入失败（audit_written={report.get('audit_written')}，"
            f"audit_errors={len(report.get('audit_errors', []))}）",
            file=sys.stderr,
        )
    if report.get("failed") or report.get("corrupt") or audit_bad:
        return 1
    if preview and not args.dry_run:
        return 2
    return 0
