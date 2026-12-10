"""角色模板选择、节点克隆与失败封装。"""

from __future__ import annotations

import dataclasses
from typing import Any

from app.engine import runners as runners_mod
from app.engine.roles.spec import RoleContext, RoleResult

_ROLE_FALLBACK: dict[str, tuple[str, ...]] = {
    "intake": ("pm", "review", "dev"),
    "planner": ("design", "pm", "dev"),
    "requirement_writer": ("pm", "review", "dev"),
    "design_writer": ("design", "dev"),
    "task_decomposer": ("dev",),
    "task_graph": ("dev",),
    "specialist": ("dev",),
    "integration_manager": ("dev", "review"),
    "deploy": ("ops", "dev"),
    "human_proxy": ("pm", "dev"),
}

_SUCCESS_EXIT = 0

def _template_role(rc: RoleContext) -> str:
    """挑一个真实存在的角色模板：config.role → 角色 key → 兜底映射。"""
    candidates: list[str] = []
    declared = str(rc.cfg("role") or "").strip()
    if declared:
        candidates.append(declared)
    candidates.append(rc.spec.role_key)
    candidates.extend(_ROLE_FALLBACK.get(rc.spec.role_key, ()))
    candidates.append("dev")
    for name in candidates:
        try:
            if name and runners_mod._agent_template(name) is not None:
                return name
        except Exception:  # 模板表读不到时不要在这里炸
            continue
    return "dev"

def _clone(rc: RoleContext, *, extra_config: dict[str, Any] | None = None,
           assignee_role: str | None = None) -> runners_mod.NodeContext:
    """派生一个改了 config / assignee 的 NodeContext（不动原对象）。"""
    config = dict(getattr(rc.node, "config", None) or {})
    for key, value in (extra_config or {}).items():
        if value is not None:
            config[key] = value
    assignee = dict(getattr(rc.node, "assignee", None) or {})
    if assignee_role:
        assignee["role"] = assignee_role
    return dataclasses.replace(rc.node, config=config, assignee=assignee)

def _failure(exc: runners_mod.NodeFailureError, **details: Any) -> RoleResult:
    data = {"fatal": bool(getattr(exc, "fatal", False))}
    data.update(details)
    return RoleResult(verdict="fail", summary=str(exc), details=data, blocking=1)

async def _doc_agent(rc: RoleContext, kind: str,
                     instruction: str) -> tuple[dict | None, RoleResult | None]:
    """跑一次文档类 Agent，返回 (数据, 失败结果)。"""
    node = _clone(rc, extra_config={"artifact": kind, "instruction": instruction},
                  assignee_role=_template_role(rc))
    try:
        return await runners_mod._run_doc_agent(node), None
    except runners_mod.NodeFailureError as exc:
        return None, _failure(exc, artifact=kind)

def _artifact_version(data: dict | None) -> int:
    record = (data or {}).get("artifact") or {}
    try:
        return int(record.get("version") or 0)
    except (TypeError, ValueError):
        return 0
