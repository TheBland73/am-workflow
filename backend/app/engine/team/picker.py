"""选人：候选池、打分器、同质度。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import (
    ModelEntry,
    ProviderConfig,
    RoleAssignment,
    TeamConfig,
)

from .model_resolve import (
    _FALLBACK_RESOURCES,
    _RESOURCES,
    normalize_strategy,
    resolve_model,
)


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
