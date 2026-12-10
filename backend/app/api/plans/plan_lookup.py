"""按 plan_id 读出计划、任务与最新快照的完整响应体。"""

from __future__ import annotations

from app.config import settings
from app.db.base import session_scope
from app.db.models import (
    ModelEntry,
    Plan,
    PlanSnapshot,
    PlanTask,
)

from .plan_payload import (
    _error,
    _iso,
    _plan_dict,
    _snapshot_dict,
    _task_dict,
)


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
                "layout": dict(plan.layout_json or {}),
                # 发布态：这一版被冻结成运行时的版本号与指纹；未发布为 None
                "published_version": published.version if published else None,
                "published_at": _iso(published.published_at) if published else None,
                "definition_hash": published.definition_hash if published else None,
            },
            "tasks": [_task_dict(task) for task in tasks],
            "snapshot": _snapshot_dict(snapshot),
        }
