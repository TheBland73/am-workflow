"""用量面：按模型/按天拆分的 token 与费用。"""

from __future__ import annotations

from app.db.base import session_scope
from app.engine.analytics import usage_view

from .query_window import _window, router


@router.get("/analytics/usage")
def analytics_usage(days: int = 7, start: str | None = None, end: str | None = None) -> dict:
    """Token 与成本：总量 + 按模型拆分（模型未知的归入 `model_id: null`）。"""
    window = _window(days, start, end)
    with session_scope() as s:
        body = usage_view(s, window)
    return body
