"""分析 API（ANA-01）门面：装载顺序即路由注册顺序。"""
from __future__ import annotations

from app.extras.analytics import COST_MISSING_NOTE as COST_MISSING_NOTE
from app.extras.analytics import COST_NOTE as COST_NOTE
from app.extras.analytics import FAILED_STATUS as FAILED_STATUS
from app.extras.analytics import SUCCESS_STATUS as SUCCESS_STATUS

from . import overview as overview
from . import runs as runs
from . import usage as usage
from .common import ALLOWED_DAYS as ALLOWED_DAYS
from .common import DEFAULT_LIMIT as DEFAULT_LIMIT
from .common import MAX_LIMIT as MAX_LIMIT
from .common import MAX_SPAN_DAYS as MAX_SPAN_DAYS
from .common import RUN_STATUSES as RUN_STATUSES
from .common import router as router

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
