"""序列化：角色分配与团队摘要的面向前端形状。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import (
    RoleAssignment,
    TeamConfig,
)

from .common import (
    _iso,
    family_defaults,
    normalize_strategy,
)
from .picker import (
    heterogeneity,
)


def serialize_assignment(row: RoleAssignment, models: dict[int, dict] | None = None) -> dict:
    """角色实例 → snake_case JSON（前端 TeamAssignment 的形状）。"""
    models = models or {}
    model = models.get(row.model_id or -1) or {}
    return {
        "id": row.id,
        "team_id": row.team_id,
        "node_uid": row.node_uid,
        "node_name": row.node_name,
        "role_key": row.role_key,
        "type_key": row.type_key,
        "family": row.family,
        "model_id": row.model_id,
        "model_name": model.get("model_name"),
        "provider_name": model.get("provider_name"),
        "fallback_model_id": row.fallback_model_id,
        "concurrency": row.concurrency,
        "timeout_s": row.timeout_s,
        "budget_tokens": row.budget_tokens,
        "temperature": row.temperature,
        "tags_json": list(row.tags_json or []),
        "notes": row.notes or "",
        "pinned": bool(row.pinned),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def serialize_team(row: TeamConfig, counts: int | dict | None = 0) -> dict:
    """团队配置 → snake_case JSON；``counts`` 可以是数字或 {team_id: 数量}。"""
    if isinstance(counts, dict):
        count = int(counts.get(row.id, 0))
    else:
        count = int(counts or 0)
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description or "",
        "plan_id": row.plan_id,
        "is_default": bool(row.is_default),
        "strategy": normalize_strategy(row.strategy),
        "default_model_id": row.default_model_id,
        "default_fallback_model_id": row.default_fallback_model_id,
        "family_defaults": family_defaults(row),
        "assignment_count": count,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def summaries(session: Session, plan_ids: list[str] | None = None) -> list[dict]:
    """计划列表用的小结：判定节点数、有效模型数、体检分。"""
    query = session.query(TeamConfig)
    if plan_ids:
        query = query.filter(TeamConfig.plan_id.in_(plan_ids))
    else:
        query = query.filter(TeamConfig.plan_id.isnot(None))
    out: list[dict] = []
    for team in query.order_by(TeamConfig.created_at.desc()).all():
        rows = (
            session.query(RoleAssignment)
            .filter(RoleAssignment.team_id == team.id)
            .all()
        )
        report = heterogeneity(session, team)
        out.append({
            "team_id": team.id,
            "plan_id": team.plan_id,
            "name": team.name,
            "strategy": normalize_strategy(team.strategy),
            "assignment_count": len(rows),
            "judge_nodes": report["judge_nodes"],
            "distinct_models": report["distinct_models"],
            "score": report["score"],
            "ok": report["ok"],
        })
    return out
