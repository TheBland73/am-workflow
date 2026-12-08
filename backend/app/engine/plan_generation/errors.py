"""中止信号与失败收尾：从 plan_generation 拆出的叶子模块。"""
from __future__ import annotations

import logging

from app.db.base import session_scope
from app.db.models import Plan
from app.engine.plan_bus import plan_bus

log = logging.getLogger("am-workflow.plan")


class _AbortedError(Exception):
    """计划被删除或已不是 generating：调用方应立即收手，不要再重试。"""


# 旧名保留：`tests/` 与第三方调用点仍在用；下个版本删
_Aborted = _AbortedError


async def _fail(plan_id: str, message: str, *, raw_text: str = "",
                meta: dict | None = None) -> None:
    """失败收尾。raw_text 一定要落库：没有原始输出，界面上只剩一句解析错误，无从排查。"""
    detail = message
    if meta:
        fields = "、".join(f"{key}={value}" for key, value in meta.items() if value not in (None, ""))
        if fields:
            detail = f"{message}（{fields}）"
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            return
        if plan.status == "generating":
            plan.status = "failed"
        plan.error = detail[:2000]
        if raw_text:
            plan.raw_output = raw_text[:200000]
    await plan_bus.publish(plan_id, "plan_failed", {"plan_id": plan_id, "error": detail})
    log.warning("plan %s failed: %s", plan_id, detail)
