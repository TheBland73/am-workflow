"""运行清单面：最近运行、失败运行。"""

from __future__ import annotations

from fastapi import HTTPException

from app.db.base import session_scope
from app.engine.analytics import RUN_STATUSES, failed_runs_view, recent_runs_view

from .query_window import DEFAULT_LIMIT, _limit, _window, router


@router.get("/analytics/recent-runs")
def analytics_recent_runs(
    days: int = 7, start: str | None = None, end: str | None = None,
    limit: int = DEFAULT_LIMIT, status: str | None = None,
) -> dict:
    """最近运行记录。`status` 可选，用于和状态分布图联动。"""
    window = _window(days, start, end)
    limit = _limit(limit)
    if status and status not in RUN_STATUSES:
        raise HTTPException(400, f"status 只支持 {list(RUN_STATUSES)}，收到 {status!r}")
    with session_scope() as s:
        body = recent_runs_view(s, window, limit, status=status)
    return body


@router.get("/analytics/failed-runs")
def analytics_failed_runs(
    days: int = 7, start: str | None = None, end: str | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict:
    """失败运行及其失败节点/错误摘要（数据取自 run.error 与 node_attempts.error）。"""
    window = _window(days, start, end)
    limit = _limit(limit)
    with session_scope() as s:
        body = failed_runs_view(s, window, limit)
    return body
