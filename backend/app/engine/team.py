"""Change Team Configuration 引擎：角色实例化与资源分配（团队配置设计）。

三件事：

1. **角色实例化**：把一份计划的每个节点（``PlanNode``）变成一个「谁、用哪个模型、
   拿多少资源」的分配行（``RoleAssignment``）；
2. **异构模型防御**：判定族（judge）的节点故意绑不同模型/不同供应商，
   避免单模型盲区被同源评审放大；``heterogeneity()`` 把它算成 0-100 分与发现项；
3. **运行期落地**：``apply()`` 把分配写进 run 节点 ``config_json.team``，
   执行器按节点绑定的模型跑（``pool.pick_node_model``）。

不做的事：不碰 HTTP（那是 ``api/team.py``）、不碰 ORM 关系（只用普通列）、
不在连接池 size=1 的前提下嵌套会话。
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import (
    ModelEntry,
    Node,
    Plan,
    PlanNode,
    ProviderConfig,
    RoleAssignment,
    TeamConfig,
)
from app.engine import plan_nodes
from app.engine.roles import catalog as role_catalog

# 策略白名单：前端 TeamStrategy 的取值，多一个都算配置错误
STRATEGIES = ("homogeneous", "heterogeneous", "vendor-diverse")
DEFAULT_STRATEGY = "heterogeneous"

# 可以在面板上单独设默认模型的三族；其余家族走计划级默认。
FAMILIES = ("judge", "exec", "plan")

# 家族 → 资源配额。判定节点一次只跑一件（结论要稳），执行节点可并行。
_RESOURCES: dict[str, dict] = {
    "judge": {"concurrency": 1, "timeout_s": 1200, "temperature": 0.2},
    "exec": {"concurrency": 2, "timeout_s": 900, "temperature": 0.4},
}
_FALLBACK_RESOURCES = {"concurrency": 1, "timeout_s": 900, "temperature": 0.4}

# 类型键兜底：角色认不出来时，至少按节点类型给出家族（judge 判定的三类入口都在）
_FAMILY_BY_TYPE: dict[str, str] = {
    "agent.review": "judge",
    "gate.verify": "judge",
    "verify.command": "judge",
    "gate.guardrail": "judge",
    "gate.spec_integrity": "judge",
    "judge.qa": "judge",
    "gate.traceability": "judge",
    "judge.critic": "judge",
    "judge.gate": "judge",
    "agent.task": "exec",
    "exec.specialist": "exec",
    "exec.deploy": "exec",
    "exec.tool": "exec",
    "exec.dev": "exec",
    "gate.human": "human",
    "human.gate": "human",
    "gov.budget": "govern",
    "gov.eval": "govern",
    "core.taskgraph": "plan",
    "plan.task": "plan",
    "branch.condition": "control",
    "core.pass": "control",
}


def normalize_strategy(value: str | None) -> str:
    """策略归一：未知值回落到 heterogeneous（而不是抛错打断配置流程）。"""
    text = str(value or "").strip().lower()
    return text if text in STRATEGIES else DEFAULT_STRATEGY


def family_for(role_key: str | None, type_key: str | None = "") -> str:
    """节点家族：先认角色（角色目录是唯一真相），再按 type_key 兜底。"""
    spec = role_catalog.get_role(str(role_key or ""))
    if spec is not None:
        return spec.family
    return _FAMILY_BY_TYPE.get(str(type_key or ""), "exec")


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def family_defaults(team: TeamConfig) -> dict[str, dict]:
    """读取族默认（只认已知三族，脏数据一律忽略）。"""
    raw = team.family_defaults_json or {}
    out: dict[str, dict] = {}
    if not isinstance(raw, dict):
        return out
    for family in FAMILIES:
        item = raw.get(family)
        if not isinstance(item, dict):
            continue
        model_id = item.get("model_id")
        fallback = item.get("fallback_model_id")
        out[family] = {
            "model_id": int(model_id) if isinstance(model_id, int) else None,
            "fallback_model_id": int(fallback) if isinstance(fallback, int) else None,
        }
    return out


def resolve_model(team: TeamConfig, family: str, row: RoleAssignment | None = None) -> tuple[int | None, int | None]:
    """四层解析：节点覆盖 → 族默认 → 计划默认 → None（交给角色/全局兜底）。

    节点行存在但没写模型（``model_id is None``）视为「未覆盖」，继续往下继承；
    ``pinned`` 只影响策略重排，不改变解析顺序。
    """
    if row is not None and row.model_id is not None:
        fallback = row.fallback_model_id if row.fallback_model_id is not None else team.default_fallback_model_id
        return row.model_id, fallback
    defaults = family_defaults(team)
    family_row = defaults.get(family) or {}
    model_id = family_row.get("model_id") or team.default_model_id
    fallback = family_row.get("fallback_model_id") or team.default_fallback_model_id
    if fallback == model_id:
        fallback = None
    return model_id, fallback


def model_index(session: Session) -> dict[int, dict]:
    """model_id → {model_name, display_name, provider_id, provider_name}，供序列化补名字。"""
    rows = session.query(ModelEntry, ProviderConfig).join(
        ProviderConfig, ProviderConfig.id == ModelEntry.provider_id
    ).all()
    return {
        model.id: {
            "model_name": model.model_name,
            "display_name": model.display_name or model.model_name,
            "provider_id": provider.id,
            "provider_name": provider.name,
        }
        for model, provider in rows
    }


# ---------------- 序列化 ----------------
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


# ---------------- 候选模型 ----------------
def candidates(session: Session) -> list[dict]:
    """可绑定的模型候选：启用的模型 + 启用的供应商（禁用的不参与分配）。"""
    rows = (
        session.query(ModelEntry, ProviderConfig)
        .join(ProviderConfig, ProviderConfig.id == ModelEntry.provider_id)
        .filter(ModelEntry.enabled.is_(True), ProviderConfig.enabled.is_(True))
        .order_by(ProviderConfig.id.asc(), ModelEntry.id.asc())
        .all()
    )
    return [
        {
            "model_id": model.id,
            "model_name": model.model_name,
            "display_name": model.display_name or model.model_name,
            "provider_id": provider.id,
            "provider_name": provider.name,
            "protocol": provider.protocol,
        }
        for model, provider in rows
    ]


class _Picker:
    """按策略选模型：同构 / 异构 / 供应商轮转。

    判定族（judge）单独一条游标：轮转天然保证「相邻两个判定节点不同模型」，
    且候选够多时每个判定节点拿到不同模型 —— 这正是异构防御要的形状。
    """

    def __init__(
        self,
        pool: list[dict],
        strategy: str,
        family_defaults_map: dict[str, dict] | None = None,
        default_model: int | None = None,
        default_fallback: int | None = None,
    ) -> None:
        self.pool = list(pool)
        self.strategy = normalize_strategy(strategy)
        self.family_default: dict[str, int] = {
            family: int(item["model_id"])
            for family, item in (family_defaults_map or {}).items()
            if isinstance(item, dict) and item.get("model_id")
        }
        self.family_fallback: dict[str, int] = {
            family: int(item["fallback_model_id"])
            for family, item in (family_defaults_map or {}).items()
            if isinstance(item, dict) and item.get("fallback_model_id")
        }
        self.default_model = default_model if default_model in {p["model_id"] for p in self.pool} else None
        self.default_fallback = default_fallback
        self.by_model: dict[int, dict] = {}
        self.model_ids: list[int] = []
        self.provider_ids: list[int] = []
        self.by_provider: dict[int, list[dict]] = {}
        for item in self.pool:
            if item["model_id"] not in self.by_model:
                self.by_model[item["model_id"]] = item
                self.model_ids.append(item["model_id"])
            if item["provider_id"] not in self.by_provider:
                self.provider_ids.append(item["provider_id"])
                self.by_provider[item["provider_id"]] = []
            self.by_provider[item["provider_id"]].append(item)
        self._cursor = 0
        self._judge_cursor = 0
        self._provider_cursor = 0
        self._provider_model_cursor: dict[int, int] = {}

    def pick(self, family: str) -> dict | None:
        if not self.pool:
            return None
        # 族默认优先：人给 judge 指定了模型，就不该被轮转顶掉
        family_model = self.family_default.get(family)
        if family_model in self.by_model:
            return self.by_model[family_model]
        if self.strategy == "homogeneous":
            return self.by_model.get(self.default_model or self.model_ids[0])
        # 计划默认是「基线」：执行/规划类节点跟随它，判定节点继续轮转以保持异构
        if family != "judge" and self.default_model is not None:
            return self.by_model[self.default_model]
        if self.strategy == "vendor-diverse":
            return self._pick_vendor()
        return self._pick_round_robin(family)

    def _pick_round_robin(self, family: str) -> dict:
        if family == "judge":
            model_id = self.model_ids[self._judge_cursor % len(self.model_ids)]
            self._judge_cursor += 1
            return self.by_model[model_id]
        model_id = self.model_ids[self._cursor % len(self.model_ids)]
        self._cursor += 1
        return self.by_model[model_id]

    def _pick_vendor(self) -> dict:
        provider_id = self.provider_ids[self._provider_cursor % len(self.provider_ids)]
        self._provider_cursor += 1
        models = self.by_provider[provider_id]
        cursor = self._provider_model_cursor.get(provider_id, 0)
        self._provider_model_cursor[provider_id] = cursor + 1
        return models[cursor % len(models)]

    def fallback_for(self, family: str, chosen: dict | None) -> int | None:
        """兜底顺序：族兜底 → 计划兜底 → 换一个候选模型。"""
        pick = chosen["model_id"] if chosen else None
        family_fallback = self.family_fallback.get(family)
        if family_fallback and family_fallback != pick:
            return family_fallback
        if self.default_fallback and self.default_fallback != pick:
            return self.default_fallback
        return self.alternative(chosen)

    def alternative(self, chosen: dict | None) -> int | None:
        """换一个模型当兜底；候选只有一个时只能给它自己（或空）。"""
        if chosen is None:
            return self.model_ids[0] if self.model_ids else None
        ids = [item["model_id"] for item in self.pool]
        try:
            start = ids.index(chosen["model_id"]) + 1
        except ValueError:
            start = 0
        for offset in range(len(ids)):
            item = self.pool[(start + offset) % len(ids)]
            if item["model_id"] != chosen["model_id"]:
                return item["model_id"]
        return None


def resources_for(family: str) -> dict:
    """家族 → 资源默认值（复制一份，调用方可安全改）。"""
    return dict(_RESOURCES.get(family, _FALLBACK_RESOURCES))


# ---------------- 角色实例化 ----------------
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


# ---------------- 异构模型防御体检 ----------------
def _model_providers(session: Session, model_ids: set[int]) -> dict[int, int]:
    if not model_ids:
        return {}
    rows = session.query(ModelEntry.id, ModelEntry.provider_id).filter(
        ModelEntry.id.in_(sorted(model_ids))
    ).all()
    return {model_id: provider_id for model_id, provider_id in rows}


def heterogeneity(session: Session, team: TeamConfig) -> dict:
    """按判定族算异构程度：模型分散、供应商分散、覆盖齐全三项加权 0-100。"""
    rows = (
        session.query(RoleAssignment)
        .filter(RoleAssignment.team_id == team.id)
        .order_by(RoleAssignment.id.asc())
        .all()
    )
    judge = [row for row in rows if row.family == "judge"]
    judge_nodes = len(judge)
    scope = judge or rows
    # 「有效模型」要按继承链算：节点没写模型时可能落到族默认或计划默认，
    # 只看 row.model_id 会把「继承而来」误判成「没配」。
    effective = {id(row): resolve_model(team, row.family, row)[0] for row in scope}
    model_ids = {value for value in effective.values() if value is not None}
    providers = _model_providers(session, model_ids)
    distinct_models = len(model_ids)
    distinct_providers = len(set(providers.values()))
    covered = len([row for row in judge if effective.get(id(row)) is not None])

    findings: list[dict] = []
    if judge_nodes == 0:
        score = 0
        findings.append({
            "code": "HET-NO-JUDGE",
            "severity": "info",
            "message": "团队里没有判定节点，异构模型防御无从生效。",
            "nodes": [],
        })
    else:
        model_div = min(1.0, distinct_models / judge_nodes)
        provider_div = min(1.0, distinct_providers / judge_nodes)
        coverage = covered / judge_nodes
        score = round(40 * model_div + 30 * provider_div + 30 * coverage)
        if judge_nodes == 1:
            # 只有一个判定节点时，分散度天然满分；必须显式压分，否则异构防御是假象
            score = min(score, 60)
            findings.append({
                "code": "HET-THIN-JUDGE",
                "severity": "warn",
                "message": "只有一个判定节点，交叉复核至少需要两个独立托管的判定者。",
                "nodes": [judge[0].node_uid],
            })

    missing = [row.node_uid for row in judge if effective.get(id(row)) is None]
    if missing:
        findings.append({
            "code": "HET-MISSING-MODEL",
            "severity": "warn",
            "message": "部分判定节点没有绑定模型，运行期会回落到默认模型。",
            "nodes": missing,
        })

    shared: dict[int, list[str]] = {}
    for row in judge:
        effective_id = effective.get(id(row))
        if effective_id is not None:
            shared.setdefault(effective_id, []).append(row.node_uid)
    for model_id, node_uids in shared.items():
        if len(node_uids) > 1:
            findings.append({
                "code": "HET-SHARED-MODEL",
                "severity": "error",
                "message": f"多个判定节点共用模型 #{model_id}，同一个盲点会被确认两次。",
                "nodes": node_uids,
            })

    if judge_nodes >= 2 and distinct_providers < 2:
        findings.append({
            "code": "HET-SINGLE-VENDOR",
            "severity": "warn",
            "message": "所有判定节点来自同一供应商，供应商故障会让全部裁定失真。",
            "nodes": [row.node_uid for row in judge],
        })

    no_fallback = [
        row.node_uid for row in judge if resolve_model(team, row.family, row)[1] is None
    ]
    if no_fallback:
        findings.append({
            "code": "HET-NO-FALLBACK",
            "severity": "info",
            "message": "部分判定节点没有备选模型，供应商故障时无路可退。",
            "nodes": no_fallback,
        })

    return {
        "team_id": team.id,
        "score": int(score),
        "distinct_models": distinct_models,
        "distinct_providers": distinct_providers,
        "judge_nodes": judge_nodes,
        "findings": findings,
        "ok": not any(item["severity"] == "error" for item in findings),
    }


# ---------------- 运行期落地 ----------------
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
                "source": "override" if row is not None and row.pinned else ("policy" if row is not None else "inherited"),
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


# ---------------- 计划级接口：一个计划一份配置 ----------------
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
