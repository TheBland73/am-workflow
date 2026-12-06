"""共享底座：router、序列化辅助、计划读取、常量。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.config import settings
from app.db.base import session_scope
from app.db.models import (
    ModelEntry,
    Plan,
    PlanSnapshot,
    PlanTask,
)
from app.engine import task_versions
from app.graph import document as graph_doc

router = APIRouter(tags=["plans"])


def _layout_view(session, plan: Plan) -> dict:
    """画布坐标：任务坐标在 ``plans.layout_json``，节点坐标在图的真相里（P0-4 S3）。

    两处合起来才是前端看到的那一张坐标表；合成动作放在读侧，写侧各写各的入口。
    """
    view = dict(plan.layout_json or {})
    for uid, point in graph_doc.load_document(session, plan)["layout"].items():
        view[uid] = {"x": point[0], "y": point[1]}
    return view


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _error(status: int, code: str, message: str, hint: str = "", **details):
    return HTTPException(
        status_code=status,
        detail={"code": code, "message": message, "hint": hint, "details": details},
    )


def _task_dict(task: PlanTask) -> dict:
    return {
        "id": task.id,
        "task_uid": task.task_uid,
        "title": task.title,
        "description": task.description,
        "deps": list(task.deps_json or []),
        "design_section": task.design_section,
        "acceptance": list(task.acceptance_json or []),
        "role_key": task.role_key,
        "node_key": task.node_key or task.role_key or "dev",
        "effort": task.effort,
        "priority": task.priority,
        "order_index": task.order_index,
        "version": int(task.version or 1),
        "version_label": task_versions.task_label(task),
        "node_uid": task.node_uid or None,
    }


def _snapshot_dict(snapshot: PlanSnapshot | None, include_tasks: bool = False) -> dict | None:
    if snapshot is None:
        return None
    data = {
        "version": snapshot.version,
        "metrics": snapshot.metrics_json or {},
        "waves": snapshot.waves_json or {},
        "critical_path": list(snapshot.critical_path_json or []),
        "dag": snapshot.dag_json or {},
        "coverage": snapshot.coverage_json or {},
        "validation": snapshot.validation_json or {},
        "is_valid": snapshot.is_valid,
        "definition_hash": snapshot.definition_hash,
        "published_at": _iso(snapshot.published_at),
        "created_at": _iso(snapshot.created_at),
    }
    if include_tasks:
        data["tasks"] = list(snapshot.tasks_json or [])
    return data


def _plan_dict(plan: Plan) -> dict:
    return {
        "id": plan.id,
        "product_name": plan.product_name,
        "source_type": plan.source_type,
        "source_ref": plan.source_ref,
        "status": plan.status,
        "model_id": plan.model_id,
        "error": plan.error,
        "run_id": plan.run_id,
        "created_at": _iso(plan.created_at),
        "updated_at": _iso(plan.updated_at),
    }


def _load_plan(plan_id: str) -> dict:
    with session_scope() as s:
        plan = s.get(Plan, plan_id)
        if plan is None:
            raise _error(404, "plan_not_found", "计划不存在")
        tasks = (
            s.query(PlanTask)
            .filter(PlanTask.plan_id == plan_id)
            .order_by(PlanTask.order_index.asc(), PlanTask.id.asc())
            .all()
        )
        snapshot = (
            s.query(PlanSnapshot)
            .filter(PlanSnapshot.plan_id == plan_id)
            .order_by(PlanSnapshot.version.desc())
            .first()
        )
        model_name = None
        if plan.model_id:
            model = s.get(ModelEntry, plan.model_id)
            model_name = (model.display_name or model.model_name) if model else None
        published = (
            s.query(PlanSnapshot)
            .filter(
                PlanSnapshot.plan_id == plan_id,
                PlanSnapshot.published_at.isnot(None),
            )
            .order_by(PlanSnapshot.published_at.desc())
            .first()
        )
        return {
            "plan": {
                **_plan_dict(plan),
                "design_text": plan.design_text,
                "raw_output": plan.raw_output,
                "model_name": model_name,
                "sections": list(plan.sections_json or []),
                "budget_tokens": settings.default_budget_tokens,
                "layout": _layout_view(s, plan),
                # 发布态：这一版被冻结成运行时的版本号与指纹；未发布为 None
                "published_version": published.version if published else None,
                "published_at": _iso(published.published_at) if published else None,
                "definition_hash": published.definition_hash if published else None,
            },
            "tasks": [_task_dict(task) for task in tasks],
            "snapshot": _snapshot_dict(snapshot),
        }


EFFORT_POINTS = {"S": 1, "M": 2, "L": 3, "XL": 5}


def _section_index(sections: list[dict], section: dict | None) -> int | None:
    if section is None:
        return None
    for index, item in enumerate(sections):
        if item is section:
            return index
        if item.get("key") == section.get("key") and item.get("line") == section.get("line"):
            return index
    return None
