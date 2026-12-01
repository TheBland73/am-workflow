"""人工门与人工代理。"""

from __future__ import annotations

from app.engine.roles.spec import RoleContext, RoleResult


async def human_gate_handler(rc: RoleContext) -> RoleResult:
    """人工门：理论上到不了这里（runtime 会对 human 角色直接挂起）。"""
    return RoleResult(
        verdict="wait",
        summary="等待人工裁决",
        evidences={"decision": None, "decided_by": None, "feedback": rc.feedback},
        details={"title": rc.cfg("title"), "policy": rc.cfg("policy")},
    )

async def human_proxy_handler(rc: RoleContext) -> RoleResult:
    """代理人：按预先写下的规则代决，只能执行规则不能改规则。"""
    rules = rc.cfg("rules") or {}
    if isinstance(rules, str):
        rules = {"default": rules}
    default = str((rules or {}).get("default") or "").lower()
    if default not in ("pass", "fail", "block"):
        return RoleResult(verdict="fail", blocking=1,
                          summary="没有可执行的代理规则（config.rules.default 必须是 pass/fail/block）")
    return RoleResult(
        verdict=default,
        summary=f"按代理规则代决：{default}",
        evidences={"delegated_to": rc.cfg("delegated_to", "proxy"),
                   "decision": default},
        details={"rules": rules, "proxied": True},
        blocking=1 if default in ("fail", "block") else 0,
    )
