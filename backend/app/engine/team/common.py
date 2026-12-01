"""团队底座：策略与家族常量、模型解析、家族默认值。"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import (
    ModelEntry,
    ProviderConfig,
    RoleAssignment,
    TeamConfig,
)
from app.engine.roles import catalog as role_catalog

STRATEGIES = ("homogeneous", "heterogeneous", "vendor-diverse")


DEFAULT_STRATEGY = "heterogeneous"


FAMILIES = ("judge", "exec", "plan")


_RESOURCES: dict[str, dict] = {
    "judge": {"concurrency": 1, "timeout_s": 1200, "temperature": 0.2},
    "exec": {"concurrency": 2, "timeout_s": 900, "temperature": 0.4},
}


_FALLBACK_RESOURCES = {"concurrency": 1, "timeout_s": 900, "temperature": 0.4}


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
