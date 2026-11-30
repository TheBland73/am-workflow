"""Change Team Configuration API：团队配置、模型候选、角色实例与异构体检。

这组接口回答四件事——

- 团队配置 CRUD（``/team/configs``），一次编排一份「谁、用哪个模型、拿多少资源」；
- 模型候选（``/team/candidates``）：只有启用的模型 + 启用的供应商才会出现；
- 角色实例化（``/instantiate``、``/assignments``）：把策略铺到计划节点上，也允许逐节点手工改；
- 异构模型防御（``/heterogeneity``）与运行期落地（``/apply``）：
  前者体检「判定节点是不是同源」，后者把绑定写进 run 节点，执行时按节点模型跑。

错误信息用英文，字段一律 snake_case（与前端 ``client.ts`` 的 teamConfigs 等函数对齐）。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func

from app.db.base import session_scope
from app.db.models import ModelEntry, Plan, PlanNode, RoleAssignment, Run, TeamConfig
from app.engine import plan_nodes
from app.engine import team as team_engine

router = APIRouter(prefix="/team", tags=["team"])


# ---------------- 请求模型 ----------------
class TeamCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = ""
    plan_id: str | None = None
    strategy: str = "heterogeneous"
    is_default: bool = False


class TeamPatchIn(BaseModel):
    name: str | None = None
    description: str | None = None
    plan_id: str | None = None
    strategy: str | None = None
    is_default: bool | None = None
    default_model_id: int | None = None
    default_fallback_model_id: int | None = None


class FamilyDefault(BaseModel):
    model_id: int | None = None
    fallback_model_id: int | None = None


class FamilyDefaultsIn(BaseModel):
    items: dict[str, FamilyDefault] = Field(default_factory=dict)


class CopyFromIn(BaseModel):
    source_team_id: str = Field(min_length=1, max_length=24)


class InstantiateIn(BaseModel):
    plan_id: str = Field(min_length=1, max_length=24)
    strategy: str | None = None
    overwrite: bool = False


class AssignmentIn(BaseModel):
    node_uid: str = Field(min_length=1, max_length=40)
    model_id: int | None = None
    fallback_model_id: int | None = None
    concurrency: int | None = None
    timeout_s: int | None = None
    budget_tokens: int | None = None
    temperature: float | None = None
    notes: str | None = None
    tags_json: list[str] | None = None


class AssignmentsIn(BaseModel):
    items: list[AssignmentIn] = Field(default_factory=list)


class ApplyIn(BaseModel):
    plan_id: str | None = None
    run_id: str | None = None


# ---------------- 内部工具 ----------------
def _team_or_404(s, team_id: str) -> TeamConfig:
    row = s.get(TeamConfig, team_id)
    if row is None:
        raise HTTPException(404, f"Team not found: {team_id}")
    return row


def _plan_or_404(s, plan_id: str) -> Plan:
    row = s.get(Plan, plan_id)
    if row is None:
        raise HTTPException(404, f"Plan not found: {plan_id}")
    return row


def _check_strategy(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if text not in team_engine.STRATEGIES:
        raise HTTPException(
            400,
            f"Unknown strategy: {value}. Expected one of {', '.join(team_engine.STRATEGIES)}.",
        )
    return text


def _clear_default(s, keep_id: str | None = None) -> None:
    """默认团队唯一：设默认时把别人摘掉，避免出现两个默认。"""
    query = s.query(TeamConfig).filter(TeamConfig.is_default.is_(True))
    if keep_id:
        query = query.filter(TeamConfig.id != keep_id)
    query.update({TeamConfig.is_default: False}, synchronize_session=False)


def _assignments(s, team_id: str) -> list[RoleAssignment]:
    return (
        s.query(RoleAssignment)
        .filter(RoleAssignment.team_id == team_id)
        .order_by(RoleAssignment.id.asc())
        .all()
    )


def _detail(s, row: TeamConfig) -> dict:
    rows = _assignments(s, row.id)
    models = team_engine.model_index(s)
    return {
        **team_engine.serialize_team(row, len(rows)),
        "assignments": [team_engine.serialize_assignment(item, models) for item in rows],
        "heterogeneity": team_engine.heterogeneity(s, row),
    }


def _check_model(s, model_id: int | None) -> None:
    """手工绑定的模型必须存在且启用，否则运行时会静默回落（更难查）。"""
    if model_id is None:
        return
    row = s.get(ModelEntry, model_id)
    if row is None or not row.enabled:
        raise HTTPException(400, f"Unknown or disabled model: {model_id}")


# ---------------- 团队配置 ----------------
@router.get("/configs")
def list_teams(plan_id: str | None = None) -> dict:
    with session_scope() as s:
        query = s.query(TeamConfig)
        if plan_id:
            query = query.filter(TeamConfig.plan_id == plan_id)
        rows = query.order_by(TeamConfig.created_at.desc(), TeamConfig.id.asc()).all()
        counts = {
            team_id: count
            for team_id, count in (
                s.query(RoleAssignment.team_id, func.count(RoleAssignment.id))
                .group_by(RoleAssignment.team_id)
                .all()
            )
        }
        return {"items": [team_engine.serialize_team(row, counts) for row in rows]}


@router.post("/configs", status_code=201)
def create_team(payload: TeamCreateIn) -> dict:
    strategy = _check_strategy(payload.strategy) or team_engine.DEFAULT_STRATEGY
    with session_scope() as s:
        plan_id = payload.plan_id or None
        if plan_id:
            _plan_or_404(s, plan_id)
        row = TeamConfig(
            name=payload.name.strip(),
            description=payload.description or "",
            plan_id=plan_id,
            strategy=strategy,
            is_default=bool(payload.is_default),
        )
        s.add(row)
        s.flush()
        if row.is_default:
            _clear_default(s, keep_id=row.id)
        s.flush()
        return _detail(s, row)


@router.get("/configs/{team_id}")
def get_team(team_id: str) -> dict:
    with session_scope() as s:
        return _detail(s, _team_or_404(s, team_id))


@router.patch("/configs/{team_id}")
def patch_team(team_id: str, payload: TeamPatchIn) -> dict:
    data = payload.model_dump(exclude_unset=True)
    with session_scope() as s:
        row = _team_or_404(s, team_id)
        if "strategy" in data:
            row.strategy = _check_strategy(data["strategy"]) or team_engine.DEFAULT_STRATEGY
        if "plan_id" in data:
            plan_id = data["plan_id"] or None
            if plan_id:
                _plan_or_404(s, plan_id)
            row.plan_id = plan_id
            if plan_id:
                # 一个计划只挂一个团队：绑定即顶掉同计划下的其它团队，绑定关系只有一处真相
                for other in (
                    s.query(TeamConfig)
                    .filter(TeamConfig.plan_id == plan_id, TeamConfig.id != row.id)
                    .all()
                ):
                    other.plan_id = None
        if data.get("name"):
            row.name = str(data["name"]).strip()
        if "description" in data and data["description"] is not None:
            row.description = data["description"]
        if "is_default" in data and data["is_default"] is not None:
            row.is_default = bool(data["is_default"])
            if row.is_default:
                _clear_default(s, keep_id=row.id)
        if "default_model_id" in data:
            _check_model(s, data["default_model_id"])
            row.default_model_id = data["default_model_id"] or None
        if "default_fallback_model_id" in data:
            _check_model(s, data["default_fallback_model_id"])
            row.default_fallback_model_id = data["default_fallback_model_id"] or None
        if ("default_model_id" in data or "default_fallback_model_id" in data or "strategy" in data) and row.plan_id:
            # 默认模型/策略变了，策略行要跟着重排；pinned 行由 instantiate 保住
            team_engine.instantiate(s, row, _plan_or_404(s, row.plan_id), overwrite=True)
        s.flush()
        return _detail(s, row)


@router.delete("/configs/{team_id}", status_code=204)
def delete_team(team_id: str) -> Response:
    with session_scope() as s:
        row = _team_or_404(s, team_id)
        # 默认标记先摘掉再删：避免别处留有指向已删团队的状态
        if row.is_default:
            row.is_default = False
        s.query(RoleAssignment).filter(RoleAssignment.team_id == team_id).delete(
            synchronize_session=False
        )
        s.delete(row)
    return Response(status_code=204)


# ---------------- 候选模型 ----------------
@router.get("/candidates")
def list_candidates() -> dict:
    with session_scope() as s:
        return {"items": team_engine.candidates(s)}


# ---------------- 角色实例化 ----------------
@router.post("/configs/{team_id}/instantiate")
def instantiate_team(team_id: str, payload: InstantiateIn) -> dict:
    strategy = _check_strategy(payload.strategy)
    with session_scope() as s:
        row = _team_or_404(s, team_id)
        plan = _plan_or_404(s, payload.plan_id)
        result = team_engine.instantiate(
            s, row, plan, strategy=strategy, overwrite=bool(payload.overwrite)
        )
        return {"team_id": row.id, **result}


@router.put("/configs/{team_id}/assignments")
def put_assignments(team_id: str, payload: AssignmentsIn) -> dict:
    with session_scope() as s:
        row = _team_or_404(s, team_id)
        nodes: dict[str, PlanNode] = {}
        if row.plan_id:
            nodes = {
                node.node_uid: node
                for node in s.query(PlanNode).filter(PlanNode.plan_id == row.plan_id).all()
            }
        existing = {item.node_uid: item for item in _assignments(s, team_id)}
        touched: list[RoleAssignment] = []
        for item in payload.items:
            _check_model(s, item.model_id)
            if item.fallback_model_id is not None:
                _check_model(s, item.fallback_model_id)
            assignment = existing.get(item.node_uid)
            if assignment is None:
                assignment = RoleAssignment(team_id=team_id, node_uid=item.node_uid)
                s.add(assignment)
                existing[item.node_uid] = assignment
            node = nodes.get(item.node_uid)
            if node is not None:
                role_key = plan_nodes.role_of(node)
                assignment.node_name = node.name or assignment.node_name
                assignment.role_key = role_key
                assignment.type_key = node.type_key or assignment.type_key
                assignment.family = team_engine.family_for(role_key, node.type_key)
            data = item.model_dump(exclude_unset=True)
            # 手工改过的行一律钉住：之后改策略/默认模型不会把人的决定冲掉
            assignment.pinned = True
            if "fallback_model_id" in data:
                assignment.fallback_model_id = data["fallback_model_id"]
            if "model_id" in data and data["model_id"] != assignment.model_id:
                # 换模型时把旧模型留作兜底：前端整份回传时也以模型变更为准
                if data["model_id"] is not None and assignment.model_id is not None:
                    assignment.fallback_model_id = assignment.model_id
                assignment.model_id = data["model_id"]
            if data.get("concurrency") is not None:
                assignment.concurrency = max(1, int(data["concurrency"]))
            if data.get("timeout_s") is not None:
                assignment.timeout_s = max(1, int(data["timeout_s"]))
            if data.get("budget_tokens") is not None:
                assignment.budget_tokens = max(0, int(data["budget_tokens"]))
            if data.get("temperature") is not None:
                assignment.temperature = float(data["temperature"])
            if data.get("notes") is not None:
                assignment.notes = str(data["notes"])
            if data.get("tags_json") is not None:
                assignment.tags_json = list(data["tags_json"])
            touched.append(assignment)
        s.flush()
        models = team_engine.model_index(s)
        return {"items": [team_engine.serialize_assignment(item, models) for item in touched]}


@router.delete("/configs/{team_id}/assignments/{assignment_id}", status_code=204)
def delete_assignment(team_id: str, assignment_id: int) -> Response:
    with session_scope() as s:
        _team_or_404(s, team_id)
        row = s.get(RoleAssignment, assignment_id)
        if row is None or row.team_id != team_id:
            raise HTTPException(404, f"Assignment not found: {assignment_id}")
        s.delete(row)
    return Response(status_code=204)


# ---------------- 异构体检与落地 ----------------
@router.get("/configs/{team_id}/heterogeneity")
def team_heterogeneity(team_id: str) -> dict:
    with session_scope() as s:
        return team_engine.heterogeneity(s, _team_or_404(s, team_id))


@router.post("/configs/{team_id}/apply")
def apply_team(team_id: str, payload: ApplyIn) -> dict:
    plan_id = payload.plan_id or None
    run_id = payload.run_id or None
    if not plan_id and not run_id:
        raise HTTPException(400, "apply requires plan_id or run_id")
    with session_scope() as s:
        row = _team_or_404(s, team_id)
        if run_id:
            if s.get(Run, run_id) is None:
                raise HTTPException(404, f"Run not found: {run_id}")
        if plan_id:
            _plan_or_404(s, plan_id)
        return team_engine.apply(s, row, plan_id=plan_id, run_id=run_id)


# ---------------- 计划级入口：一个计划一份配置，打开即可用 ----------------
@router.get("/plan/{plan_id}")
def team_of_plan(plan_id: str) -> dict:
    """取计划绑定的团队；没有就地建一份空配置（面板打开即可用）。

    GET 里建数据是为了免掉「先建团队再配置」的两步；团队名默认取计划名，
    之后可以 PATCH 改。返回体与 ``GET /configs/{id}`` 同形，面板只发一次请求。
    """
    with session_scope() as s:
        plan = _plan_or_404(s, plan_id)
        row = team_engine.ensure_team_for_plan(s, plan)
        s.flush()
        return _detail(s, row)


@router.put("/configs/{team_id}/family-defaults")
def put_family_defaults(team_id: str, payload: FamilyDefaultsIn) -> dict:
    """整体替换「角色族默认模型」：judge / exec / plan 三族，空对象表示清空。"""
    with session_scope() as s:
        row = _team_or_404(s, team_id)
        items: dict[str, dict] = {}
        for family, item in payload.items.items():
            if family not in team_engine.FAMILIES:
                raise HTTPException(
                    400,
                    f"Unknown family: {family}. Expected one of {', '.join(team_engine.FAMILIES)}.",
                )
            data = item.model_dump()
            _check_model(s, data.get("model_id"))
            _check_model(s, data.get("fallback_model_id"))
            items[family] = data
        return {"items": team_engine.set_family_defaults(s, row, items)}


@router.post("/configs/{team_id}/copy-from")
def copy_from(team_id: str, payload: CopyFromIn) -> dict:
    """从另一份计划配置复制策略/默认/族默认 + 逐节点覆盖，按 node_uid 对齐。"""
    with session_scope() as s:
        target = _team_or_404(s, team_id)
        source = _team_or_404(s, payload.source_team_id)
        result = team_engine.copy_from(s, target, source)
        return {"team_id": target.id, **result, **_detail(s, target)}


@router.get("/summaries")
def team_summaries(plan_ids: str | None = None) -> dict:
    """计划列表用：一行一个计划团队的判定节点数、有效模型数、体检分。"""
    ids = [item.strip() for item in (plan_ids or "").split(",") if item.strip()]
    with session_scope() as s:
        return {"items": team_engine.summaries(s, ids or None)}
