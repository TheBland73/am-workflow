#!/usr/bin/env python3
"""文档漂移只读报告（W4 第 1 步）。

扫描 ``runs/<run_id>/artifacts/task.md``，与同一 run 的 ``tasks`` 行、
所属 plan 的 ``plan_tasks`` 行做三方比对。只读：sqlite 以 ``mode=ro`` 打开，
不调用任何会落盘的业务函数。报告永远 exit 0（``runs/`` 不存在或参数非法除外）。

用法::

    python tools/doc_drift.py
    python tools/doc_drift.py --run 01ABC --json
    python tools/doc_drift.py --limit 20
    python tools/doc_drift.py --runs-root .work/doc-drift-demo/runs --db .work/doc-drift-demo/am.db
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.config import settings  # noqa: E402
from app.engine.doc_drift import (  # noqa: E402
    DriftReport,
    compare_run,
    summarize,
)
from app.engine.doc_drift_text import render_report, render_summary  # noqa: E402


def _safe_stdout() -> None:
    """重定向时统一 UTF-8（CI/管道），交互式控制台保留本地编码。

    Windows 控制台默认 GBK；生僻标题降级为替换符，不让报告崩。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty():
                stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def default_runs_root() -> Path:
    raw = os.environ.get("AM_RUNS_DIR", "")
    if raw:
        return Path(raw).expanduser()
    return Path(settings.runs_dir)


def default_db_path() -> Path:
    raw = os.environ.get("AM_DATABASE_URL", "") or settings.db_url
    prefix = "sqlite:///"
    if raw.startswith(prefix):
        return Path(raw[len(prefix):])
    return ROOT / "data" / "am.db"


def _open_db(path: Path) -> tuple[sqlite3.Connection | None, str | None]:
    if not path.is_file():
        return None, f"数据库不存在：{path}"
    try:
        con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con, None
    except sqlite3.Error as exc:
        return None, f"数据库打不开（只读）：{exc}"


def _query(
    con: sqlite3.Connection | None, sql: str, params: tuple[Any, ...] = ()
) -> tuple[list[dict[str, Any]], str | None]:
    if con is None:
        return [], None
    try:
        return [dict(row) for row in con.execute(sql, params)], None
    except sqlite3.Error as exc:
        return [], str(exc)


def _config(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _node_uid_map(nodes: Iterable[dict[str, Any]]) -> dict[str, str]:
    """运行期 Task 没有 node_uid，从节点 config_json 反查。"""
    out: dict[str, str] = {}
    for node in nodes:
        cfg = _config(node.get("config_json"))
        task_uid = str(cfg.get("task_uid") or "").strip()
        node_uid = str(cfg.get("node_uid") or "").strip()
        if task_uid and node_uid and task_uid not in out:
            out[task_uid] = node_uid
    return out


def find_runs(root: Path, only: str | None = None) -> list[Path]:
    if only:
        candidate = root / only
        return [candidate] if (candidate / "artifacts" / "task.md").is_file() else []
    return sorted(
        path
        for path in root.iterdir()
        if path.is_dir() and (path / "artifacts" / "task.md").is_file()
    )


def collect_report(
    con: sqlite3.Connection | None, run_dir: Path, warnings: set[str]
) -> DriftReport | None:
    run_id = run_dir.name
    task_md = run_dir / "artifacts" / "task.md"
    try:
        text = task_md.read_text(encoding="utf-8")
    except OSError as exc:
        warnings.add(f"{run_id}: 读取 task.md 失败：{exc}")
        return None

    run_rows, error = _query(con, "SELECT * FROM runs WHERE id = ?", (run_id,))
    if error:
        warnings.add(f"runs 表查询失败：{error}")
    plan_id: str | None = None
    if run_rows:
        plan_id = str(run_rows[0].get("plan_id") or "").strip() or None

    run_tasks: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    plan_tasks: list[dict[str, Any]] = []
    plan_node_uids: list[str] | None = None
    if run_rows:
        run_tasks, error = _query(
            con, "SELECT * FROM tasks WHERE run_id = ? ORDER BY id", (run_id,)
        )
        if error:
            warnings.add(f"{run_id}: tasks 表查询失败：{error}")
        nodes, error = _query(
            con,
            "SELECT * FROM nodes WHERE run_id = ? ORDER BY order_index, id",
            (run_id,),
        )
        if error:
            warnings.add(f"{run_id}: nodes 表查询失败：{error}")
        if plan_id:
            plan_tasks, error = _query(
                con,
                "SELECT * FROM plan_tasks WHERE plan_id = ? ORDER BY order_index, id",
                (plan_id,),
            )
            if error:
                warnings.add(f"{run_id}: plan_tasks 表查询失败：{error}")
            plan_nodes, error = _query(
                con,
                "SELECT node_uid FROM plan_nodes WHERE plan_id = ?",
                (plan_id,),
            )
            if error:
                warnings.add(f"{run_id}: plan_nodes 表查询失败：{error}")
            else:
                plan_node_uids = [
                    str(row.get("node_uid") or "") for row in plan_nodes
                ]

    return compare_run(
        run_id,
        text,
        plan_tasks=plan_tasks,
        run_tasks=run_tasks,
        node_uids=_node_uid_map(nodes),
        plan_node_uids=plan_node_uids,
        plan_id=plan_id,
    )


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="文档漂移只读报告：task.md / PlanTask / Task 三方比对"
    )
    parser.add_argument("--run", help="只比对指定 run id")
    parser.add_argument(
        "--limit", type=int, default=0, help="最多扫描 N 个 run（0 表示全部）"
    )
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--runs-root", help="runs 根目录（默认 settings.runs_dir）")
    parser.add_argument("--db", help="数据库路径（默认 settings.db_url 的 sqlite 文件）")
    args = parser.parse_args(argv)
    if args.limit < 0:
        parser.error("--limit 不能为负数")
    return args


def main(argv: list[str] | None = None) -> int:
    _safe_stdout()
    args = _parse_args(argv)
    runs_root = Path(args.runs_root).expanduser() if args.runs_root else default_runs_root()
    if not runs_root.is_dir():
        print(f"[doc-drift] runs 目录不存在：{runs_root}", file=sys.stderr)
        print(
            "[doc-drift] 这是报告不是门；可用 --runs-root 指向夹具目录离线跑。",
            file=sys.stderr,
        )
        return 2

    runs = find_runs(runs_root, args.run)
    if args.run and not runs:
        print(f"[doc-drift] 指定 run 没有 artifacts/task.md：{args.run}", file=sys.stderr)
    if args.limit:
        runs = runs[: args.limit]

    db_path = Path(args.db).expanduser() if args.db else default_db_path()
    con, db_error = _open_db(db_path)
    warnings: set[str] = set()
    if db_error:
        warnings.add(db_error)

    reports: list[DriftReport] = []
    for run_dir in runs:
        report = collect_report(con, run_dir, warnings)
        if report is not None:
            reports.append(report)
    if con is not None:
        con.close()

    summary = summarize(reports)
    if args.json:
        payload = {
            "runs_root": str(runs_root),
            "db": str(db_path),
            "db_available": db_error is None,
            "summary": summary,
            "reports": [report.as_dict() for report in reports],
            "warnings": sorted(warnings),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(
        f"文档漂移报告（只读）: runs={runs_root} db={db_path} "
        f"db_available={db_error is None}"
    )
    if db_error:
        print(f"  数据库不可用，本次全部按「仅文档」统计：{db_error}")
    for report in reports:
        print(render_report(report))
    print(render_summary(summary))
    if warnings:
        print("\n警告：")
        for warning in sorted(warnings):
            print(f"  - {warning}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
