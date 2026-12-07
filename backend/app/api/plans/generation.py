"""AI 生成：后台任务登记、启动、取消与结构校验。"""

from __future__ import annotations

import asyncio

from app.db.base import session_scope
from app.db.models import (
    Plan,
    PlanSnapshot,
    PlanTask,
    utcnow,
)
from app.engine import stream
from app.engine.plan_generation import generate_plan
from app.engine.planner import (
    validate_plan,
)

from .common import (
    _error,
    _load_plan,
    _snapshot_dict,
    router,
)
from .structure import (
    _ensure_plan_structure_editable,
)

_TASKS: set[asyncio.Task] = set()


@router.post("/plans/{plan_id}/generate", status_code=202)
async def start_generation(plan_id: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        # 重新生成会把任务图整个换掉，运行中的图同样锁住
        _ensure_plan_structure_editable(s, plan)
        if plan.status == "generating":
            raise _error(409, "generating", "该计划正在生成，请等待完成")
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能重新生成")
        plan.status = "generating"
        plan.error = None
        plan.updated_at = utcnow()
    task = asyncio.create_task(generate_plan(plan_id))
    _TASKS.add(task)
    task.add_done_callback(lambda finished: _reap_plan_task(plan_id, finished))
    return {"id": plan_id, "status": "generating"}


def _reap_plan_task(plan_id: str, task: asyncio.Task) -> None:
    """后台生成任务的收尾：异常不能把计划永久留在 generating。

    `generate_plan` 内部已按分支写好失败态，这里只兜住漏出的异常（例如落库报错）。
    """
    _TASKS.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is None:
        return
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is not None and plan.status == "generating":
            plan.status = "failed"
            plan.error = f"计划生成中断：{error}"[:2000]
            plan.updated_at = utcnow()


@router.post("/plans/{plan_id}/cancel")
async def cancel_plan(plan_id: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        if plan.status == "generating":
            plan.status = "draft"
            plan.error = "已取消生成"
            plan.updated_at = utcnow()
    await stream.append("plan", plan_id, "plan_failed", {"plan_id": plan_id, "error": "已取消"})
    return _load_plan(plan_id)


@router.post("/plans/{plan_id}/validate")
def validate_plan_endpoint(plan_id: str, *, min_tasks: int | None = None) -> dict:
    """校验并产出快照。

    `min_tasks` 只给「任务分解来自上游运行」的来源用（见 `engine/planner.validate_plan`），
    HTTP 路由不暴露它——接口层的校验口径仍然只有一套。
    """
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能再次校验")
        rows = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id)
            .order_by(PlanTask.order_index.asc(), PlanTask.id.asc())
            .all()
        )
        if not rows:
            raise _error(400, "no_tasks", "计划还没有任务，先运行 PM 分解")
        raw_tasks = [
            {
                "uid": row.task_uid,
                "title": row.title,
                "description": row.description,
                "deps": list(row.deps_json or []),
                "design_section": row.design_section or "",
                "acceptance": list(row.acceptance_json or []),
                "role": row.role_key,
                "effort": row.effort,
                "priority": row.priority,
            }
            for row in rows
        ]
        result = validate_plan(
            raw_tasks, plan.design_text or "", min_tasks=min_tasks
        )
        last = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .first()
        )
        version = (last.version + 1) if last else 1
        snapshot_data = result.get("snapshot")
        if snapshot_data:
            s.query(PlanSnapshot).filter(
                PlanSnapshot.plan_id == plan_id, PlanSnapshot.is_valid.is_(True)
            ).update({PlanSnapshot.is_valid: False})
            snapshot = PlanSnapshot(
                plan_id=plan_id,
                version=version,
                tasks_json=result["tasks"],
                dag_json=snapshot_data["dag"],
                waves_json=snapshot_data["waves"],
                critical_path_json=snapshot_data["critical_path"],
                metrics_json=snapshot_data["metrics"],
                coverage_json=snapshot_data.get("coverage") or {},
                validation_json={
                    "ok": True,
                    "errors": [],
                    "warnings": result.get("warnings") or [],
                },
                is_valid=True,
            )
            plan.status = "valid"
            plan.error = None
        else:
            snapshot = PlanSnapshot(
                plan_id=plan_id,
                version=version,
                tasks_json=result.get("tasks") or [],
                dag_json={},
                waves_json={},
                critical_path_json=[],
                metrics_json={},
                coverage_json={},
                validation_json={"ok": False, "errors": result["errors"], "warnings": []},
                is_valid=False,
            )
            plan.status = "invalid"
            plan.error = result["errors"][0]["message"] if result["errors"] else "校验未通过"
        s.add(snapshot)
        plan.updated_at = utcnow()
        snapshot_out = _snapshot_dict(snapshot)
    return {
        "status": "valid" if snapshot_data else "invalid",
        "errors": result["errors"],
        "warnings": result.get("warnings") or [],
        "snapshot": snapshot_out,
        "metrics": snapshot_out["metrics"] if snapshot_out else {},
    }
