"""总览面：概览、趋势、状态分布。"""

from __future__ import annotations

from app.db.base import session_scope
from app.engine.analytics import overview_view, status_distribution_view, trends_view

from .query_window import _window, router


@router.get("/analytics/overview")
def analytics_overview(days: int = 7, start: str | None = None, end: str | None = None) -> dict:
    """统计卡片：运行数与状态、成功率、平均耗时、Token 与成本。"""
    window = _window(days, start, end)
    with session_scope() as s:
        body = overview_view(s, window)
    return body


@router.get("/analytics/trends")
def analytics_trends(days: int = 7, start: str | None = None, end: str | None = None) -> dict:
    """按天趋势：运行数 / 成功 / 失败 / token；没有记录的日期补 0。"""
    window = _window(days, start, end)
    with session_scope() as s:
        body = trends_view(s, window)
    return body


@router.get("/analytics/status-distribution")
def analytics_status_distribution(
    days: int = 7, start: str | None = None, end: str | None = None,
) -> dict:
    """运行状态分布。状态键与数据库一致，前端负责中文标签。"""
    window = _window(days, start, end)
    with session_scope() as s:
        body = status_distribution_view(s, window)
    return body
