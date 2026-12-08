"""分析 API（ANA-01）门面：装载顺序即路由注册顺序。"""
from __future__ import annotations

from app.engine.analytics import COST_MISSING_NOTE as COST_MISSING_NOTE
from app.engine.analytics import COST_NOTE as COST_NOTE
from app.engine.analytics import FAILED_STATUS as FAILED_STATUS
from app.engine.analytics import SUCCESS_STATUS as SUCCESS_STATUS

from . import overview as overview
from . import runs as runs
from . import usage as usage
from .query_window import ALLOWED_DAYS as ALLOWED_DAYS
from .query_window import DEFAULT_LIMIT as DEFAULT_LIMIT
from .query_window import MAX_LIMIT as MAX_LIMIT
from .query_window import MAX_SPAN_DAYS as MAX_SPAN_DAYS
from .query_window import RUN_STATUSES as RUN_STATUSES
from .query_window import router as router

__all__ = [
    "ALLOWED_DAYS",
    "COST_MISSING_NOTE",
    "COST_NOTE",
    "DEFAULT_LIMIT",
    "FAILED_STATUS",
    "MAX_LIMIT",
    "MAX_SPAN_DAYS",
    "RUN_STATUSES",
    "SUCCESS_STATUS",
    "router",
]
