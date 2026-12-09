"""运行 API 的共享底座：router、序列化与配置合并辅助、编辑锁状态集。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.db.base import session_scope
from app.db.models import Run

router = APIRouter(tags=["runs"])

EDITABLE_RUN_STATUSES = ("created", "waiting_human")


def _iso(value) -> str | None:
    return value.isoformat() if value else None


def _run_or_404(run_id: str) -> dict:
    with session_scope() as s:
        run = s.get(Run, run_id)
        if run is None:
            raise HTTPException(404, "run 不存在")
        return {"id": run.id, "status": run.status, "config": dict(run.config_json or {})}


def _run_dict(run: Run) -> dict:
    return {
        "id": run.id, "workflow_id": run.workflow_id, "status": run.status,
        "current_phase": run.current_phase, "idea": run.idea_text,
        "created_at": _iso(run.created_at), "finished_at": _iso(run.finished_at),
        "budget_tokens": run.budget_tokens, "budget_usd": run.budget_usd, "error": run.error,
        # 编排来源：三列全空 = 非编排产生的运行（模板直跑 / 历史 legacy）
        "plan_id": run.plan_id, "plan_version": run.plan_version,
        "definition_hash": run.definition_hash,
        "config": dict(run.config_json or {}),
    }


def _merge_run_config(base: dict, patch: dict) -> dict:
    """按分组浅合并一层：只改 params.discussion 时，params.context 等其他分组保持不变。"""
    merged = dict(base)
    for key in ("automation", "params", "rosters"):
        if key not in patch:
            continue
        value = patch[key]
        current = merged.get(key)
        if isinstance(current, dict) and isinstance(value, dict):
            section = dict(current)
            for name, item in value.items():
                section[name] = ({**section[name], **item}
                                 if isinstance(section.get(name), dict) and isinstance(item, dict)
                                 else item)
            merged[key] = section
        else:
            merged[key] = value
    return merged
