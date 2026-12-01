"""计数与时长：状态分布、运行时长、节点与任务计数。"""

from __future__ import annotations

from sqlalchemy import func

from app.db.models import Node, Run, Task

from .common import (
    RUN_STATUSES,
    SUCCESS_STATUS,
    _ms,
)


def _status_counts(s, window: dict) -> dict[str, int]:
    rows = (
        s.query(Run.status, func.count(Run.id))
        .filter(Run.created_at >= window["start"], Run.created_at < window["end"])
        .group_by(Run.status)
        .all()
    )
    counts = {status: 0 for status in RUN_STATUSES}
    for status, count in rows:
        counts[str(status)] = counts.get(str(status), 0) + int(count)
    return counts


def _durations(s, window: dict) -> dict:
    """已完成运行的墙钟耗时（毫秒）。失败/停止不计入，避免污染成功率口径。"""
    rows = (
        s.query(Run.created_at, Run.finished_at)
        .filter(
            Run.status == SUCCESS_STATUS,
            Run.finished_at.isnot(None),
            Run.created_at >= window["start"],
            Run.created_at < window["end"],
        )
        .all()
    )
    spans = [ms for ms in (_ms(a, b) for a, b in rows) if ms is not None]
    if not spans:
        return {"avg_ms": None, "min_ms": None, "max_ms": None, "total_ms": 0,
                "samples": 0, "basis": SUCCESS_STATUS}
    return {
        "avg_ms": int(sum(spans) / len(spans)),
        "min_ms": min(spans),
        "max_ms": max(spans),
        "total_ms": sum(spans),
        "samples": len(spans),
        "basis": SUCCESS_STATUS,
    }


def _node_counts(s, run_ids: list[str]) -> dict[str, dict[str, int]]:
    if not run_ids:
        return {}
    rows = (
        s.query(Node.run_id, Node.status, func.count(Node.id))
        .filter(Node.run_id.in_(run_ids))
        .group_by(Node.run_id, Node.status)
        .all()
    )
    out: dict[str, dict[str, int]] = {}
    for run_id, status, count in rows:
        item = out.setdefault(str(run_id), {"total": 0, "done": 0})
        item["total"] += int(count)
        if status in ("done", "skipped"):
            item["done"] += int(count)
    return out


def _task_counts(s, run_ids: list[str]) -> dict[str, dict[str, int]]:
    if not run_ids:
        return {}
    rows = (
        s.query(Task.run_id, Task.status, func.count(Task.id))
        .filter(Task.run_id.in_(run_ids))
        .group_by(Task.run_id, Task.status)
        .all()
    )
    out: dict[str, dict[str, int]] = {}
    for run_id, status, count in rows:
        item = out.setdefault(str(run_id), {"total": 0, "done": 0})
        item["total"] += int(count)
        if status == "done":
            item["done"] += int(count)
    return out


def _run_rows(s, window: dict, status: str | None = None) -> list[Run]:
    """按窗口取运行行；`recent` / `failed` 需要额外排序与 limit，故各自查询。"""
    q = s.query(Run).filter(Run.created_at >= window["start"], Run.created_at < window["end"])
    if status:
        q = q.filter(Run.status == status)
    return q.order_by(Run.created_at.desc()).all()
