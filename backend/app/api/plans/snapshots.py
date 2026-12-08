"""版本与快照：任务版本、计划快照、回滚。"""

from __future__ import annotations

from app.db.base import session_scope
from app.db.models import (
    Plan,
    PlanSnapshot,
    PlanTask,
    utcnow,
)
from app.engine import task_versions

from .plan_lookup import _load_plan
from .plan_payload import (
    _error,
    _iso,
    _snapshot_dict,
    router,
)
from .structure import (
    _ensure_plan_structure_editable,
)


@router.get("/plans/{plan_id}/tasks/{task_uid}/versions")
def list_task_versions(plan_id: str, task_uid: str) -> dict:
    """任务内容的版本历史（新→旧），用于任务行上的 ``v7`` 展开。"""
    with session_scope() as s:
        task = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id, PlanTask.task_uid == task_uid)
            .one_or_none()
        )
        if task is None:
            raise _error(404, "task_not_found", "任务不存在")
        rows = task_versions.list_rows(s, plan_id, task_uid)
        return {
            "task_uid": task_uid,
            "current": int(task.version or 1),
            "items": [task_versions.version_dict(row) for row in rows],
        }


@router.get("/plans/{plan_id}/tasks/{task_uid}/versions/{version}")
def get_task_version(plan_id: str, task_uid: str, version: int) -> dict:
    """某个历史版本的完整内容（供查看与对比）。"""
    with session_scope() as s:
        row = task_versions.version_row(s, plan_id, task_uid, version)
        if row is None:
            raise _error(404, "version_not_found", f"任务 {task_uid} 没有 v{version}")
        return task_versions.version_dict(row, include_body=True)


@router.get("/plans/{plan_id}/snapshots")
def list_snapshots(plan_id: str) -> dict:
    with session_scope() as s:
        if s.get(Plan, plan_id) is None:
            raise _error(404, "plan_not_found", "计划不存在")
        rows = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .all()
        )
        return {
            "items": [
                {
                    "version": row.version,
                    "metrics": row.metrics_json or {},
                    "is_valid": row.is_valid,
                    "validation": row.validation_json or {},
                    "created_at": _iso(row.created_at),
                }
                for row in rows
            ]
        }


@router.get("/plans/{plan_id}/snapshots/{version}")
def get_snapshot(plan_id: str, version: int) -> dict:
    """只读回看某一版快照：给前端「切到 v3 看一眼」用，不写任何规划数据。

    与 restore 的区别是这里只读：restore 会删掉当前 plan_tasks 并按快照重建。
    """
    with session_scope() as s:
        if s.get(Plan, plan_id) is None:
            raise _error(404, "plan_not_found", "计划不存在")
        row = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id, PlanSnapshot.version == version)
            .one_or_none()
        )
        if row is None:
            raise _error(404, "snapshot_not_found", "快照不存在")
        data = _snapshot_dict(row, include_tasks=True) or {}
        # 快照里存的是生成当时的原样字段；node_key 是后来才有的，缺失时按角色兜底，
        # 保证前端拿到的一律是完整形状（与 /plans/{id} 的 tasks 同构）。
        data["tasks"] = [
            {
                "task_uid": item.get("task_uid") or item.get("uid"),
                "title": item.get("title") or "",
                "description": item.get("description") or "",
                "deps": item.get("deps") or [],
                "design_section": item.get("design_section"),
                "acceptance": item.get("acceptance") or [],
                "role_key": item.get("role_key") or item.get("role") or "dev",
                "node_key": item.get("node_key") or item.get("role_key") or item.get("role") or "dev",
                "effort": item.get("effort") or "M",
                "priority": item.get("priority") or "P1",
            }
            for item in (row.tasks_json or [])
        ]
        return data


@router.post("/plans/{plan_id}/restore/{version}")
def restore_snapshot(plan_id: str, version: int) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        _ensure_plan_structure_editable(s, plan)
        if plan.status in {"committed", "archived"}:
            raise _error(400, "plan_locked", "已提交或已归档的计划不能恢复快照")
        snapshot = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id, PlanSnapshot.version == version)
            .one_or_none()
        )
        if snapshot is None:
            raise _error(404, "snapshot_not_found", "快照不存在")
        s.query(PlanTask).filter(PlanTask.plan_id == plan_id).delete()
        for index, task in enumerate(snapshot.tasks_json or []):
            s.add(
                PlanTask(
                    plan_id=plan_id,
                    task_uid=task.get("task_uid"),
                    title=task.get("title") or "",
                    description=task.get("description") or "",
                    deps_json=task.get("deps") or [],
                    design_section=task.get("design_section"),
                    acceptance_json=task.get("acceptance") or [],
                    role_key=task.get("role_key") or "dev",
                    effort=task.get("effort") or "M",
                    priority=task.get("priority") or "P1",
                    order_index=index,
                )
            )
        plan.status = "editing"
        plan.updated_at = utcnow()
    return _load_plan(plan_id)
