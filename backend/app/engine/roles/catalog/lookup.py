"""角色反查与目录载荷。"""

from __future__ import annotations

from typing import Any

from ..spec import RoleSpec
from .specs import ROLE_SPECS
from .tables import _ALIASES, _LEGACY_ROLE, _TYPE_ROLE, DEFAULT_ROLE, ROLES


def normalize_role_key(raw: str | None) -> str:
    """把用户写的角色名/旧 type/别名归一成 role_key；认不出返回空串。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text in ROLES:
        return text
    lowered = text.lower().replace("-", "_").replace(" ", "_")
    if lowered in ROLES:
        return lowered
    upper = text.upper()
    if upper in _ALIASES:
        return _ALIASES[upper]
    return ""


def get_role(role_key: str) -> RoleSpec | None:
    return ROLES.get(normalize_role_key(role_key))


def role_for_type_key(type_key: str) -> str:
    key = str(type_key or "").strip()
    if key in _TYPE_ROLE:
        return _TYPE_ROLE[key]
    return DEFAULT_ROLE


def role_for_legacy(legacy_type: str) -> str:
    return _LEGACY_ROLE.get(str(legacy_type or "").strip().upper(), DEFAULT_ROLE)


def role_of_node(node: dict) -> RoleSpec:
    """从运行期/计划期节点行反推角色：显式 role_key > config.role > type_key > 旧 type。

    编排器用它回答「这个位置是不是要等人」。解析顺序必须与 `roles.mounts.resolve_role`
    一致，否则会出现"画布显示人工节点、调度器却当自动节点跑"的错位。
    """
    config = node.get("config") or {}
    for raw in (config.get("role_key"), config.get("role"), node.get("type_key")):
        spec = get_role(str(raw or ""))
        if spec is not None:
            return spec
    spec = get_role(role_for_legacy(str(node.get("type") or "")))
    return spec or ROLES[DEFAULT_ROLE]


def is_human_node(node: dict) -> bool:
    """节点是否必须等一个真实的人。legacy HUMAN_GATE 永远算（迁移期不破）。"""
    if str(node.get("type") or "").upper() == "HUMAN_GATE":
        return True
    return bool(role_of_node(node).human)


def roles_by_family() -> dict[str, list[RoleSpec]]:
    groups: dict[str, list[RoleSpec]] = {}
    for spec in ROLE_SPECS:
        groups.setdefault(spec.family, []).append(spec)
    return groups


def catalog_payload() -> dict[str, Any]:
    """给前端的角色目录：家族分组 + 判据形态 + 角色声明。"""
    from app.engine.roles.spec import CRITERIA, FAMILIES

    return {
        "families": [
            {"key": key, **meta, "roles": [s.to_dict() for s in specs]}
            for key, meta in FAMILIES.items()
            for specs in [roles_by_family().get(key, [])]
        ],
        "criteria": [{"key": key, **meta} for key, meta in CRITERIA.items()],
        "roles": [spec.to_dict() for spec in ROLE_SPECS],
        "count": len(ROLE_SPECS),
    }
