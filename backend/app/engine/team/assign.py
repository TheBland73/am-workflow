"""装配：把团队落到节点与运行配置上。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import (
    Node,
    Plan,
    PlanNode,
    RoleAssignment,
    TeamConfig,
)
from app.engine import plan_nodes
from app.engine.roles import catalog as role_catalog

from .model_resolve import (
    family_defaults,
    family_for,
    model_index,
    normalize_strategy,
    resolve_model,
)
from .picker import (
    _Picker,
    candidates,
    resources_for,
)
from .serialize import (
    serialize_assignment,
)


def instantiate(
    session: Session,
    team: TeamConfig,
    plan: Plan,
    strategy: str | None = None,
    overwrite: bool = False,
) -> dict:
    """按策略把模型与资源铺到计划的每个节点上，返回 {created, updated, kept, items}。

    ``pinned`` 的行是人工逐节点覆盖，任何策略都不会改写它；
    ``overwrite=False`` 时其余「已有模型」的行也保持原样，只有新增节点会被铺。
    """
    picked = normalize_strategy(strategy or team.strategy)
    team.strategy = picked
    # 团队还没绑计划时顺手绑定：这样 GET /team/configs?plan_id= 能直接找到它
    if team.plan_id != plan.id and not team.plan_id:
        team.plan_id = plan.id

    nodes = (
        session.query(PlanNode)
        .filter(PlanNode.plan_id == plan.id)
        .order_by(PlanNode.order_index.asc(), PlanNode.id.asc())
        .all()
    )
    picker = _Picker(
        candidates(session),
        picked,
        family_defaults_map=family_defaults(team),
        default_model=team.default_model_id,
        default_fallback=team.default_fallback_model_id,
    )
    existing = {
        row.node_uid: row
        for row in session.query(RoleAssignment)
        .filter(RoleAssignment.team_id == team.id)
        .all()
    }
    models = model_index(session)

    created = 0
    updated = 0
    kept = 0
    touched: list[RoleAssignment] = []
    for node in nodes:
        role_key = plan_nodes.role_of(node)
        family = family_for(role_key, node.type_key)
        row = existing.get(node.node_uid)
        # pinned 是人工覆盖；overwrite=False 时已有模型的行也不动（只补新节点）
        keep = row is not None and (row.pinned or (not overwrite and row.model_id is not None))
        if keep:
            row.node_name = node.name or row.node_name
            row.role_key = role_key
            row.type_key = node.type_key or row.type_key
            row.family = family
            kept += 1
            touched.append(row)
            continue

        previous = row.model_id if row is not None else None
        if row is None:
            row = RoleAssignment(team_id=team.id, node_uid=node.node_uid)
            session.add(row)
            existing[node.node_uid] = row
            created += 1
        else:
            updated += 1
        chosen = picker.pick(family)
        row.node_name = node.name or ""
        row.role_key = role_key
        row.type_key = node.type_key or ""
        row.family = family
        row.pinned = False
        row.model_id = chosen["model_id"] if chosen else None
        row.fallback_model_id = (
            previous
            if previous is not None and previous != (chosen or {}).get("model_id")
            else picker.fallback_for(family, chosen)
        )
        quota = resources_for(family)
        row.concurrency = quota["concurrency"]
        row.timeout_s = quota["timeout_s"]
        row.temperature = quota["temperature"]
        row.budget_tokens = int(row.budget_tokens or 0)
        row.tags_json = list(row.tags_json or [])
        row.notes = row.notes or ""
        touched.append(row)

    session.flush()
    models = model_index(session)
    items = [serialize_assignment(row, models) for row in touched]
    return {"created": created, "updated": updated, "kept": kept, "items": items}


def _assignment_for_node(
    node: Node,
    config: dict,
    by_uid: dict[str, RoleAssignment],
    by_role: dict[str, RoleAssignment],
    by_family: dict[str, RoleAssignment],
) -> RoleAssignment | None:
    """按 node_uid / node_key → 角色 → 家族 的顺序匹配分配行（先精确，后模糊）。"""
    for key in (config.get("node_uid"), node.node_key, config.get("team_node_uid")):
        if key and str(key) in by_uid:
            return by_uid[str(key)]

    raw_role = str(config.get("role_key") or config.get("role") or "")
    role_key = role_catalog.normalize_role_key(raw_role)
    if not role_key:
        type_key = str(config.get("type_key") or "")
        if type_key:
            role_key = role_catalog.normalize_role_key(
                role_catalog.role_for_type_key(type_key)
            )
        else:
            role_key = role_catalog.normalize_role_key(
                role_catalog.role_for_legacy(str(node.type or ""))
            )
    if role_key and role_key in by_role:
        return by_role[role_key]

    spec = role_catalog.get_role(role_key) if role_key else None
    family = spec.family if spec is not None else family_for(role_key or "", config.get("type_key"))
    return by_family.get(family)


def apply(
    session: Session,
    team: TeamConfig,
    plan_id: str | None = None,
    run_id: str | None = None,
) -> dict:
    """把团队配置写进运行期节点（``config_json.team``）或绑定到计划。

    两者都给时以 run_id 为准：运行已经开跑，节点上的绑定才是真正生效的那份。
    """
    if not plan_id and not run_id:
        raise ValueError("plan_id or run_id is required")

    rows = (
        session.query(RoleAssignment)
        .filter(RoleAssignment.team_id == team.id)
        .order_by(RoleAssignment.id.asc())
        .all()
    )

    if run_id:
        by_uid = {row.node_uid: row for row in rows}
        by_role: dict[str, RoleAssignment] = {}
        by_family: dict[str, RoleAssignment] = {}
        for row in rows:
            by_role.setdefault(row.role_key, row)
            by_family.setdefault(row.family, row)
        nodes = (
            session.query(Node)
            .filter(Node.run_id == run_id)
            .order_by(Node.order_index.asc(), Node.id.asc())
            .all()
        )
        applied = 0
        for node in nodes:
            config = dict(node.config_json or {})
            row = _assignment_for_node(node, config, by_uid, by_role, by_family)
            family = row.family if row is not None else family_for(
                str(config.get("role_key") or ""), config.get("type_key")
            )
            model_id, fallback = resolve_model(team, family, row)
            if row is None and model_id is None:
                # 什么都没配：保持原样，别把「没有模型」写成显式 null 覆盖角色默认
                continue
            quota = resources_for(family)
            config["team"] = {
                "team_id": team.id,
                "model_id": model_id,
                "fallback_model_id": fallback,
                "concurrency": row.concurrency if row is not None else quota["concurrency"],
                "timeout_s": row.timeout_s if row is not None else quota["timeout_s"],
                "budget_tokens": row.budget_tokens if row is not None else 0,
                "temperature": row.temperature if row is not None else quota["temperature"],
                # 审计用：override = 人工逐节点，policy = 策略铺的，inherited = 继承默认
                "source": (
                    "override"
                    if row is not None and row.pinned
                    else ("policy" if row is not None else "inherited")
                ),
            }
            # 执行器只认 config.model_id 的捷径：先看它，再看 team.model_id
            if model_id is not None:
                config["model_id"] = model_id
            node.config_json = config
            applied += 1
        return {"team_id": team.id, "applied": applied, "target": "run"}

    team.plan_id = plan_id
    session.flush()
    return {"team_id": team.id, "applied": len(rows), "target": "plan"}
