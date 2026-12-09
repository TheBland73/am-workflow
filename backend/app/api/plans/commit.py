"""提交成运行：路由只做参数解析、领域错误映射与响应拼装。"""

from __future__ import annotations

from app.api.schemas import (
    PlanCommit,
)
from app.engine import plan_commit

from .plan_lookup import _load_plan
from .plan_payload import (
    _error,
    router,
)

# 领域错误码 → HTTP 状态码，与重构前逐一对应。
_STATUS_BY_REASON = {
    "mode": 400,
    "budget": 400,
    "plan_not_found": 404,
    "plan_not_valid": 400,
    "workflow_missing": 400,
    "snapshot_missing": 400,
    "MISSING_RUNTIME_PROBE": 400,
}


@router.post("/plans/{plan_id}/commit")
async def commit_plan(plan_id: str, payload: PlanCommit) -> dict:
    try:
        outcome = plan_commit.commit_plan(
            plan_id,
            mode=payload.mode,
            budget_tokens=payload.budget_tokens,
            review=payload.review,
            accept_gate=payload.accept_gate,
        )
    except plan_commit.PlanCommitError as exc:
        raise _error(
            _STATUS_BY_REASON.get(exc.reason, 400),
            exc.reason,
            exc.message,
            exc.hint,
            **exc.details,
        ) from exc
    result = _load_plan(plan_id)
    return {**result, "run_id": outcome.run_id}
