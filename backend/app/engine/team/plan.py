"""计划级：读/建/改计划团队。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import (
    Plan,
    RoleAssignment,
    TeamConfig,
)

from .assign import (
    instantiate,
)
from .model_resolve import (
    DEFAULT_STRATEGY,
    FAMILIES,
    family_defaults,
    normalize_strategy,
)


def team_for_plan(session: Session, plan_id: str) -> TeamConfig | None:
    return (
        session.query(TeamConfig)
        .filter(TeamConfig.plan_id == plan_id)
        .order_by(TeamConfig.created_at.desc(), TeamConfig.id.desc())
        .first()
    )


def ensure_team_for_plan(session: Session, plan: Plan) -> TeamConfig:
    """取计划绑定的团队；没有就地建一份空配置（面板打开即可用，无需先去别处建团队）。"""
    team = team_for_plan(session, plan.id)
    if team is not None:
        return team
    team = TeamConfig(
        name=f"{plan.product_name or 'Plan'} 团队",
        description="从编排工作台自动创建",
        plan_id=plan.id,
        strategy=DEFAULT_STRATEGY,
    )
    session.add(team)
    session.flush()
    return team


def set_defaults(
    session: Session,
    team: TeamConfig,
    default_model_id: int | None = None,
    default_fallback_model_id: int | None = None,
    strategy: str | None = None,
) -> TeamConfig:
    """改计划默认模型/策略；策略行随之重排，pinned 行保持不动。"""
    if strategy is not None:
        team.strategy = normalize_strategy(strategy)
    if default_model_id is not None:
        team.default_model_id = int(default_model_id) if default_model_id else None
    if default_fallback_model_id is not None:
        team.default_fallback_model_id = (
            int(default_fallback_model_id) if default_fallback_model_id else None
        )
    if team.plan_id:
        plan = session.get(Plan, team.plan_id)
        if plan is not None:
            instantiate(session, team, plan, overwrite=True)
    session.flush()
    return team


def set_family_defaults(session: Session, team: TeamConfig, payload: dict) -> dict:
    """整体替换族默认（只认 FAMILIES）。传空 dict 表示清空继承。"""
    cleaned: dict[str, dict] = {}
    for family in FAMILIES:
        item = payload.get(family)
        if not isinstance(item, dict):
            continue
        model_id = item.get("model_id")
        fallback = item.get("fallback_model_id")
        if not model_id and not fallback:
            continue
        cleaned[family] = {
            "model_id": int(model_id) if model_id else None,
            "fallback_model_id": int(fallback) if fallback else None,
        }
    team.family_defaults_json = cleaned
    if team.plan_id:
        plan = session.get(Plan, team.plan_id)
        if plan is not None:
            instantiate(session, team, plan, overwrite=True)
    session.flush()
    return family_defaults(team)


def copy_from(session: Session, target: TeamConfig, source: TeamConfig) -> dict:
    """把另一份计划配置复制过来：策略/默认/族默认全量，节点只复制 pinned 覆盖。

    覆盖按 node_uid 对齐；目标计划里不存在的节点直接跳过（编译产物可能不同）。
    """
    if source.id == target.id:
        return {"copied": 0, "skipped": 0, "source_team_id": source.id}
    target.strategy = normalize_strategy(source.strategy)
    target.default_model_id = source.default_model_id
    target.default_fallback_model_id = source.default_fallback_model_id
    target.family_defaults_json = dict(source.family_defaults_json or {})

    source_rows = (
        session.query(RoleAssignment)
        .filter(RoleAssignment.team_id == source.id, RoleAssignment.pinned.is_(True))
        .all()
    )
    # 先把目标计划按新策略铺一遍：节点行要先存在，逐节点覆盖才有落点
    if target.plan_id:
        plan = session.get(Plan, target.plan_id)
        if plan is not None:
            instantiate(session, target, plan, overwrite=True)
    existing = {
        row.node_uid: row
        for row in session.query(RoleAssignment)
        .filter(RoleAssignment.team_id == target.id)
        .all()
    }
    copied = 0
    skipped = 0
    for row in source_rows:
        target_row = existing.get(row.node_uid)
        if target_row is None:
            skipped += 1
            continue
        target_row.model_id = row.model_id
        target_row.fallback_model_id = row.fallback_model_id
        target_row.concurrency = row.concurrency
        target_row.timeout_s = row.timeout_s
        target_row.budget_tokens = row.budget_tokens
        target_row.temperature = row.temperature
        target_row.pinned = True
        copied += 1

    session.flush()
    return {"copied": copied, "skipped": skipped, "source_team_id": source.id}
